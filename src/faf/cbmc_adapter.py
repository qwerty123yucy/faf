"""Qualified CBMC adapter (cbmc.v1): leaf C simulation, pure C spec inductive checks, symbol/stub provenance audit, whole-harness non-vacuity, and mutation gate."""

from __future__ import annotations

import json
import shlex
import shutil
from pathlib import Path
from typing import Any

from .bundle import wrap_envelope
from .c_syntax import (
    external_defs_in_files,
    extract_c_assumptions,
    find_calls_in_harness_assertions,
    parse_cbmc_symbol_table_text,
)
from .errors import AssuranceError
from .runner import ProcessRunner
from .schema_json import file_sha256

SYSTEM_INCLUDE_PREFIXES = (
    Path("/usr/include"),
    Path("/usr/local/include"),
    Path("/usr/lib/gcc"),
    Path("/usr/lib/llvm"),
    Path("/usr/lib/clang"),
    Path("/lib/gcc"),
    Path("/lib/clang"),
)

ALLOWED_BODYLESS_BUILTINS = {
    "__assert_fail",
    "__CPROVER_assume",
    "abort",
    "exit",
}

CHECK_FLAG_MAP: dict[str, tuple[str, str | None]] = {
    "bounds": ("--bounds-check", "--no-bounds-check"),
    "pointer": ("--pointer-check", "--no-pointer-check"),
    "signed-overflow": ("--signed-overflow-check", None),
    "unsigned-overflow": ("--unsigned-overflow-check", None),
    "div-by-zero": ("--div-by-zero-check", None),
}


def build_cbmc_check_flags(disable_checks: set[str]) -> list[str]:
    flags: list[str] = []
    for name, (on_flag, off_flag) in CHECK_FLAG_MAP.items():
        if name in disable_checks:
            if off_flag is not None:
                flags.append(off_flag)
        else:
            flags.append(on_flag)
    return flags


def cbmc_arch_name(arch: str) -> str:
    return {"arm64": "arm64", "arm32": "arm", "riscv64": "riscv64", "x86_64": "x86_64"}.get(
        arch, "arm64"
    )


def _is_allowed_bodyless(name: str) -> bool:
    return (
        name in ALLOWED_BODYLESS_BUILTINS
        or name.startswith("__CPROVER_")
        or name.startswith("nondet_")
        or name.startswith("__VERIFIER_nondet_")
    )


def _is_system_header(path: Path) -> bool:
    resolved = path.resolve()
    return any(
        resolved.is_relative_to(prefix) for prefix in SYSTEM_INCLUDE_PREFIXES if prefix.exists()
    )


def _parse_make_deps(dep_output: str) -> list[Path]:
    joined = dep_output.replace("\\\r\n", " ").replace("\\\n", " ")
    if ":" in joined:
        cleaned_lines: list[str] = []
        for raw_line in dep_output.replace("\\\r\n", " ").replace("\\\n", " ").splitlines():
            if ":" in raw_line:
                raw_line = raw_line.split(":", 1)[1]
            cleaned_lines.append(raw_line)
        joined = " ".join(cleaned_lines)
    tokens: list[str] = []
    current: list[str] = []
    i = 0
    while i < len(joined):
        ch = joined[i]
        if ch == "\\" and i + 1 < len(joined) and joined[i + 1] == " ":
            current.append(" ")
            i += 2
            continue
        if ch.isspace():
            if current:
                tokens.append("".join(current))
                current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    if current:
        tokens.append("".join(current))
    return [Path(tok) for tok in tokens if tok]


def resolve_repo_ref(ref: str, repo_roots: dict[str, Path]) -> Path:
    repo, rel = ref.split(":", 1)
    if repo not in repo_roots:
        raise AssuranceError(f"unbound repository '{repo}' in reference '{ref}'")
    root = repo_roots[repo].resolve()
    resolved = (root / rel).resolve()
    if not resolved.is_relative_to(root):
        raise AssuranceError(f"path escapes repository '{repo}': {ref}")
    return resolved


def ref_for_resolved(path: Path, repo_roots: dict[str, Path]) -> str | None:
    resolved = path.resolve()
    matches = [
        (ident, root.resolve())
        for ident, root in repo_roots.items()
        if resolved.is_relative_to(root.resolve())
    ]
    if not matches:
        return None
    ident, root = max(matches, key=lambda item: len(item[1].parts))
    return f"{ident}:{resolved.relative_to(root).as_posix()}"


def parse_cbmc_json(stdout: str, context: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        snippet = stdout[-1000:].strip()
        raise AssuranceError(f"CBMC {context} did not return valid JSON: {exc}: {snippet}") from exc
    if not isinstance(data, list):
        raise AssuranceError(f"CBMC {context} JSON root is not a list")
    return [item for item in data if isinstance(item, dict)]


def extract_error_messages(items: list[dict[str, Any]]) -> str:
    msgs = [
        str(item.get("messageText", "")).strip()
        for item in items
        if item.get("messageType") in {"ERROR", "WARNING"} and item.get("messageText")
    ]
    return "; ".join(msgs[-5:])


def extract_compact_failures(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []

    def collect_from_record(rec: dict[str, Any]) -> None:
        loc = rec.get("sourceLocation") if isinstance(rec.get("sourceLocation"), dict) else {}
        trace_steps: list[dict[str, Any]] = []
        raw_trace = rec.get("trace")
        if isinstance(raw_trace, list):
            for step in raw_trace:
                if not isinstance(step, dict):
                    continue
                if step.get("stepType") == "failure" and not loc:
                    sloc = step.get("sourceLocation")
                    if isinstance(sloc, dict):
                        loc = sloc
                if step.get("stepType") == "assignment" and not step.get("hidden", False):
                    lhs = step.get("lhs")
                    val = step.get("value", {})
                    val_str = val.get("data") if isinstance(val, dict) else str(val)
                    if isinstance(lhs, str) and not lhs.startswith("__CPROVER_"):
                        trace_steps.append(
                            {
                                "lhs": lhs,
                                "value": str(val_str),
                                "line": step.get("sourceLocation", {}).get("line")
                                if isinstance(step.get("sourceLocation"), dict)
                                else None,
                            }
                        )
        failures.append(
            {
                "property": rec.get("property"),
                "description": rec.get("description"),
                "file": loc.get("file"),
                "function": loc.get("function"),
                "line": loc.get("line"),
                "trace_tail": trace_steps[-12:],
            }
        )

    for item in items:
        if item.get("status") == "failed" and isinstance(item.get("property"), str):
            collect_from_record(item)
        for res in item.get("result", []) if isinstance(item.get("result"), list) else []:
            if isinstance(res, dict) and res.get("status") == "FAILURE":
                collect_from_record(res)
    return failures


def _write_artifact(out_dir: Path, name: str, content: str) -> dict[str, str]:
    path = out_dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return {"path": name, "sha256": file_sha256(path)}


def _check_transitive_c_sealing(
    obligation_id: str,
    obligation_module: str,
    consumed_refs: set[str],
    modules_model: list[dict[str, Any]] | None,
) -> tuple[list[str], set[str]]:
    """Verify transitive C headers respect module ownership and sealing."""
    if not modules_model:
        return [], set()
    mod_by_id = {m["id"]: m for m in modules_model}
    allowed_deps = set(mod_by_id.get(obligation_module, {}).get("dependencies", []))

    owner_map: dict[str, tuple[str, str]] = {}
    all_contracts: set[str] = set()
    for m in modules_model:
        mid = m["id"]
        for cref in m.get("contracts", []):
            if cref.endswith(".h"):
                owner_map[cref] = (mid, "contract")
                all_contracts.add(cref)
        for cf in m.get("c_files", []):
            owner_map[cf["ref"]] = (mid, cf["visibility"])
            if cf["visibility"] == "contract" and cf["ref"].endswith(".h"):
                all_contracts.add(cf["ref"])

    used_contracts: list[str] = []
    for ref in sorted(consumed_refs):
        if ref in all_contracts:
            used_contracts.append(ref)
        if ref.startswith("proof:") and ref.endswith(".h") and not ref.startswith("proof:c_shims/"):
            if ref not in owner_map:
                raise AssuranceError(
                    f"CBMC obligation {obligation_id} includes unowned local header '{ref}' "
                    "[fix: declare it in modules.toml under 'contracts' or 'private', "
                    "or place hardware assembly overrides under 'proof:c_shims/']"
                )
        if ref not in owner_map:
            continue
        provider_mod, provider_vis = owner_map[ref]
        if provider_mod == obligation_module:
            continue
        if provider_mod not in allowed_deps:
            raise AssuranceError(
                f"CBMC obligation {obligation_id} ({obligation_module}) transitively includes "
                f"'{ref}' owned by '{provider_mod}' without a declared module dependency "
                f"[fix: add '{provider_mod}' to '{obligation_module}.dependencies' in modules.toml]"
            )
        if provider_vis != "contract":
            raise AssuranceError(
                f"CBMC obligation {obligation_id} ({obligation_module}) transitively includes "
                f"private C file '{ref}' of module '{provider_mod}' "
                f"[fix: include only '{provider_mod}' public contract headers]"
            )
    return used_contracts, all_contracts


def run_cbmc_validation(
    obligation: dict[str, Any],
    arch: str,
    trust_policy: dict[str, Any],
    repo_roots: dict[str, Path],
    work_dir: Path,
    *,
    modules_model: list[dict[str, Any]] | None = None,
    timeout_seconds: int = 300,
    memory_mb: int | None = None,
) -> dict[str, Any]:
    cbmc_cfg = obligation["cbmc"]
    status_goal = obligation["status"]
    entry = str(cbmc_cfg["entry"])
    unwind = int(cbmc_cfg["unwind"])
    declared_stubs = set(cbmc_cfg.get("stubs", []))
    disabled_checks = set(cbmc_cfg.get("disable_checks", []))
    check_flags = build_cbmc_check_flags(disabled_checks)

    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir = work_dir / "output"
    home_dir = work_dir / "home"
    out_dir.mkdir(parents=True, exist_ok=True)
    home_dir.mkdir(parents=True, exist_ok=True)

    cbmc_exe = Path(trust_policy["cbmc_path"]).resolve()
    cc_exe = Path(trust_policy["cc_path"]).resolve()
    runner = ProcessRunner(home_dir, extra_path_dirs=[cbmc_exe.parent, cc_exe.parent])

    harness_path = resolve_repo_ref(cbmc_cfg["harness"], repo_roots)
    call_violations = find_calls_in_harness_assertions(harness_path, declared_stubs)
    if call_violations:
        lineno, fn_name, callee, raw_cond = call_violations[0]
        raise AssuranceError(
            f"{cbmc_cfg['harness']}:{lineno}: function '{fn_name}' calls function '{callee}(...)' directly inside "
            f"assert({raw_cond}) [fix: assign return value of '{callee}(...)' to a local variable before assert(...)]"
        )

    source_refs: list[str] = list(cbmc_cfg.get("sources", []))
    source_paths = [resolve_repo_ref(ref, repo_roots) for ref in source_refs]
    include_dirs = [resolve_repo_ref(ref, repo_roots) for ref in cbmc_cfg.get("includes", [])]
    define_flags = [f"-D{d}" for d in cbmc_cfg.get("defines", [])]
    include_flags = [f"-I{inc}" for inc in include_dirs]
    cbmc_arch = cbmc_arch_name(arch)

    # Step 1: Preprocessor header closure via gcc -M
    dep_cmd = [
        str(cc_exe),
        "-M",
        *define_flags,
        *include_flags,
        *[str(p) for p in source_paths],
        str(harness_path),
    ]
    dep_run = runner.run(dep_cmd, cwd=home_dir, timeout_seconds=min(timeout_seconds, 60))
    if dep_run.status != "completed":
        raise AssuranceError(
            f"C preprocessor dependency scan failed for {obligation['id']}: "
            f"{(dep_run.stderr or dep_run.stdout).strip()}"
        )
    dep_paths = _parse_make_deps(dep_run.stdout)
    consumed_sources: dict[str, str] = {}
    assumptions_found: list[dict[str, Any]] = []

    for dep in dep_paths:
        resolved = dep.resolve()
        if not resolved.is_file():
            continue
        ref = ref_for_resolved(resolved, repo_roots)
        if ref is not None:
            consumed_sources[ref] = file_sha256(resolved)
        elif not _is_system_header(resolved):
            raise AssuranceError(
                f"CBMC included file outside bound repositories and system headers: {resolved}"
            )

    contract_headers_used, all_contract_c_set = _check_transitive_c_sealing(
        obligation["id"], obligation["module"], set(consumed_sources), modules_model
    )
    shim_headers_used: list[str] = []
    for ref in sorted(consumed_sources):
        resolved = resolve_repo_ref(ref, repo_roots)
        if ref in source_refs and not ref.startswith("proof:"):
            src_assumes = extract_c_assumptions(resolved, ref)
            if src_assumes:
                raise AssuranceError(
                    f"implementation source {ref} contains __CPROVER_assume "
                    "[fix: move assumptions to the CBMC harness]"
                )
        elif ref in all_contract_c_set:
            c_assumes = extract_c_assumptions(resolved, ref)
            if c_assumes:
                raise AssuranceError(
                    f"governed C contract {ref} contains __CPROVER_assume "
                    "[fix: keep contract headers pure; place preconditions in the harness]"
                )
        elif ref.startswith("proof:"):
            if resolved != harness_path and ref.endswith(".h"):
                shim_headers_used.append(ref)
            assumptions_found.extend(extract_c_assumptions(resolved, ref))

    # Step 2: Symbol table, duplicate-override guard, & stub provenance audit
    source_defined: set[str] = set()
    source_missing: set[str] = set()
    har_sym_table: dict[str, dict[str, Any]] = {}

    har_st_run = runner.run(
        [
            str(cbmc_exe),
            "--arch",
            cbmc_arch,
            *define_flags,
            *include_flags,
            "--show-symbol-table",
            str(harness_path),
        ],
        cwd=home_dir,
        timeout_seconds=min(timeout_seconds, 120),
    )
    if har_st_run.status != "completed":
        raise AssuranceError(
            f"CBMC failed to parse harness {cbmc_cfg['harness']}: "
            f"{(har_st_run.stderr or har_st_run.stdout)[-1000:].strip()}"
        )
    har_sym_table = parse_cbmc_symbol_table_text(har_st_run.stdout)

    if source_paths:
        src_st_run = runner.run(
            [
                str(cbmc_exe),
                "--arch",
                cbmc_arch,
                *define_flags,
                *include_flags,
                "--show-symbol-table",
                *[str(p) for p in source_paths],
            ],
            cwd=home_dir,
            timeout_seconds=min(timeout_seconds, 120),
        )
        if src_st_run.status != "completed":
            raise AssuranceError(
                f"CBMC failed to parse implementation sources for {obligation['id']}: "
                f"{(src_st_run.stderr or src_st_run.stdout)[-1000:].strip()}"
            )
        src_sym_table = parse_cbmc_symbol_table_text(src_st_run.stdout)
        src_ext_defs = external_defs_in_files(src_sym_table, set(source_paths))

        # Check ALL external-linkage definitions in harness translation unit (including headers)
        har_all_defs = {
            sym
            for sym, info in har_sym_table.items()
            if info.get("location_file") and info.get("is_definition")
        }
        overridden = sorted(src_ext_defs & har_all_defs)
        if overridden:
            raise AssuranceError(
                f"CBMC harness/includes redefine implementation symbols {overridden} "
                "[fix: remove duplicate definitions from the harness so CBMC executes the real C source]"
            )

        src_sym_cmd = [
            str(cbmc_exe),
            "--arch",
            cbmc_arch,
            *define_flags,
            *include_flags,
            "--list-goto-functions",
            "--json-ui",
            *[str(p) for p in source_paths],
        ]
        src_sym_run = runner.run(src_sym_cmd, cwd=home_dir, timeout_seconds=min(timeout_seconds, 120))
        if src_sym_run.status != "completed":
            raise AssuranceError(
                f"CBMC failed to list functions for {obligation['id']}: "
                f"{(src_sym_run.stderr or src_sym_run.stdout)[-1000:].strip()}"
            )
        src_items = parse_cbmc_json(src_sym_run.stdout, "source symbol scan")
        src_funcs = [
            fn
            for item in src_items
            for fn in (item.get("functions", []) if isinstance(item.get("functions"), list) else [])
            if isinstance(fn, dict) and not fn.get("isInternal", False)
        ]
        source_defined = {str(fn["name"]) for fn in src_funcs if fn.get("isBodyAvailable")}
        source_missing = {str(fn["name"]) for fn in src_funcs if not fn.get("isBodyAvailable")}

    comb_sym_cmd = [
        str(cbmc_exe),
        "--arch",
        cbmc_arch,
        *define_flags,
        *include_flags,
        "--function",
        entry,
        "--drop-unused-functions",
        "--list-goto-functions",
        "--json-ui",
        *[str(p) for p in source_paths],
        str(harness_path),
    ]
    comb_sym_run = runner.run(comb_sym_cmd, cwd=home_dir, timeout_seconds=min(timeout_seconds, 120))
    if comb_sym_run.status != "completed":
        items_err = []
        try:
            items_err = parse_cbmc_json(comb_sym_run.stdout, "combined symbol scan")
        except AssuranceError:
            pass
        detail = extract_error_messages(items_err) or (comb_sym_run.stderr or comb_sym_run.stdout)[-1000:].strip()
        raise AssuranceError(f"CBMC symbol link failed for {obligation['id']}: {detail}")

    comb_items = parse_cbmc_json(comb_sym_run.stdout, "combined symbol scan")
    comb_funcs = [
        fn
        for item in comb_items
        for fn in (item.get("functions", []) if isinstance(item.get("functions"), list) else [])
        if isinstance(fn, dict) and not fn.get("isInternal", False)
    ]
    comb_defined = {str(fn["name"]) for fn in comb_funcs if fn.get("isBodyAvailable")}
    comb_missing = sorted(
        str(fn["name"])
        for fn in comb_funcs
        if not fn.get("isBodyAvailable") and not _is_allowed_bodyless(str(fn["name"]))
    )
    if entry not in comb_defined:
        raise AssuranceError(
            f"CBMC harness entry function '{entry}' has no body in {cbmc_cfg['harness']}"
        )
    if source_paths and not (comb_defined & source_defined):
        raise AssuranceError(
            f"CBMC entry '{entry}' does not exercise any function from declared implementation sources "
            f"{source_refs} [fix: call the target C functions from '{entry}', or set sources=[] for a pure spec obligation]"
        )
    if comb_missing:
        raise AssuranceError(
            f"CBMC obligation {obligation['id']} calls unstubbed external functions without bodies: "
            f"{comb_missing} [fix: include a governed *_stub.h contract or implement stub bodies in {cbmc_cfg['harness']}, and list them in 'stubs']"
        )

    actually_stubbed = sorted((source_missing & comb_defined) - {"main"}) if source_paths else []
    undeclared_stubs = sorted(set(actually_stubbed) - declared_stubs)
    if undeclared_stubs:
        raise AssuranceError(
            f"CBMC harness stubs external functions not declared in 'stubs': {undeclared_stubs} "
            f"[fix: add {undeclared_stubs} to [obligations.cbmc].stubs in obligations.toml]"
        )

    contract_stubs: list[dict[str, str]] = []
    adhoc_stubs: list[str] = []
    for sname in actually_stubbed:
        s_info = har_sym_table.get(sname)
        loc_f = s_info["location_file"] if s_info and s_info.get("is_definition") else ""
        s_ref = ref_for_resolved(Path(loc_f), repo_roots) if loc_f else None
        if s_ref and s_ref in all_contract_c_set:
            contract_stubs.append({"stub": sname, "contract": s_ref})
        else:
            adhoc_stubs.append(sname)

    # Step 3: Primary safety + postcondition check with --unwinding-assertions
    base_verify_args = [
        str(cbmc_exe),
        "--arch",
        cbmc_arch,
        *define_flags,
        *include_flags,
        "--function",
        entry,
        "--drop-unused-functions",
        "--unwind",
        str(unwind),
        "--unwinding-assertions",
        "--no-self-loops-to-assumptions",
        *check_flags,
    ]
    target_files = [*[str(p) for p in source_paths], str(harness_path)]
    verify_cmd = [*base_verify_args, "--compact-trace", "--json-ui", *target_files]
    verify_run = runner.run(
        verify_cmd,
        cwd=home_dir,
        timeout_seconds=timeout_seconds,
        memory_mb=memory_mb,
    )
    if verify_run.returncode != 0 and "[FAF output truncated" in verify_run.stdout:
        verify_run = runner.run(
            [*base_verify_args, "--stop-on-fail", "--compact-trace", "--json-ui", *target_files],
            cwd=home_dir,
            timeout_seconds=timeout_seconds,
            memory_mb=memory_mb,
        )
    artifacts = [_write_artifact(out_dir, "verify.json", verify_run.stdout)]
    if verify_run.status == "timeout":
        raise AssuranceError(
            f"CBMC verification timed out after {timeout_seconds}s for {obligation['id']}"
        )
    verify_items = parse_cbmc_json(verify_run.stdout, "verification")
    all_results = [
        res
        for item in verify_items
        for res in (item.get("result", []) if isinstance(item.get("result"), list) else [])
        if isinstance(res, dict)
    ]
    compact_failures = extract_compact_failures(verify_items)
    if not all_results and not compact_failures:
        detail = extract_error_messages(verify_items) or verify_run.stderr.strip()
        raise AssuranceError(
            f"CBMC produced no verification results for {obligation['id']}: {detail}"
        )

    harness_assertions = [
        res
        for res in all_results
        if isinstance(res.get("sourceLocation"), dict)
        and res["sourceLocation"].get("file") == str(harness_path)
        and res["sourceLocation"].get("function") not in declared_stubs
        and ".assertion." in str(res.get("property", ""))
    ]
    if all_results and not harness_assertions:
        raise AssuranceError(
            f"CBMC harness {cbmc_cfg['harness']} contains zero postcondition assertions "
            f"[fix: add assert(...) statements inside '{entry}']"
        )

    failed_results = [res for res in all_results if res.get("status") == "FAILURE"] or compact_failures

    if status_goal == "refuted":
        if not failed_results:
            raise AssuranceError(
                f"obligation {obligation['id']} is marked 'refuted' but CBMC verification succeeded without counterexample"
            )
        shutil.rmtree(home_dir, ignore_errors=True)
        return {
            "execution": {
                "outcome": "ok",
                "verify_duration_ms": verify_run.duration_ms,
                "cover_duration_ms": 0,
                "mutation_duration_ms": 0,
            },
            "sources": [
                {"ref": k, "sha256": consumed_sources[k]} for k in sorted(consumed_sources)
            ],
            "evidence": {
                "mode": "impl-c" if source_paths else "spec-invariant",
                "entry": entry,
                "unwind": unwind,
                "disabled_checks": sorted(disabled_checks),
                "unwinding_assertions": True,
                "properties_total": len(all_results),
                "properties_failed": len(failed_results),
                "entry_assertions_total": len(harness_assertions),
                "missing_body_functions": [],
                "active_stubs": actually_stubbed,
                "contract_stubs": contract_stubs,
                "adhoc_stubs": adhoc_stubs,
                "undeclared_stubs": [],
                "overridden_source_functions": [],
                "contract_headers": contract_headers_used,
                "shim_headers": sorted(set(shim_headers_used)),
                "assumptions": assumptions_found,
                "counterexamples": compact_failures,
            },
            "artifacts": artifacts,
        }

    # status_goal == "verified"
    if failed_results or verify_run.returncode != 0:
        first = compact_failures[0] if compact_failures else {}
        loc_str = f"{first.get('file')}:{first.get('line')}" if first else "unknown"
        trace_preview = ", ".join(
            f"{step['lhs']}={step['value']}" for step in first.get("trace_tail", [])
        )
        raise AssuranceError(
            f"CBMC verification failed for {obligation['id']} ({len(failed_results)}/{len(all_results)} failed); "
            f"first failure [{first.get('property')}] at {loc_str}: {first.get('description')}"
            + (f" | trace: {trace_preview}" if trace_preview else "")
        )

    # Step 4: Whole-Harness Non-Stub Assertion Reachability Gate (--cover assertion)
    cover_cmd = [
        str(cbmc_exe),
        "--arch",
        cbmc_arch,
        *define_flags,
        *include_flags,
        "--function",
        entry,
        "--drop-unused-functions",
        "--unwind",
        str(unwind),
        "--cover",
        "assertion",
        "--json-ui",
        *[str(p) for p in source_paths],
        str(harness_path),
    ]
    cover_run = runner.run(
        cover_cmd,
        cwd=home_dir,
        timeout_seconds=timeout_seconds,
        memory_mb=memory_mb,
    )
    artifacts.append(_write_artifact(out_dir, "cover.json", cover_run.stdout))
    if cover_run.status != "completed":
        raise AssuranceError(
            f"CBMC reachability check (--cover assertion) failed for {obligation['id']}"
        )
    cover_items = parse_cbmc_json(cover_run.stdout, "coverage")
    goals = [
        g
        for item in cover_items
        for g in (item.get("goals", []) if isinstance(item.get("goals"), list) else [])
        if isinstance(g, dict)
    ]
    harness_goals = [
        g
        for g in goals
        if isinstance(g.get("sourceLocation"), dict)
        and g["sourceLocation"].get("file") == str(harness_path)
        and g["sourceLocation"].get("function") not in declared_stubs
        and str(g.get("description", "")).startswith("assertion ")
    ]
    unreachable = [
        {
            "goal": g.get("goal"),
            "function": g.get("sourceLocation", {}).get("function"),
            "line": g.get("sourceLocation", {}).get("line"),
            "description": g.get("description"),
        }
        for g in harness_goals
        if g.get("status") != "satisfied"
    ]
    if not harness_goals or unreachable:
        raise AssuranceError(
            f"CBMC non-vacuity check failed for {obligation['id']}: unreachable assertions in {cbmc_cfg['harness']}: {unreachable} "
            "[fix: check over-constraining __CPROVER_assume(...) preconditions or unreachable helper branches in the harness]"
        )

    # Step 5: Optional Mutation Sensitivity Gate
    mutation_results: list[dict[str, Any]] = []
    mutation_duration_ms = 0
    mut_root = work_dir / "mutations"
    for mut in cbmc_cfg.get("mutations", []):
        mid = str(mut["id"])
        mtarget_ref = str(mut["target"])
        mreplace = str(mut["replace"])
        mwith = str(mut["with"])
        orig_target = resolve_repo_ref(mtarget_ref, repo_roots)
        orig_text = orig_target.read_text(encoding="utf-8")
        if orig_text.count(mreplace) != 1:
            raise AssuranceError(
                f"mutation '{mid}' target snippet did not match uniquely in {mtarget_ref}"
            )
        mut_dir = mut_root / mid
        mut_dir.mkdir(parents=True, exist_ok=True)
        mut_file = mut_dir / orig_target.name
        mut_file.write_text(orig_text.replace(mreplace, mwith, 1), encoding="utf-8")

        mut_sources = [str(mut_file if p == orig_target else p) for p in source_paths]
        mut_cmd = [
            str(cbmc_exe),
            "--arch",
            cbmc_arch,
            *define_flags,
            *include_flags,
            "--function",
            entry,
            "--drop-unused-functions",
            "--unwind",
            str(unwind),
            "--unwinding-assertions",
            "--no-self-loops-to-assumptions",
            *check_flags,
            "--stop-on-fail",
            "--compact-trace",
            "--json-ui",
            *mut_sources,
            str(harness_path),
        ]
        mut_run = runner.run(
            mut_cmd,
            cwd=home_dir,
            timeout_seconds=timeout_seconds,
            memory_mb=memory_mb,
        )
        mutation_duration_ms += mut_run.duration_ms
        if mut_run.status == "timeout":
            raise AssuranceError(f"CBMC mutation '{mid}' timed out for {obligation['id']}")
        mut_items = parse_cbmc_json(mut_run.stdout, f"mutation {mid}")
        mut_failures = extract_compact_failures(mut_items)
        cprover_failed = any(item.get("cProverStatus") == "failure" for item in mut_items)
        if not mut_failures or not cprover_failed or mut_run.returncode != 10:
            if mut_run.returncode not in (0, 10):
                detail = extract_error_messages(mut_items) or mut_run.stderr.strip()
                raise AssuranceError(
                    f"mutation '{mid}' failed to compile/analyze cleanly (rc={mut_run.returncode}): {detail}"
                )
            raise AssuranceError(
                f"mutation '{mid}' SURVIVED in {obligation['id']}: harness failed to detect seeded C fault "
                f"[fix: strengthen postcondition assert(...) in {cbmc_cfg['harness']} to catch '{mid}']"
            )
        mutation_results.append(
            {
                "id": mid,
                "target": mtarget_ref,
                "killed": True,
                "caught_by": mut_failures[0].get("property"),
            }
        )

    shutil.rmtree(home_dir, ignore_errors=True)
    shutil.rmtree(mut_root, ignore_errors=True)
    return {
        "execution": {
            "outcome": "ok",
            "verify_duration_ms": verify_run.duration_ms,
            "cover_duration_ms": cover_run.duration_ms,
            "mutation_duration_ms": mutation_duration_ms,
        },
        "sources": [
            {"ref": k, "sha256": consumed_sources[k]} for k in sorted(consumed_sources)
        ],
        "evidence": {
            "command_preview": shlex.join(verify_cmd),
            "mode": "impl-c" if source_paths else "spec-invariant",
            "entry": entry,
            "unwind": unwind,
            "disabled_checks": sorted(disabled_checks),
            "unwinding_assertions": True,
            "properties_total": len(all_results),
            "properties_failed": 0,
            "entry_assertions_total": len(harness_assertions),
            "unreachable_entry_assertions": [],
            "missing_body_functions": [],
            "active_stubs": actually_stubbed,
            "contract_stubs": contract_stubs,
            "adhoc_stubs": adhoc_stubs,
            "undeclared_stubs": [],
            "overridden_source_functions": [],
            "contract_headers": contract_headers_used,
            "shim_headers": sorted(set(shim_headers_used)),
            "assumptions": assumptions_found,
            "mutations": mutation_results,
        },
        "artifacts": artifacts,
    }


def run_cbmc_receipt(
    contract_sha256: str,
    obligation: dict[str, Any],
    arch: str,
    public_toolchain: dict[str, Any],
    full_trust_policy: dict[str, Any],
    repo_roots: dict[str, Path],
    work_dir: Path,
    *,
    modules_model: list[dict[str, Any]] | None = None,
    timeout_seconds: int = 300,
    memory_mb: int | None = None,
) -> dict[str, Any]:
    validation = run_cbmc_validation(
        obligation,
        arch,
        full_trust_policy,
        repo_roots,
        work_dir,
        modules_model=modules_model,
        timeout_seconds=timeout_seconds,
        memory_mb=memory_mb,
    )
    payload = {
        "obligation_id": obligation["id"],
        "contract_sha256": contract_sha256,
        "adapter": "cbmc.v1",
        "tier": obligation["tier"],
        "status": obligation["status"],
        "toolchain": public_toolchain,
        **validation,
    }
    return wrap_envelope("faf.receipt", payload)
