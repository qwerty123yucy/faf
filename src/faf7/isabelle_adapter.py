"""Qualified Isabelle adapter: kernel build, dependency closure and theorem receipt."""

from __future__ import annotations

import base64
import hashlib
import os
import shlex
import shutil
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from .canonical import canonical_sha256, file_sha256, tree_sha256
from .errors import AssuranceError
from .receipt import verify_receipt
from .runner import ProcessRunner


AUDIT_SESSION = "FAF7_Isabelle_Audit"
AUDIT_THEORY = "FAF7_Isabelle_Audit"


def _isabelle_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _encoded(value: str) -> str:
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def _audit_root(parent_session: str) -> str:
    return (
        f"session {_isabelle_quote(AUDIT_SESSION)} = "
        f"{_isabelle_quote(parent_session)} +\n"
        "  theories\n"
        f"    {_isabelle_quote(AUDIT_THEORY)}\n"
    )


def _audit_theory(
    parent_session: str,
    anchors: list[dict[str, str]],
    output_path: Path,
) -> str:
    imports = sorted(
        {
            _isabelle_quote(f"{parent_session}.{anchor['theory']}")
            for anchor in anchors
        }
    )
    specifications = ",\n     ".join(
        "("
        + ", ".join(
            _isabelle_quote(_encoded(value))
            for value in (anchor["id"], anchor["theory"], anchor["theorem"])
        )
        + ")"
        for anchor in anchors
    )
    session = _isabelle_quote(_encoded(parent_session))
    return f'''theory {AUDIT_THEORY}
  imports {" ".join(imports)}
begin

ML \\<open>
fun decode value = value |> Bytes.string |> Base64.decode |> Bytes.content;
fun encode value = value |> Bytes.string |> Base64.encode |> Bytes.content;

val parent_session = decode {session};
val specifications =
  [{specifications}]
  |> map (fn (ident, theory_name, theorem_name) =>
      (decode ident, decode theory_name, decode theorem_name));

fun audit_anchor (ident, expected_theory, theorem_name) =
  let
    val thy = Thy_Info.get_theory (parent_session ^ "." ^ expected_theory);
    val qualified = expected_theory ^ "." ^ theorem_name;
    val thm = Global_Theory.get_thm thy qualified;
    val actual_theory = Thm.theory_name {{long = true}} thm;
    val proposition =
      Syntax.string_of_term_global thy (Thm.full_prop_of thm)
      |> YXML.parse_body
      |> XML.content_of;
    val dependencies =
      Thm_Deps.thm_deps thy [thm]
      |> map (Thm_Name.print o #2)
      |> distinct (op =)
      |> sort_strings;
    val oracles =
      Thm_Deps.all_oracles [thm]
      |> map (fn ((name, _), _) => name)
      |> distinct (op =)
      |> sort_strings;
    val derivation_identity =
      (case Thm.derivation_id thm of
        SOME {{serial, theory_name}} =>
          theory_name ^ ":" ^ string_of_int serial ^ ":" ^
          Thm_Name.print (Thm.derivation_name thm)
      | NONE => error ("missing derivation identity for " ^ qualified));
  in
    map encode
      [ident, expected_theory, qualified, actual_theory, proposition,
       cat_lines oracles, cat_lines dependencies, derivation_identity]
    |> space_implode "\\t"
  end;

val rows = map audit_anchor specifications;
val _ =
  File.write (Path.explode {_isabelle_quote(str(output_path))})
    (cat_lines rows ^ "\\n");
\\<close>

end
'''


def _available_thread_count() -> int:
    try:
        return max(1, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        return max(1, os.cpu_count() or 1)


def _host_ref(path: str, repositories: dict[str, Path]) -> Path:
    repository, relative = path.split(":", 1)
    if repository not in repositories:
        raise AssuranceError(f"unknown repository in adapter path: {repository}")
    root = repositories[repository].resolve()
    resolved = (root / relative).resolve()
    if not resolved.is_relative_to(root):
        raise AssuranceError(f"adapter path escapes repository {repository}: {relative}")
    return resolved


def _write_log(output: Path, name: str, stdout: str, stderr: str) -> dict[str, str]:
    path = output / name
    path.write_text(stdout + ("\n[stderr]\n" + stderr if stderr else ""), encoding="utf-8")
    return {"path": name, "sha256": file_sha256(path)}


def _fontconfig(toolchain_root: Path, audit: Path, home: Path) -> dict[str, str]:
    candidates = sorted((toolchain_root / "contrib").glob("isabelle_fonts-*/ttf-hinted"))
    if len(candidates) != 1:
        raise AssuranceError("accepted Isabelle toolchain must contain one isabelle_fonts component")
    config = audit / "fonts.conf"
    config.write_text(
        "<?xml version=\"1.0\"?>\n"
        "<!DOCTYPE fontconfig SYSTEM \"urn:fontconfig:fonts.dtd\">\n"
        "<fontconfig>\n"
        "  <include>/etc/fonts/fonts.conf</include>\n"
        f"  <dir>{escape(str(candidates[0].resolve()))}</dir>\n"
        f"  <cachedir>{escape(str((home / '.cache/fontconfig').resolve()))}</cachedir>\n"
        "</fontconfig>\n",
        encoding="utf-8",
    )
    return {
        "FONTCONFIG_FILE": str(config.resolve()),
        "FONTCONFIG_PATH": "/etc/fonts",
        "XDG_CACHE_HOME": str((home / ".cache").resolve()),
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
        (
            ident,
            theory,
            lookup,
            actual,
            proposition,
            oracle_text,
            dependency_text,
            derivation_identity,
        ) = map(_decode, fields)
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
                "derivation_sha256": hashlib.sha256(
                    "\0".join(
                        (
                            actual,
                            proposition,
                            oracle_text,
                            dependency_text,
                            derivation_identity,
                        )
                    ).encode("utf-8")
                ).hexdigest(),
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
    toolchain_root: Path,
) -> list[dict[str, str]]:
    roots = {ident: path.resolve() for ident, path in materialized.items()}
    accepted_toolchain = toolchain_root.resolve()
    sources: dict[str, dict[str, str]] = {}
    for raw in listing.splitlines():
        value = raw.strip()
        path = Path(value)
        if not path.is_absolute() or path.suffix != ".thy":
            continue
        resolved = path.resolve()
        for repository, root in roots.items():
            if resolved.is_relative_to(root):
                relative = resolved.relative_to(root).as_posix()
                if not resolved.is_file():
                    raise AssuranceError(f"Isabelle listed missing local source: {value}")
                ref = f"{repository}:{relative}"
                sources[ref] = {"ref": ref, "sha256": file_sha256(resolved)}
                break
        else:
            if not resolved.is_relative_to(accepted_toolchain):
                raise AssuranceError(f"Isabelle used source outside bound repositories: {value}")
    return [sources[key] for key in sorted(sources)]


def run_isabelle_validation(
    job: dict[str, Any],
    trust_policy: dict[str, Any],
    materialized: dict[str, Path],
    work: Path,
    verify_toolchain: bool = True,
) -> dict[str, Any]:
    if job.get("adapter") != "isabelle.v1":
        raise AssuranceError("Isabelle adapter received another adapter kind")
    output = work / "output"
    home = work / "home"
    audit = work / "audit"
    output.mkdir(parents=True, exist_ok=False)
    home.mkdir(parents=True, exist_ok=False)
    audit.mkdir(parents=True, exist_ok=False)
    repository_digests: dict[str, str] = {}
    if verify_toolchain:
        try:
            repository_digests = {
                ident: tree_sha256(path)
                for ident, path in materialized.items()
            }
        except (OSError, ValueError) as exc:
            raise AssuranceError(f"cannot measure materialized repositories: {exc}") from exc
    session = str(job["session"])
    (audit / "ROOT").write_text(_audit_root(session), encoding="utf-8")
    (audit / f"{AUDIT_THEORY}.thy").write_text(
        _audit_theory(
            session,
            list(job.get("anchors", [])),
            output / "audit.tsv",
        ),
        encoding="utf-8",
    )
    toolchain_root = Path(trust_policy["toolchain_root"]).resolve()
    executable = toolchain_root / "bin" / "isabelle"
    font_environment = _fontconfig(toolchain_root, audit, home)
    runner = ProcessRunner(toolchain_root, home)
    session_root = _host_ref(str(job["session_root"]), materialized)
    timeout = int(job["timeout_seconds"])
    memory = int(job["memory_mb"])
    threads = _available_thread_count()
    build_command = [
        str(executable),
        "build",
        "-b",
        "-o",
        "quick_and_dirty=false",
        "-o",
        "skip_proofs=false",
        "-o",
        f"threads={threads}",
        "-o",
        f"timeout={timeout}",
        "-D",
        str(session_root),
        str(job["session"]),
    ]
    build = runner.run(
        build_command,
        cwd=session_root,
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
            str(executable),
            "build",
            "-n",
            "-l",
            "-D",
            str(session_root),
            str(job["session"]),
        ],
        cwd=session_root,
        timeout_seconds=min(timeout, 300),
        memory_mb=memory,
        extra_env=font_environment,
    )
    artifacts.append(_write_log(output, "sources.log", listing.stdout, listing.stderr))
    if listing.status != "completed":
        raise AssuranceError(f"Isabelle source listing {listing.status}")
    sources = _source_closure(listing.stdout, materialized, toolchain_root)
    audit_command = [
        str(executable),
        "build",
        "-o",
        "quick_and_dirty=false",
        "-o",
        "skip_proofs=false",
        "-o",
        "threads=1",
        "-o",
        f"timeout={timeout}",
        "-d",
        str(session_root),
        "-D",
        str(audit),
        AUDIT_SESSION,
    ]
    audit_run = runner.run(
        audit_command,
        cwd=session_root,
        timeout_seconds=timeout,
        memory_mb=memory,
        extra_env=font_environment,
    )
    artifacts.append(
        _write_log(
            output,
            "audit.log",
            f"[command]\n{shlex.join(audit_command)}\n\n{audit_run.stdout}",
            audit_run.stderr,
        )
    )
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
    if verify_toolchain:
        try:
            toolchain_digest = tree_sha256(Path(trust_policy["toolchain_root"]))
        except (OSError, ValueError) as exc:
            raise AssuranceError(f"cannot remeasure Isabelle toolchain: {exc}") from exc
        if toolchain_digest != trust_policy.get("toolchain_sha256"):
            raise AssuranceError("Isabelle toolchain changed during assurance execution")
        try:
            changed_repositories = sorted(
                ident
                for ident, path in materialized.items()
                if tree_sha256(path) != repository_digests.get(ident)
            )
        except (OSError, ValueError) as exc:
            raise AssuranceError(f"cannot remeasure materialized repositories: {exc}") from exc
        if changed_repositories:
            raise AssuranceError(
                "materialized repositories changed during assurance execution: "
                f"{changed_repositories}"
            )
    for anchor in anchors:
        if anchor["skip_proof"]:
            raise AssuranceError(
                f"Isabelle anchor depends on skip_proof: {anchor['id']}"
            )
        if anchor["oracles"]:
            raise AssuranceError(
                f"Isabelle anchor depends on Isabelle oracles: {anchor['id']}"
            )
    result = {
        "execution": {
            "status": "completed",
            "build_duration_ms": build.duration_ms,
            "audit_duration_ms": audit_run.duration_ms,
        },
        "sources": sources,
        "anchors": anchors,
        "artifacts": artifacts,
    }
    shutil.rmtree(home)
    shutil.rmtree(audit)
    return result


def run_isabelle_job(
    contract: dict[str, Any],
    job: dict[str, Any],
    trust_policy: dict[str, Any],
    materialized: dict[str, Path],
    work: Path,
) -> dict[str, Any]:
    validation = run_isabelle_validation(
        job,
        trust_policy,
        materialized,
        work,
    )
    receipt: dict[str, Any] = {
        "schema_version": 1,
        "kind": "isabelle-proof.v1",
        "job": job["id"],
        "contract_sha256": contract["content_sha256"],
        "adapter": "isabelle.v1",
        "toolchain": job["trust"],
        **validation,
    }
    receipt["content_sha256"] = canonical_sha256(receipt)
    problems = verify_receipt(receipt, contract)
    if not problems.ok:
        raise AssuranceError("invalid generated receipt: " + "; ".join(problems.errors))
    return receipt
