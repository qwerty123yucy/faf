"""Qualified Isabelle2025-2 adapter (isabelle.v1): kernel build, Defs/Typedef zero-axiom audit, Term.aconv check, and Thm_Name sealing verification."""

from __future__ import annotations

import base64
import hashlib
import os
import shlex
import shutil
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from . import QUALIFIED_ISABELLE_VERSION
from .bundle import wrap_envelope
from .errors import AssuranceError
from .runner import ProcessRunner
from .schema_json import file_sha256
from .workspace import ref_for_resolved, resolve_repo_ref

AUDIT_SESSION = "FAF_Isabelle_Audit"
AUDIT_THEORY = "FAF_Isabelle_Audit"


def _isa_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _b64(value: str) -> str:
    return base64.b64encode(value.encode("utf-8")).decode("ascii")


def _b64_decode(value: str) -> str:
    try:
        return base64.b64decode(value.encode("ascii"), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise AssuranceError("malformed base64 field in Isabelle audit output") from exc


def _available_threads(override: int | None) -> int:
    if override is not None and override >= 1:
        return override
    try:
        return max(1, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        return max(1, os.cpu_count() or 1)


def _fontconfig_env(toolchain_root: Path, audit_dir: Path, home_dir: Path) -> dict[str, str]:
    candidates = sorted((toolchain_root / "contrib").glob("isabelle_fonts-*/ttf-hinted"))
    if not candidates or not Path("/etc/fonts/fonts.conf").is_file():
        return {}
    conf = audit_dir / "fonts.conf"
    conf.write_text(
        '<?xml version="1.0"?>\n'
        '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
        "<fontconfig>\n"
        "  <include>/etc/fonts/fonts.conf</include>\n"
        f"  <dir>{escape(str(candidates[0].resolve()))}</dir>\n"
        f"  <cachedir>{escape(str((home_dir / '.cache/fontconfig').resolve()))}</cachedir>\n"
        "</fontconfig>\n",
        encoding="utf-8",
    )
    return {
        "FONTCONFIG_FILE": str(conf.resolve()),
        "FONTCONFIG_PATH": "/etc/fonts",
    }


def _audit_root(parent_session: str) -> str:
    return (
        f"session {_isa_quote(AUDIT_SESSION)} = {_isa_quote(parent_session)} +\n"
        "  theories\n"
        f"    {_isa_quote(AUDIT_THEORY)}\n"
    )


def _audit_theory(
    parent_session: str,
    theory_name: str,
    theorem_name: str,
    contract_predicate: str | None,
    local_theory_names: list[str],
    output_tsv: Path,
    own_theory_names: list[str] | None = None,
) -> str:
    """Generate Isabelle2025-2 Pure/HOL kernel audit theory.

    Uses verified Isabelle2025-2 APIs:
    - Theory.defs_of + Defs.all_specifications_of for constant definitions
    - Typedef.type_definition (with Logic.unconstrainT OFCLASS premises) for typedef/record/datatype
    - Logic.dest_arity / Logic.dest_classrel (with OFCLASS premises) for typeclass instantiations
    - Module-boundary-scoped Proofterm/Thm_Deps walk so provider internal proofs are not conflated
      with consumer boundary violations, while consumer internal helpers are walked transitively
    - Syntax.read_term + HOLogic.mk_Trueprop + Term.aconv for contract_predicate matching
    """
    imports = sorted(
        {
            _isa_quote(f"{parent_session}.{theory_name}"),
            *(
                [_isa_quote(f"{parent_session}.{contract_predicate.split('.', 1)[0]}")]
                if contract_predicate
                else []
            ),
        }
    )
    local_prefixes = ", ".join(
        _isa_quote(_b64(f"{parent_session}.{t}."))
        for t in sorted(set(local_theory_names))
    ) + (
        ", "
        + ", ".join(_isa_quote(_b64(f"{t}.")) for t in sorted(set(local_theory_names)))
        if local_theory_names
        else ""
    )
    own_set = sorted(set(own_theory_names if own_theory_names is not None else [theory_name]))
    own_theories_ml = ", ".join(
        _isa_quote(_b64(name))
        for t in own_set
        for name in (f"{parent_session}.{t}", t)
    )
    own_prefixes_ml = ", ".join(
        _isa_quote(_b64(pref))
        for t in own_set
        for pref in (f"{parent_session}.{t}.", f"{t}.")
    )
    pred_b64 = _isa_quote(_b64(contract_predicate or ""))
    return f'''theory {AUDIT_THEORY}
  imports {" ".join(imports)}
begin

ML \\<open>
fun decode value = value |> Bytes.string |> Base64.decode |> Bytes.content;
fun encode value = value |> Bytes.string |> Base64.encode |> Bytes.content;

val parent_session = decode {_isa_quote(_b64(parent_session))};
val expected_theory = decode {_isa_quote(_b64(theory_name))};
val theorem_name = decode {_isa_quote(_b64(theorem_name))};
val contract_pred = decode {pred_b64};
val local_prefixes = map decode [{local_prefixes}];
val own_theories = map decode [{own_theories_ml}];
val own_prefixes = map decode [{own_prefixes_ml}];

val thy = Thy_Info.get_theory (parent_session ^ "." ^ expected_theory);
val qualified = expected_theory ^ "." ^ theorem_name;
val thm = Global_Theory.get_thm thy qualified;
val actual_theory = Thm.theory_name {{long = true}} thm;

val proposition =
  Syntax.string_of_term_global thy (Thm.full_prop_of thm)
  |> YXML.parse_body
  |> XML.content_of;

val oracles =
  Thm_Deps.all_oracles [thm]
  |> map (fn ((name, _), _) => name)
  |> distinct (op =)
  |> sort_strings;

(* Module-boundary-scoped proof graph walk:
   - Recurse through anonymous nodes and theorems belonging to the obligation's own module
     (catching consumer-local helpers that sneakily unfold a provider definition).
   - Stop at the boundary when entering a foreign module/library theorem so the provider's
     own internal proof of its exported contract lemma is not misattributed to the consumer. *)
val lookup = Global_Theory.lookup_thm_id thy;
fun is_own_node thm_node name =
  member (op =) own_theories (Proofterm.thm_node_theory_name thm_node)
  orelse exists (fn pref => String.isPrefix pref name) own_prefixes;

fun walk_boundary (i, thm_node) (seen, acc) =
  if Intset.member seen i then (seen, acc)
  else
    let
      val seen' = Intset.insert i seen;
      val thm_id = Proofterm.thm_id (i, thm_node);
      val name =
        (case lookup thm_id of
          SOME ((n, _), _) => n
        | NONE => #1 (Proofterm.thm_node_name thm_node));
    in
      if name = "" orelse is_own_node thm_node name then
        fold walk_boundary (Proofterm.thm_node_thms thm_node)
          (seen', if name = "" then acc else insert (op =) name acc)
      else
        (seen', insert (op =) name acc)
    end;

val (_, boundary_thms_raw) =
  fold walk_boundary (Thm.thm_deps (Thm.transfer thy thm)) (Intset.empty, []);
val transitive_thms =
  boundary_thms_raw
  |> filter (fn s => s <> "")
  |> distinct (op =)
  |> sort_strings;

(* Structural kernel check for conservative vs non-definitional local axioms in Isabelle2025-2 *)
val defs = Theory.defs_of thy;
val def_axiom_names =
  Defs.all_specifications_of defs
  |> maps #2
  |> map_filter #def
  |> Symtab.make_set;

fun is_inhabited_prem prem =
  (case HOLogic.dest_Trueprop prem of
    Const ("HOL.Ex", _) $ Abs (_, _, Const ("Set.member", _) $ Bound 0 $ _) => true
  | _ => false)
  handle TERM _ => false;

fun is_typedef_axiom tm =
  let
    val prems = Logic.strip_imp_prems tm;
    val concl = Logic.strip_imp_concl tm;
    val body = HOLogic.dest_Trueprop concl;
  in
    (case Term.strip_comb body of
      (Const ("Typedef.type_definition", _), [_, _, _]) =>
        (case rev prems of
          inh :: rest =>
            is_inhabited_prem inh andalso forall (can Logic.dest_of_class) rest
        | [] => false)
    | _ => false)
  end handle TERM _ => false;

fun is_sort_axiom tm =
  let
    val prems = Logic.strip_imp_prems tm;
    val concl = Logic.strip_imp_concl tm;
  in
    forall (can Logic.dest_of_class) prems
    andalso (can Logic.dest_arity concl orelse can Logic.dest_classrel concl)
  end;

fun is_conservative_axiom (ax_name, ax_tm) =
  Symtab.defined def_axiom_names ax_name
  orelse is_typedef_axiom ax_tm
  orelse is_sort_axiom ax_tm;

val candidate_axioms =
  Theory.all_axioms_of thy
  |> filter (fn (ax_name, ax_tm) =>
      exists (fn pref => String.isPrefix pref ax_name) local_prefixes
      andalso not (is_conservative_axiom (ax_name, ax_tm)))
  |> map fst
  |> distinct (op =)
  |> sort_strings;

val pred_matched =
  if contract_pred = "" then "true"
  else
    let
      val ctxt = Proof_Context.init_global thy;
      val raw_t = Syntax.read_term ctxt contract_pred;
      val expected_prop =
        if fastype_of raw_t = propT then raw_t
        else HOLogic.mk_Trueprop (Syntax.read_term ctxt ("(" ^ contract_pred ^ ") :: bool"));
    in
      if Term.aconv (Logic.unvarify_global (Thm.full_prop_of thm), Logic.unvarify_global expected_prop)
      then "true" else "false"
    end;

val row =
  map encode
    [actual_theory, proposition, cat_lines oracles, cat_lines candidate_axioms,
     cat_lines transitive_thms, pred_matched]
  |> space_implode "\\t";

val _ = File.write (Path.explode {_isa_quote(str(output_tsv))}) (row ^ "\\n");
\\<close>

end
'''


def _write_artifact(out_dir: Path, name: str, stdout: str, stderr: str = "") -> dict[str, str]:
    path = out_dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(stdout + (f"\n[stderr]\n{stderr}" if stderr else ""), encoding="utf-8")
    return {"path": name, "sha256": file_sha256(path)}


def _strip_fact_index(fact_name: str) -> str:
    """Normalize 'foo.simps(1)' -> 'foo.simps' if any index suffix is present."""
    if fact_name.endswith(")") and "(" in fact_name:
        base, idx = fact_name.rsplit("(", 1)
        if idx[:-1].isdigit():
            return base
    return fact_name


def _check_proofterm_sealing(
    obligation_module: str,
    session: str,
    transitive_thms: list[str],
    modules_model: list[dict[str, Any]],
) -> list[str]:
    """Verify transitive kernel theorem deps do not pull private theories or unexported definitions."""
    mod_by_id = {m["id"]: m for m in modules_model}
    current_mod = mod_by_id.get(obligation_module, {})
    allowed_deps = set(current_mod.get("dependencies", []))

    theory_to_mod_vis: dict[str, tuple[str, str]] = {}
    theory_sealed_defs: dict[str, set[str]] = {}
    exports_by_mod: dict[str, set[str]] = {}
    for m in modules_model:
        mid = m["id"]
        exports_by_mod[mid] = set(m.get("exports", []))
        for t in m.get("theories", []):
            theory_to_mod_vis[t["name"]] = (mid, t["visibility"])
            theory_sealed_defs[t["name"]] = set(t.get("definitions", []))

    violations: list[str] = []
    for raw_thm in transitive_thms:
        cleaned = _strip_fact_index(raw_thm)
        if cleaned.startswith(f"{session}."):
            cleaned = cleaned[len(session) + 1 :]
        if "." not in cleaned:
            continue
        thy_name, rest = cleaned.split(".", 1)
        if thy_name not in theory_to_mod_vis:
            continue
        provider_mod, vis = theory_to_mod_vis[thy_name]
        if provider_mod == obligation_module:
            continue
        if provider_mod not in allowed_deps:
            violations.append(f"undeclared-module:{cleaned}")
            continue
        if vis != "contract":
            violations.append(f"private-theory:{cleaned}")
            continue

        sealed_defs = theory_sealed_defs.get(thy_name, set())
        exported = exports_by_mod[provider_mod]
        for def_name in sealed_defs:
            for suffix in ("_def", ".simps", ".elims", ".cases", ".induct"):
                cand = f"{def_name}{suffix}"
                qual = f"{thy_name}.{cand}"
                if rest == cand and qual not in exported:
                    violations.append(f"unexported-def:{qual}")
        if rest.endswith("_def") and f"{thy_name}.{rest}" not in exported:
            base_def = rest[: -len("_def")]
            if base_def in sealed_defs:
                violations.append(f"unexported-def:{thy_name}.{rest}")
    return sorted(set(violations))


def run_isabelle_validation(
    obligation: dict[str, Any],
    modules_model: list[dict[str, Any]],
    trust_policy: dict[str, Any],
    repo_roots: dict[str, Path],
    work_dir: Path,
    *,
    shared_home_dir: Path | None = None,
    timeout_seconds: int = 1800,
    memory_mb: int | None = None,
    threads: int | None = None,
) -> dict[str, Any]:
    ver = str(trust_policy.get("toolchain_version", ""))
    if ver != QUALIFIED_ISABELLE_VERSION and not ver.startswith(f"{QUALIFIED_ISABELLE_VERSION}:"):
        raise AssuranceError(
            f"Isabelle obligation {obligation['id']} requires '{QUALIFIED_ISABELLE_VERSION}', got '{ver}'"
        )

    isa_cfg = obligation["isabelle"]
    session = str(isa_cfg["session"])
    theory = str(isa_cfg["theory"])
    theorem = str(isa_cfg["theorem"])
    contract_pred = isa_cfg.get("contract_predicate")

    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir = work_dir / "output"
    home_dir = (shared_home_dir if shared_home_dir is not None else (work_dir / "home")).resolve()
    audit_dir = work_dir / "audit"
    out_dir.mkdir(parents=True, exist_ok=True)
    home_dir.mkdir(parents=True, exist_ok=True)
    audit_dir.mkdir(parents=True, exist_ok=True)

    toolchain_root = Path(trust_policy["toolchain_root"]).resolve()
    exe = toolchain_root / "bin" / "isabelle"
    runner = ProcessRunner(home_dir, extra_path_dirs=[toolchain_root / "bin"])
    font_env = _fontconfig_env(toolchain_root, audit_dir, home_dir)

    session_root = resolve_repo_ref(str(isa_cfg["session_root"]), repo_roots)
    root_file = session_root / "ROOT"
    if not root_file.is_file():
        raise AssuranceError(f"missing Isabelle ROOT file: {root_file}")

    local_theory_names = [
        t["name"] for m in modules_model for t in m.get("theories", [])
    ]
    own_theory_names = [
        t["name"]
        for m in modules_model
        if m.get("id") == obligation["module"]
        for t in m.get("theories", [])
    ]
    audit_tsv = out_dir / "audit.tsv"
    (audit_dir / "ROOT").write_text(_audit_root(session), encoding="utf-8")
    (audit_dir / f"{AUDIT_THEORY}.thy").write_text(
        _audit_theory(
            session,
            theory,
            theorem,
            contract_pred,
            local_theory_names,
            audit_tsv,
            own_theory_names=own_theory_names,
        ),
        encoding="utf-8",
    )

    nthreads = _available_threads(threads)
    build_cmd = [
        str(exe),
        "build",
        "-b",
        "-o",
        "quick_and_dirty=false",
        "-o",
        "skip_proofs=false",
        "-o",
        f"threads={nthreads}",
        "-o",
        f"timeout={timeout_seconds}",
        "-D",
        str(session_root),
        session,
    ]
    build_run = runner.run(
        build_cmd,
        cwd=session_root,
        timeout_seconds=timeout_seconds,
        memory_mb=memory_mb,
        extra_env=font_env,
        cpu_time_multiplier=nthreads,
    )
    artifacts = [
        _write_artifact(
            out_dir,
            "build.log",
            f"[command]\n{shlex.join(build_cmd)}\n\n{build_run.stdout}",
            build_run.stderr,
        )
    ]
    if build_run.status != "completed":
        detail = (build_run.stdout + "\n" + build_run.stderr)[-3000:].strip()
        raise AssuranceError(f"Isabelle build {build_run.status} for {obligation['id']}: {detail}")

    list_run = runner.run(
        [str(exe), "build", "-n", "-l", "-D", str(session_root), session],
        cwd=session_root,
        timeout_seconds=min(timeout_seconds, 300),
        memory_mb=memory_mb,
        extra_env=font_env,
    )
    artifacts.append(_write_artifact(out_dir, "sources.log", list_run.stdout, list_run.stderr))
    if list_run.status != "completed":
        raise AssuranceError(f"Isabelle source listing failed for {obligation['id']}")

    sources_map: dict[str, str] = {}
    root_ref = ref_for_resolved(root_file, repo_roots)
    if root_ref:
        sources_map[root_ref] = file_sha256(root_file)
    for raw_line in list_run.stdout.splitlines():
        p = Path(raw_line.strip())
        if not p.is_absolute() or p.suffix != ".thy":
            continue
        resolved = p.resolve()
        ref = ref_for_resolved(resolved, repo_roots)
        if ref is not None:
            sources_map[ref] = file_sha256(resolved)
        elif not resolved.is_relative_to(toolchain_root):
            raise AssuranceError(f"Isabelle used theory outside bound repositories: {resolved}")

    declared_thy_refs = {
        t["ref"] for m in modules_model for t in m.get("theories", [])
    }
    undeclared_thys = sorted(
        ref for ref in sources_map if ref.endswith(".thy") and ref not in declared_thy_refs
    )
    if undeclared_thys:
        raise AssuranceError(f"Isabelle built undeclared local theories: {undeclared_thys}")

    audit_cmd = [
        str(exe),
        "build",
        "-o",
        "quick_and_dirty=false",
        "-o",
        "skip_proofs=false",
        "-o",
        "threads=1",
        "-o",
        f"timeout={timeout_seconds}",
        "-d",
        str(session_root),
        "-D",
        str(audit_dir),
        AUDIT_SESSION,
    ]
    audit_run = runner.run(
        audit_cmd,
        cwd=session_root,
        timeout_seconds=timeout_seconds,
        memory_mb=memory_mb,
        extra_env=font_env,
    )
    artifacts.append(
        _write_artifact(
            out_dir,
            "audit.log",
            f"[command]\n{shlex.join(audit_cmd)}\n\n{audit_run.stdout}",
            audit_run.stderr,
        )
    )
    if audit_run.status != "completed" or not audit_tsv.is_file():
        detail = (audit_run.stdout + "\n" + audit_run.stderr)[-3000:].strip()
        raise AssuranceError(f"Isabelle kernel audit failed for {obligation['id']}: {detail}")

    artifacts.append({"path": "audit.tsv", "sha256": file_sha256(audit_tsv)})
    fields = audit_tsv.read_text(encoding="utf-8").splitlines()[0].split("\t")
    if len(fields) != 6:
        raise AssuranceError("malformed Isabelle audit TSV row")
    actual_theory, proposition, oracle_txt, axiom_txt, deps_txt, pred_matched_txt = map(
        _b64_decode, fields
    )
    oracles = [x for x in oracle_txt.splitlines() if x]
    candidate_axioms = [x for x in axiom_txt.splitlines() if x]
    transitive_deps = [x for x in deps_txt.splitlines() if x]
    skip_proof = any(name.endswith("skip_proof") for name in oracles)
    pred_matched = pred_matched_txt == "true"

    expected_full_theory = f"{session}.{theory}"
    if actual_theory != expected_full_theory:
        raise AssuranceError(
            f"Isabelle theorem '{theorem}' belongs to '{actual_theory}', expected '{expected_full_theory}'"
        )
    if skip_proof or oracles:
        raise AssuranceError(f"Isabelle theorem depends on oracles: {oracles}")
    if candidate_axioms:
        raise AssuranceError(
            f"Isabelle candidate theories introduced non-definitional axioms: {candidate_axioms}"
        )
    if contract_pred is not None and not pred_matched:
        raise AssuranceError(
            f"Isabelle theorem '{theory}.{theorem}' proposition does not match governed '{contract_pred}'"
        )

    sealing_violations = _check_proofterm_sealing(
        obligation["module"], session, transitive_deps, modules_model
    )
    if sealing_violations:
        raise AssuranceError(
            f"Isabelle kernel proof violated contract sealing: {sealing_violations}"
        )

    if shared_home_dir is None:
        shutil.rmtree(home_dir, ignore_errors=True)
    shutil.rmtree(audit_dir, ignore_errors=True)
    return {
        "execution": {
            "outcome": "ok",
            "build_duration_ms": build_run.duration_ms,
            "audit_duration_ms": audit_run.duration_ms,
        },
        "sources": [{"ref": k, "sha256": sources_map[k]} for k in sorted(sources_map)],
        "evidence": {
            "session": session,
            "expected_theory": theory,
            "actual_theory": actual_theory,
            "theorem": theorem,
            "qualified_theorem": f"{theory}.{theorem}",
            "proposition": proposition,
            "proposition_sha256": hashlib.sha256(proposition.encode("utf-8")).hexdigest(),
            "contract_predicate": contract_pred,
            "contract_predicate_matched": pred_matched if contract_pred is not None else None,
            "grounding": list(isa_cfg.get("grounding", [])),
            "skip_proof": skip_proof,
            "oracles": oracles,
            "candidate_axioms": candidate_axioms,
            "sealing_violations": sealing_violations,
            "dependencies_count": len(transitive_deps),
        },
        "artifacts": artifacts,
    }


def run_isabelle_receipt(
    contract_sha256: str,
    obligation: dict[str, Any],
    modules_model: list[dict[str, Any]],
    public_toolchain: dict[str, Any],
    full_trust_policy: dict[str, Any],
    repo_roots: dict[str, Path],
    work_dir: Path,
    *,
    shared_home_dir: Path | None = None,
    timeout_seconds: int = 1800,
    memory_mb: int | None = None,
    threads: int | None = None,
) -> dict[str, Any]:
    validation = run_isabelle_validation(
        obligation,
        modules_model,
        full_trust_policy,
        repo_roots,
        work_dir,
        shared_home_dir=shared_home_dir,
        timeout_seconds=timeout_seconds,
        memory_mb=memory_mb,
        threads=threads,
    )
    payload = {
        "obligation_id": obligation["id"],
        "contract_sha256": contract_sha256,
        "adapter": "isabelle.v1",
        "tier": obligation["tier"],
        "status": obligation["status"],
        "toolchain": public_toolchain,
        **validation,
    }
    return wrap_envelope("faf.receipt", payload)
