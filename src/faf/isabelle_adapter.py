"""Qualified Isabelle2025-2 adapter (isabelle.v1): kernel build, Defs/Typedef zero-axiom audit, Term.aconv check, and Thm_Name sealing verification."""

from __future__ import annotations

import base64
import hashlib
import shlex
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from . import QUALIFIED_ISABELLE_VERSION
from .bundle import wrap_envelope
from .errors import AssuranceError
from .runner import ProcessRunner, available_cpu_slots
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
    return available_cpu_slots()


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


def _audit_theory_batch(
    parent_session: str,
    specs: Sequence[Mapping[str, Any]],
    local_theory_names: list[str],
    output_tsv: Path,
    *,
    local_sessions: Sequence[str] = (),
) -> str:
    """Generate Isabelle2025-2 Pure/HOL kernel audit theory for 1..K theorems in a session."""
    all_sessions = sorted(set(local_sessions) | {parent_session})
    import_set: set[str] = set()
    spec_ml_items: list[str] = []
    for sp in specs:
        tname = str(sp["theory_name"])
        thm_name = str(sp["theorem_name"])
        cpred = sp.get("contract_predicate")
        psess = str(sp.get("pred_session") or parent_session)
        own_raw = sp.get("own_theory_names")
        own_set = sorted(set(own_raw if own_raw is not None else [tname]))

        import_set.add(_isa_quote(f"{parent_session}.{tname}"))
        if cpred:
            import_set.add(_isa_quote(f"{psess}.{str(cpred).split('.', 1)[0]}"))

        own_theories_ml = ", ".join(
            _isa_quote(_b64(name))
            for t in own_set
            for name in ([*(f"{s}.{t}" for s in all_sessions), t])
        )
        own_prefixes_ml = ", ".join(
            _isa_quote(_b64(pref))
            for t in own_set
            for pref in ([*(f"{s}.{t}." for s in all_sessions), f"{t}."])
        )
        spec_ml_items.append(
            f"({_isa_quote(_b64(tname))}, {_isa_quote(_b64(thm_name))}, "
            f"{_isa_quote(_b64(str(cpred or '')))}, "
            f"[{own_theories_ml}], [{own_prefixes_ml}])"
        )

    imports = sorted(import_set)
    local_pref_items = [
        _isa_quote(_b64(f"{s}.{t}."))
        for s in all_sessions
        for t in sorted(set(local_theory_names))
    ] + [_isa_quote(_b64(f"{t}.")) for t in sorted(set(local_theory_names))]
    local_prefixes = ", ".join(local_pref_items)
    specs_ml = ",\n  ".join(spec_ml_items)

    return f'''theory {AUDIT_THEORY}
  imports {" ".join(imports)}
begin

ML \\<open>
fun decode value = value |> Bytes.string |> Base64.decode |> Bytes.content;
fun encode value = value |> Bytes.string |> Base64.encode |> Bytes.content;

val parent_session = decode {_isa_quote(_b64(parent_session))};
val local_prefixes = map decode [{local_prefixes}];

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

fun audit_one (exp_thy_b64, thm_b64, pred_b64, own_thys_b64, own_prefs_b64) =
  let
    val expected_theory = decode exp_thy_b64;
    val theorem_name = decode thm_b64;
    val contract_pred = decode pred_b64;
    val own_theories = map decode own_thys_b64;
    val own_prefixes = map decode own_prefs_b64;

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

    val defs = Theory.defs_of thy;
    val def_axiom_names =
      Defs.all_specifications_of defs
      |> maps #2
      |> map_filter #def
      |> Symtab.make_set;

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

    fun strip_all_prop tm =
      let
        fun strip_meta (Const ("Pure.all", _) $ Abs (x, T, b)) acc = strip_meta b ((x, T) :: acc)
          | strip_meta t acc = (rev acc, t);
        val (meta_vars, t1) = strip_meta tm [];
        val t2 = HOLogic.dest_Trueprop t1 handle TERM _ => t1;
        fun strip_hol (Const ("HOL.All", _) $ Abs (x, T, b)) acc = strip_hol b ((x, T) :: acc)
          | strip_hol t acc = (rev acc, t);
        val (hol_vars, body) = strip_hol t2 [];
      in
        (meta_vars @ hol_vars, body)
      end;

    fun peel_args 0 t acc = SOME (t, acc)
      | peel_args n (f $ a) acc = peel_args (n - 1) f (a :: acc)
      | peel_args _ _ _ = NONE;

    val pred_matched =
      if contract_pred = "" then "true"
      else
        (let
          val ctxt = Proof_Context.init_global thy;
          val raw_t = Logic.unvarify_global (Syntax.read_term ctxt contract_pred);
          val thm_prop = Logic.unvarify_global (Thm.full_prop_of thm);
          val raw_ty = fastype_of raw_t;
        in
          if raw_ty = propT then
            if Term.aconv (thm_prop, raw_t) then "true" else "false"
          else if raw_ty = HOLogic.boolT then
            if Term.aconv (thm_prop, HOLogic.mk_Trueprop raw_t) then "true" else "false"
          else if Term.body_type raw_ty = HOLogic.boolT then
            let
              val k = length (Term.binder_types raw_ty);
              val (qvars, body) = strip_all_prop thm_prop;
              val matched_quant =
                if length qvars = k then
                  let
                    val lam = fold_rev (fn (x, T) => fn b => Abs (x, T, b)) qvars body;
                  in
                    Term.aconv (Envir.beta_eta_contract lam, Envir.beta_eta_contract raw_t)
                  end
                else false;
              val matched_free =
                if null qvars then
                  (case peel_args k body [] of
                    SOME (hd_fn, args) =>
                      let
                        val raw_frees = Term.add_free_names raw_t [];
                        fun distinct_fresh [] _ = true
                          | distinct_fresh (Free (n, _) :: rest) seen =
                              not (member (op =) seen n)
                              andalso not (member (op =) raw_frees n)
                              andalso distinct_fresh rest (n :: seen)
                          | distinct_fresh _ _ = false;
                      in
                        distinct_fresh args []
                        andalso Term.aconv (Envir.beta_eta_contract hd_fn, Envir.beta_eta_contract raw_t)
                      end
                  | NONE => false)
                else false;
            in
              if matched_quant orelse matched_free then "true" else "false"
            end
          else "err:contract_predicate must return bool or prop"
        end
        handle ERROR msg => "err:" ^ msg
             | TERM (msg, _) => "err:" ^ msg);
  in
    map encode
      [actual_theory, proposition, cat_lines oracles, cat_lines candidate_axioms,
       cat_lines transitive_thms, pred_matched]
    |> space_implode "\\t"
  end;

val rows = map audit_one [
  {specs_ml}
];

val _ = File.write (Path.explode {_isa_quote(str(output_tsv))}) (String.concatWith "\\n" rows ^ "\\n");
\\<close>

end
'''


def _audit_theory(
    parent_session: str,
    theory_name: str,
    theorem_name: str,
    contract_predicate: str | None,
    local_theory_names: list[str],
    output_tsv: Path,
    own_theory_names: list[str] | None = None,
    *,
    local_sessions: Sequence[str] = (),
    pred_session: str | None = None,
) -> str:
    return _audit_theory_batch(
        parent_session,
        [
            {
                "theory_name": theory_name,
                "theorem_name": theorem_name,
                "contract_predicate": contract_predicate,
                "own_theory_names": own_theory_names,
                "pred_session": pred_session,
            }
        ],
        local_theory_names,
        output_tsv,
        local_sessions=local_sessions,
    )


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
    *,
    local_sessions: Sequence[str] = (),
) -> list[str]:
    """Verify transitive kernel theorem deps do not pull private theories or unexported definitions."""
    mod_by_id = {m["id"]: m for m in modules_model}
    current_mod = mod_by_id.get(obligation_module, {})
    allowed_deps = set(current_mod.get("dependencies", []))
    known_sessions = set(local_sessions) | {session}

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
        if "." in cleaned:
            first_seg, rem = cleaned.split(".", 1)
            if first_seg in known_sessions and "." in rem:
                cleaned = rem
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


def run_isabelle_validation_batch(
    obligations: Sequence[dict[str, Any]],
    modules_model: list[dict[str, Any]],
    trust_policy: dict[str, Any],
    repo_roots: dict[str, Path],
    work_dirs: Mapping[str, Path],
    *,
    shared_home_dir: Path | None = None,
    session_roots_map: Mapping[str, str] | None = None,
    timeout_seconds: int = 1800,
    memory_mb: int | None = None,
    threads: int | None = None,
    collect_errors: bool = False,
) -> dict[str, dict[str, Any]]:
    """Validate 1..N Isabelle2025-2 obligations grouped by (session_root, session).

    Each distinct Isabelle session is built once, source-listed once, and kernel-audited
    once via a batched FAF_Isabelle_Audit theory, reducing 3*K JVM/heap cold starts to 3.
    """
    if not obligations:
        return {}
    ver = str(trust_policy.get("toolchain_version", ""))
    if ver != QUALIFIED_ISABELLE_VERSION and not ver.startswith(f"{QUALIFIED_ISABELLE_VERSION}:"):
        first_id = obligations[0]["id"]
        raise AssuranceError(
            f"Isabelle obligation {first_id} requires '{QUALIFIED_ISABELLE_VERSION}', got '{ver}'"
        )

    toolchain_root = Path(trust_policy["toolchain_root"]).resolve()
    exe = toolchain_root / "bin" / "isabelle"
    local_theory_names = [t["name"] for m in modules_model for t in m.get("theories", [])]
    declared_thy_refs = {t["ref"] for m in modules_model for t in m.get("theories", [])}

    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for obl in obligations:
        icfg = obl["isabelle"]
        key = (str(icfg["session_root"]), str(icfg["session"]))
        groups.setdefault(key, []).append(obl)

    results_by_id: dict[str, dict[str, Any]] = {}
    nthreads = _available_threads(threads)

    for (session_root_ref, session), group_obls in groups.items():
        first_work = work_dirs[group_obls[0]["id"]]
        first_work.mkdir(parents=True, exist_ok=True)
        home_dir = (shared_home_dir if shared_home_dir is not None else (first_work / "home")).resolve()
        batch_audit_dir = first_work / "audit"
        home_dir.mkdir(parents=True, exist_ok=True)
        batch_audit_dir.mkdir(parents=True, exist_ok=True)

        runner = ProcessRunner(home_dir, extra_path_dirs=[toolchain_root / "bin"])
        font_env = _fontconfig_env(toolchain_root, batch_audit_dir, home_dir)

        session_root = resolve_repo_ref(session_root_ref, repo_roots)
        root_file = session_root / "ROOT"
        try:
            if not root_file.is_file():
                raise AssuranceError(f"missing Isabelle ROOT file: {root_file}")

            resolved_session_dirs: dict[str, Path] = {session: session_root}
            other_root_dirs: list[Path] = []
            if session_roots_map:
                for s_name, s_ref in sorted(session_roots_map.items()):
                    s_dir = resolve_repo_ref(s_ref, repo_roots)
                    if (s_dir / "ROOT").is_file():
                        resolved_session_dirs[s_name] = s_dir
                        if s_dir != session_root and s_dir not in other_root_dirs:
                            other_root_dirs.append(s_dir)
            extra_d_flags = [arg for d in other_root_dirs for arg in ("-d", str(d))]
            local_sessions = sorted(resolved_session_dirs)

            specs_batch: list[dict[str, Any]] = []
            for obl in group_obls:
                icfg = obl["isabelle"]
                cpred = icfg.get("contract_predicate")
                pred_session = session
                if cpred:
                    pred_thy = str(cpred).split(".", 1)[0]
                    if not any(p.stem == pred_thy for p in session_root.rglob("*.thy")):
                        for s_name, s_dir in resolved_session_dirs.items():
                            if s_dir != session_root and any(
                                p.stem == pred_thy for p in s_dir.rglob("*.thy")
                            ):
                                pred_session = s_name
                                break
                own_theory_names = [
                    t["name"]
                    for m in modules_model
                    if m.get("id") == obl["module"]
                    for t in m.get("theories", [])
                ]
                specs_batch.append(
                    {
                        "theory_name": str(icfg["theory"]),
                        "theorem_name": str(icfg["theorem"]),
                        "contract_predicate": cpred,
                        "own_theory_names": own_theory_names,
                        "pred_session": pred_session,
                    }
                )

            batch_tsv = (
                (work_dirs[group_obls[0]["id"]] / "output" / "audit.tsv")
                if len(group_obls) == 1
                else (batch_audit_dir / "batch_audit.tsv")
            )
            batch_tsv.parent.mkdir(parents=True, exist_ok=True)
            (batch_audit_dir / "ROOT").write_text(_audit_root(session), encoding="utf-8")
            (batch_audit_dir / f"{AUDIT_THEORY}.thy").write_text(
                _audit_theory_batch(
                    session,
                    specs_batch,
                    local_theory_names,
                    batch_tsv,
                    local_sessions=local_sessions,
                ),
                encoding="utf-8",
            )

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
                *extra_d_flags,
                "-D",
                str(session_root),
                session,
            ]
            build_run = runner.run(
                build_cmd,
                cwd=session_root,
                timeout_seconds=timeout_seconds + 20,
                memory_mb=memory_mb,
                extra_env=font_env,
                cpu_time_multiplier=nthreads,
            )
            build_log_txt = f"[command]\n{shlex.join(build_cmd)}\n\n{build_run.stdout}"
            if build_run.status != "completed":
                for obl in group_obls:
                    _write_artifact(
                        work_dirs[obl["id"]] / "output", "build.log", build_log_txt, build_run.stderr
                    )
                detail = (build_run.stdout + "\n" + build_run.stderr)[-3000:].strip()
                raise AssuranceError(
                    f"Isabelle build {build_run.status} for {group_obls[0]['id']} ({session}): {detail}"
                )

            list_run = runner.run(
                [str(exe), "build", "-n", "-l", *extra_d_flags, "-D", str(session_root), session],
                cwd=session_root,
                timeout_seconds=min(timeout_seconds, 300),
                memory_mb=memory_mb,
                extra_env=font_env,
            )
            if list_run.status != "completed":
                raise AssuranceError(f"Isabelle source listing failed for {session}")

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
                    for other_dir in other_root_dirs:
                        if resolved.is_relative_to(other_dir):
                            other_root_file = other_dir / "ROOT"
                            other_root_ref = ref_for_resolved(other_root_file, repo_roots)
                            if other_root_ref and other_root_ref not in sources_map:
                                sources_map[other_root_ref] = file_sha256(other_root_file)
                elif not resolved.is_relative_to(toolchain_root):
                    raise AssuranceError(
                        f"Isabelle used theory outside bound repositories: {resolved}"
                    )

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
                *extra_d_flags,
                "-d",
                str(session_root),
                "-D",
                str(batch_audit_dir),
                AUDIT_SESSION,
            ]
            audit_run = runner.run(
                audit_cmd,
                cwd=session_root,
                timeout_seconds=timeout_seconds + 20,
                memory_mb=memory_mb,
                extra_env=font_env,
            )
            audit_log_txt = f"[command]\n{shlex.join(audit_cmd)}\n\n{audit_run.stdout}"
            if audit_run.status != "completed" or not batch_tsv.is_file():
                for obl in group_obls:
                    out_d = work_dirs[obl["id"]] / "output"
                    _write_artifact(out_d, "build.log", build_log_txt, build_run.stderr)
                    _write_artifact(out_d, "audit.log", audit_log_txt, audit_run.stderr)
                detail = (audit_run.stdout + "\n" + audit_run.stderr)[-3000:].strip()
                raise AssuranceError(f"Isabelle kernel audit failed for {session}: {detail}")

            raw_rows = batch_tsv.read_text(encoding="utf-8").splitlines()
            if len(raw_rows) != len(group_obls):
                raise AssuranceError(
                    f"malformed Isabelle audit TSV row count for {session}: expected {len(group_obls)}, got {len(raw_rows)}"
                )

            sources_list = [{"ref": k, "sha256": sources_map[k]} for k in sorted(sources_map)]

            for idx, (obl, row_line) in enumerate(zip(group_obls, raw_rows)):
                oid = obl["id"]
                icfg = obl["isabelle"]
                theory = str(icfg["theory"])
                theorem = str(icfg["theorem"])
                contract_pred = icfg.get("contract_predicate")
                out_dir = work_dirs[oid] / "output"
                out_dir.mkdir(parents=True, exist_ok=True)
                obl_tsv = out_dir / "audit.tsv"
                if obl_tsv != batch_tsv:
                    obl_tsv.write_text(row_line + "\n", encoding="utf-8")

                artifacts = [
                    _write_artifact(out_dir, "build.log", build_log_txt, build_run.stderr),
                    _write_artifact(out_dir, "sources.log", list_run.stdout, list_run.stderr),
                    _write_artifact(out_dir, "audit.log", audit_log_txt, audit_run.stderr),
                    {"path": "audit.tsv", "sha256": file_sha256(obl_tsv)},
                ]

                try:
                    fields = row_line.split("\t")
                    if len(fields) != 6:
                        raise AssuranceError(f"malformed Isabelle audit TSV row for {oid}")
                    (
                        actual_theory,
                        proposition,
                        oracle_txt,
                        axiom_txt,
                        deps_txt,
                        pred_matched_txt,
                    ) = map(_b64_decode, fields)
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
                    if contract_pred is not None and pred_matched_txt.startswith("err:"):
                        detail_err = " ".join(pred_matched_txt[4:].split())
                        raise AssuranceError(
                            f"Isabelle contract_predicate '{contract_pred}' failed to elaborate against "
                            f"'{theory}.{theorem}': {detail_err} "
                            "[fix: ensure contract_predicate is a bool/prop definition matching the theorem proposition]"
                        )
                    if contract_pred is not None and not pred_matched:
                        raise AssuranceError(
                            f"Isabelle theorem '{theory}.{theorem}' proposition does not match governed '{contract_pred}'"
                        )

                    sealing_violations = _check_proofterm_sealing(
                        obl["module"],
                        session,
                        transitive_deps,
                        modules_model,
                        local_sessions=local_sessions,
                    )
                    if sealing_violations:
                        raise AssuranceError(
                            f"Isabelle kernel proof violated contract sealing: {sealing_violations}"
                        )

                    results_by_id[oid] = {
                        "execution": {
                            "outcome": "ok",
                            "build_duration_ms": build_run.duration_ms if idx == 0 else 0,
                            "audit_duration_ms": audit_run.duration_ms if idx == 0 else 0,
                        },
                        "sources": sources_list,
                        "evidence": {
                            "session": session,
                            "expected_theory": theory,
                            "actual_theory": actual_theory,
                            "theorem": theorem,
                            "qualified_theorem": f"{theory}.{theorem}",
                            "proposition": proposition,
                            "proposition_sha256": hashlib.sha256(
                                proposition.encode("utf-8")
                            ).hexdigest(),
                            "contract_predicate": contract_pred,
                            "contract_predicate_matched": (
                                pred_matched if contract_pred is not None else None
                            ),
                            "grounding": list(icfg.get("grounding", [])),
                            "skip_proof": skip_proof,
                            "oracles": oracles,
                            "candidate_axioms": candidate_axioms,
                            "sealing_violations": sealing_violations,
                            "dependencies_count": len(transitive_deps),
                        },
                        "artifacts": artifacts,
                    }
                except AssuranceError as exc:
                    if not collect_errors:
                        raise
                    results_by_id[oid] = {"error": str(exc)}
        except AssuranceError as exc:
            if not collect_errors:
                raise
            for obl in group_obls:
                results_by_id.setdefault(obl["id"], {"error": str(exc)})
        finally:
            if shared_home_dir is None:
                shutil.rmtree(home_dir, ignore_errors=True)
            shutil.rmtree(batch_audit_dir, ignore_errors=True)

    return results_by_id


def run_isabelle_validation(
    obligation: dict[str, Any],
    modules_model: list[dict[str, Any]],
    trust_policy: dict[str, Any],
    repo_roots: dict[str, Path],
    work_dir: Path,
    *,
    shared_home_dir: Path | None = None,
    session_roots_map: Mapping[str, str] | None = None,
    timeout_seconds: int = 1800,
    memory_mb: int | None = None,
    threads: int | None = None,
) -> dict[str, Any]:
    oid = obligation["id"]
    batch_res = run_isabelle_validation_batch(
        [obligation],
        modules_model,
        trust_policy,
        repo_roots,
        {oid: work_dir},
        shared_home_dir=shared_home_dir,
        session_roots_map=session_roots_map,
        timeout_seconds=timeout_seconds,
        memory_mb=memory_mb,
        threads=threads,
    )
    return batch_res[oid]


def run_isabelle_receipt_batch(
    contract_sha256: str,
    obligations: Sequence[dict[str, Any]],
    modules_model: list[dict[str, Any]],
    public_toolchain: dict[str, Any],
    full_trust_policy: dict[str, Any],
    repo_roots: dict[str, Path],
    work_dirs: Mapping[str, Path],
    *,
    shared_home_dir: Path | None = None,
    session_roots_map: Mapping[str, str] | None = None,
    timeout_seconds: int = 1800,
    memory_mb: int | None = None,
    threads: int | None = None,
) -> dict[str, dict[str, Any]]:
    validations = run_isabelle_validation_batch(
        obligations,
        modules_model,
        full_trust_policy,
        repo_roots,
        work_dirs,
        shared_home_dir=shared_home_dir,
        session_roots_map=session_roots_map,
        timeout_seconds=timeout_seconds,
        memory_mb=memory_mb,
        threads=threads,
    )
    receipts: dict[str, dict[str, Any]] = {}
    for obl in obligations:
        oid = obl["id"]
        payload = {
            "obligation_id": oid,
            "contract_sha256": contract_sha256,
            "adapter": "isabelle.v1",
            "tier": obl["tier"],
            "status": obl["status"],
            "toolchain": public_toolchain,
            **validations[oid],
        }
        receipts[oid] = wrap_envelope("faf.receipt", payload)
    return receipts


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
    session_roots_map: Mapping[str, str] | None = None,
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
        session_roots_map=session_roots_map,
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
