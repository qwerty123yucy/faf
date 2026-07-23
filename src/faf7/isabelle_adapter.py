"""Qualified Isabelle adapter: kernel build, dependency closure and theorem receipt."""

from __future__ import annotations

import base64
import hashlib
import os
import shlex
from pathlib import Path
from typing import Any

from .canonical import canonical_sha256, file_sha256, tree_sha256
from .errors import AssuranceError
from .receipt import verify_receipt
from .runner import BubblewrapRunner, bwrap_identity


def _audit_scala() -> str:
    """Trusted post-build audit over Pure's pre-registered theory exports."""

    return r'''import isabelle.*
import java.nio.charset.StandardCharsets
import java.nio.file.{Files, Paths}
import java.security.MessageDigest

object FAF7_Audit {

def decode(value: String): String =
  new String(java.util.Base64.getDecoder.decode(value), StandardCharsets.UTF_8)

def encode(value: String): String =
  java.util.Base64.getEncoder.encodeToString(value.getBytes(StandardCharsets.UTF_8))

def sha256(value: String): String =
  MessageDigest.getInstance("SHA-256")
    .digest(value.getBytes(StandardCharsets.UTF_8))
    .map(byte => f"${byte & 0xff}%02x").mkString

def oracleNames(proof: Term.Proof): List[String] = proof match {
  case Term.Oracle(name, _, _) => List(name)
  case Term.Abst(_, _, body) => oracleNames(body)
  case Term.AbsP(_, _, body) => oracleNames(body)
  case Term.Appt(fun, _) => oracleNames(fun)
  case Term.AppP(fun, arg) => oracleNames(fun) ::: oracleNames(arg)
  case _ => Nil
}

def main(args: Array[String]): Unit = {
if (args.length != 3) error("usage: AUDIT.scala SESSION SPEC OUTPUT")
val session = args(0)
val specs = Files.readString(Paths.get(args(1)), StandardCharsets.UTF_8)
  .linesIterator.filter(_.nonEmpty).toList.map { line =>
    line.split("\t", -1).toList match {
      case List(id, theory, theorem) => (decode(id), decode(theory), decode(theorem))
      case _ => error("malformed FAF7 audit specification")
    }
  }
val store = Store(Options.init())
val rows = using(Export.open_session_context0(store, session)) { context =>
  val available = Export_Theory.theory_names(context)
  specs.map { case (id, expectedTheory, theoremName) =>
    val theoryNames = available.filter(name =>
      name == expectedTheory || name.endsWith("." + expectedTheory))
    if (theoryNames.length != 1)
      error("missing or ambiguous theory " + expectedTheory)
    val actualTheory = theoryNames.head
    val theory = try Export_Theory.read_theory(context.theory(actualTheory))
      catch {
        case _: XML.XML_Body =>
          error("unreadable standard proof export in " + actualTheory)
      }
    val qualified = expectedTheory + "." + theoremName
    val acceptedNames = Set(qualified, actualTheory + "." + theoremName)
    val matches = theory.thms.filter(entity => acceptedNames.contains(entity.name))
    if (matches.length != 1) error("missing or ambiguous theorem " + qualified)
    val content = matches.head.the_content
    val proposition = content.prop.term.toString
    val dependencies = content.deps.map(_.print).distinct.sorted
    val oracles = oracleNames(content.proof).distinct.sorted
    if (content.proof == Term.MinProof) error("missing exported proof for " + qualified)
    val derivation = sha256(
      proposition + "\u0000" + dependencies.mkString("\n") +
      "\u0000" + content.proof.toString)
    List(
      encode(id), encode(expectedTheory), encode(qualified), encode(actualTheory),
      encode(proposition), encode(oracles.mkString("\n")),
      encode(dependencies.mkString("\n")), derivation
    ).mkString("\t")
  }
}
Files.writeString(
  Paths.get(args(2)), rows.mkString("\n") + "\n", StandardCharsets.UTF_8)
}
}
'''


def _audit_spec(anchors: list[dict[str, str]]) -> str:
    return "".join(
        "\t".join(
            base64.b64encode(value.encode("utf-8")).decode("ascii")
            for value in (anchor["id"], anchor["theory"], anchor["theorem"])
        )
        + "\n"
        for anchor in anchors
    )


def _available_thread_count() -> int:
    try:
        return max(1, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        return max(1, os.cpu_count() or 1)


def _sandbox_ref(path: str, repositories: dict[str, Path]) -> tuple[str, Path]:
    repository, relative = path.split(":", 1)
    if repository not in repositories:
        raise AssuranceError(f"unknown repository in adapter path: {repository}")
    return f"/workspace/repos/{repository}/{relative}", repositories[repository] / relative


def _write_log(output: Path, name: str, stdout: str, stderr: str) -> dict[str, str]:
    path = output / name
    path.write_text(stdout + ("\n[stderr]\n" + stderr if stderr else ""), encoding="utf-8")
    return {"path": name, "sha256": file_sha256(path)}


def _fontconfig(toolchain_root: Path, audit: Path) -> dict[str, str]:
    candidates = sorted((toolchain_root / "contrib").glob("isabelle_fonts-*/ttf-hinted"))
    if len(candidates) != 1:
        raise AssuranceError("accepted Isabelle toolchain must contain one isabelle_fonts component")
    relative = candidates[0].relative_to(toolchain_root).as_posix()
    config = audit / "fonts.conf"
    config.write_text(
        "<?xml version=\"1.0\"?>\n"
        "<!DOCTYPE fontconfig SYSTEM \"urn:fontconfig:fonts.dtd\">\n"
        "<fontconfig>\n"
        "  <include>/etc/fonts/fonts.conf</include>\n"
        f"  <dir>/opt/isabelle/{relative}</dir>\n"
        "  <cachedir>/home/runner/.cache/fontconfig</cachedir>\n"
        "</fontconfig>\n",
        encoding="utf-8",
    )
    return {
        "FONTCONFIG_FILE": "/workspace/audit/fonts.conf",
        "FONTCONFIG_PATH": "/etc/fonts",
        "XDG_CACHE_HOME": "/home/runner/.cache",
    }


def _decode(value: str) -> str:
    try:
        return base64.b64decode(value.encode("ascii"), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise AssuranceError("malformed encoded Isabelle audit value") from exc


def _parse_audit(path: Path, expected: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    anchors: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        fields = line.split("\t")
        if len(fields) != 8:
            raise AssuranceError(f"malformed Isabelle audit line {number}")
        ident, theory, lookup, actual, proposition, oracle_text, dependency_text = map(
            _decode, fields[:7]
        )
        derivation = fields[7]
        if len(derivation) != 64 or any(char not in "0123456789abcdef" for char in derivation):
            raise AssuranceError(f"malformed Isabelle derivation digest on line {number}")
        specification = expected.get(ident)
        if not specification:
            raise AssuranceError(f"Isabelle audit returned unknown anchor: {ident}")
        expected_lookup = f"{specification['theory']}.{specification['theorem']}"
        if theory != specification["theory"] or lookup != expected_lookup:
            raise AssuranceError(f"Isabelle audit anchor mismatch: {ident}")
        anchors.append(
            {
                "id": ident,
                "claim": specification["claim"],
                "role": specification["role"],
                "expected_theory": theory,
                "actual_theory": actual,
                "theorem": specification["theorem"],
                "qualified_theorem": lookup,
                "proposition": proposition,
                "proposition_sha256": hashlib.sha256(proposition.encode("utf-8")).hexdigest(),
                "derivation_sha256": derivation,
                "skip_proof": any(name.endswith("skip_proof") for name in oracle_text.splitlines()),
                "oracles": oracle_text.splitlines(),
                "dependencies": dependency_text.splitlines(),
            }
        )
    if {anchor["id"] for anchor in anchors} != set(expected):
        raise AssuranceError("Isabelle audit did not return every contract anchor")
    return sorted(anchors, key=lambda item: item["id"])


def _source_closure(
    listing: str,
    materialized: dict[str, Path],
) -> list[dict[str, str]]:
    prefixes = {f"/workspace/repos/{ident}/": ident for ident in materialized}
    sources: dict[str, dict[str, str]] = {}
    for raw in listing.splitlines():
        value = raw.strip()
        if not value.startswith("/workspace/repos/"):
            continue
        for prefix, repository in prefixes.items():
            if value.startswith(prefix):
                relative = value[len(prefix) :]
                host_path = materialized[repository] / relative
                if not host_path.is_file():
                    raise AssuranceError(f"Isabelle listed missing local source: {value}")
                ref = f"{repository}:{relative}"
                sources[ref] = {"ref": ref, "sha256": file_sha256(host_path)}
                break
    return [sources[key] for key in sorted(sources)]


def run_isabelle_job(
    contract: dict[str, Any],
    job: dict[str, Any],
    trust_policy: dict[str, Any],
    materialized: dict[str, Path],
    work: Path,
) -> dict[str, Any]:
    if job.get("adapter") != "isabelle.v1":
        raise AssuranceError("Isabelle adapter received another adapter kind")
    output = work / "output"
    home = work / "home"
    audit = work / "audit"
    output.mkdir(parents=True, exist_ok=False)
    home.mkdir(parents=True, exist_ok=False)
    audit.mkdir(parents=True, exist_ok=False)
    audit_script = audit / "FAF7_Audit.scala"
    audit_script.write_text(_audit_scala(), encoding="utf-8")
    (audit / "spec.tsv").write_text(
        _audit_spec(list(job.get("anchors", []))), encoding="utf-8"
    )
    font_environment = _fontconfig(Path(trust_policy["toolchain_root"]), audit)
    runner = BubblewrapRunner(
        Path(trust_policy["toolchain_root"]), materialized, home, output, audit
    )
    sandbox_root, _ = _sandbox_ref(str(job["session_root"]), materialized)
    timeout = int(job["timeout_seconds"])
    memory = int(job["memory_mb"])
    threads = _available_thread_count()
    build_command = [
        "/opt/isabelle/bin/isabelle",
        "build",
        "-b",
        "-o",
        "quick_and_dirty=false",
        "-o",
        "skip_proofs=false",
        "-o",
        "export_theory=true",
        "-o",
        "export_standard_proofs=true",
        "-o",
        f"threads={threads}",
        "-o",
        f"timeout={timeout}",
        "-D",
        sandbox_root,
        str(job["session"]),
    ]
    build = runner.run(
        build_command,
        cwd=sandbox_root,
        timeout_seconds=timeout,
        memory_mb=memory,
        extra_env=font_environment,
        cpu_time_multiplier=threads,
    )
    artifacts = [
        _write_log(
            output,
            "build.log",
            f"[command]\n{shlex.join(build_command)}\n\n{build.stdout}",
            build.stderr,
        )
    ]
    if build.status != "completed":
        detail = (build.stdout + "\n" + build.stderr)[-4000:].strip()
        raise AssuranceError(
            f"Isabelle build {build.status}; see {output / 'build.log'}"
            + (f": {detail}" if detail else "")
        )
    listing = runner.run(
        [
            "/opt/isabelle/bin/isabelle",
            "build",
            "-n",
            "-l",
            "-D",
            sandbox_root,
            str(job["session"]),
        ],
        cwd=sandbox_root,
        timeout_seconds=min(timeout, 300),
        memory_mb=memory,
        extra_env=font_environment,
    )
    artifacts.append(_write_log(output, "sources.log", listing.stdout, listing.stderr))
    if listing.status != "completed":
        raise AssuranceError(f"Isabelle source listing {listing.status}")
    sources = _source_closure(listing.stdout, materialized)
    audit_run = runner.run(
        [
            "/opt/isabelle/bin/isabelle",
            "scala",
            "/workspace/audit/FAF7_Audit.scala",
            str(job["session"]),
            "/workspace/audit/spec.tsv",
            "/workspace/output/audit.tsv",
        ],
        cwd=sandbox_root,
        timeout_seconds=timeout,
        memory_mb=memory,
        extra_env=font_environment,
    )
    artifacts.append(_write_log(output, "audit.log", audit_run.stdout, audit_run.stderr))
    if audit_run.status != "completed":
        detail = (audit_run.stdout + "\n" + audit_run.stderr)[-4000:].strip()
        raise AssuranceError(
            f"Isabelle theorem audit {audit_run.status}; see {output / 'audit.log'}"
            + (f": {detail}" if detail else "")
        )
    audit_path = output / "audit.tsv"
    if not audit_path.is_file():
        raise AssuranceError("Isabelle theorem audit produced no receipt data")
    artifacts.append({"path": "audit.tsv", "sha256": file_sha256(audit_path)})
    expected = {item["id"]: item for item in job.get("anchors", [])}
    anchors = _parse_audit(audit_path, expected)
    try:
        toolchain_digest = tree_sha256(Path(trust_policy["toolchain_root"]))
    except (OSError, ValueError) as exc:
        raise AssuranceError(f"cannot remeasure Isabelle toolchain: {exc}") from exc
    if toolchain_digest != trust_policy.get("toolchain_sha256"):
        raise AssuranceError("Isabelle toolchain changed during assurance execution")
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "kind": "isabelle-proof.v1",
        "job": job["id"],
        "contract_sha256": contract["content_sha256"],
        "adapter": "isabelle.v1",
        "toolchain": job["trust"],
        "runner": {"kind": "bubblewrap.v1", **bwrap_identity()},
        "execution": {
            "status": "completed",
            "build_duration_ms": build.duration_ms,
            "audit_duration_ms": audit_run.duration_ms,
        },
        "sources": sources,
        "anchors": anchors,
        "artifacts": artifacts,
    }
    receipt["content_sha256"] = canonical_sha256(receipt)
    problems = verify_receipt(receipt, contract)
    if not problems.ok:
        raise AssuranceError("invalid generated receipt: " + "; ".join(problems.errors))
    return receipt
