"""Stateless C differential equivalence checker ('faf equiv') for safe dirty-code refactoring."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from . import RESOURCES_DIR
from .c_syntax import (
    external_defs_in_files,
    extract_c_assumptions,
    extract_priv_ownership_macros,
    find_calls_in_harness_assertions,
    parse_cbmc_symbol_table_text,
    rename_c_external_identifiers,
)
from .cbmc_adapter import (
    _is_allowed_bodyless,
    build_cbmc_check_flags,
    cbmc_arch_name,
    extract_compact_failures,
    extract_error_messages,
    parse_cbmc_json,
)
from .errors import AssuranceError
from .runner import ProcessRunner
from .schema import C_IDENTIFIER
from .workspace import resolve_repo_ref


def _extract_git_blob(repo_root: Path, rev: str, rel_posix: str) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "show", f"{rev}:{rel_posix}"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise AssuranceError(f"git failed reading {rev}:{rel_posix}: {exc}") from exc
    if proc.returncode != 0:
        raise AssuranceError(
            f"cannot extract baseline '{rev}:{rel_posix}' from {repo_root}: {proc.stderr.strip()}"
        )
    return proc.stdout


def _discover_external_symbols(
    runner: ProcessRunner,
    cbmc_exe: Path,
    cbmc_arch: str,
    define_flags: list[str],
    include_flags: list[str],
    c_file: Path,
    home_dir: Path,
    timeout_seconds: int,
) -> list[str]:
    cmd = [
        str(cbmc_exe),
        "--arch",
        cbmc_arch,
        *define_flags,
        *include_flags,
        "--show-symbol-table",
        str(c_file),
    ]
    run_res = runner.run(cmd, cwd=home_dir, timeout_seconds=min(timeout_seconds, 120))
    if run_res.status != "completed":
        raise AssuranceError(
            f"CBMC failed to parse baseline C unit ({c_file.name}): "
            f"{(run_res.stderr or run_res.stdout)[-1000:].strip()}"
        )
    sym_table = parse_cbmc_symbol_table_text(run_res.stdout)
    defs = external_defs_in_files(sym_table, {c_file})
    return sorted(s for s in defs if C_IDENTIFIER.fullmatch(s))


def run_c_equivalence(
    *,
    repo_roots: dict[str, Path],
    arch: str,
    cbmc_exe: Path,
    base_rev: str,
    source_ref: str,
    harness_path: Path,
    entry: str,
    include_refs: list[str],
    defines: list[str],
    unwind: int,
    disable_checks: set[str],
    prefix: str,
    work_dir: Path,
    pure_inlines: set[str] | None = None,
    timeout_seconds: int = 300,
    memory_mb: int | None = None,
) -> dict[str, Any]:
    if not C_IDENTIFIER.fullmatch(prefix):
        raise AssuranceError(f"invalid symbol prefix '{prefix}'")
    if not C_IDENTIFIER.fullmatch(entry):
        raise AssuranceError(f"invalid entry identifier '{entry}'")
    if ":" not in source_ref:
        raise AssuranceError(f"--source must use 'repo:relative/path.c' syntax: {source_ref}")
    resolved_harness = harness_path.resolve()
    if not resolved_harness.is_file():
        raise AssuranceError(f"equivalence harness not found: {resolved_harness}")

    src_repo, src_rel = source_ref.split(":", 1)
    new_c_path = resolve_repo_ref(source_ref, repo_roots)
    if not new_c_path.is_file():
        raise AssuranceError(f"working-tree source does not exist: {source_ref}")

    old_source_text = _extract_git_blob(repo_roots[src_repo].resolve(), base_rev, src_rel)
    priv_macros = extract_priv_ownership_macros(new_c_path)
    priv_prologue = "".join(f"#ifndef {m}\n#define {m} 1\n#endif\n" for m in priv_macros)

    work_dir.mkdir(parents=True, exist_ok=True)
    home_dir = work_dir / "home"
    home_dir.mkdir(parents=True, exist_ok=True)
    runner = ProcessRunner(home_dir, extra_path_dirs=[cbmc_exe.parent])

    raw_old_c = work_dir / f"raw_old_{new_c_path.name}"
    raw_old_c.write_text(priv_prologue + old_source_text, encoding="utf-8")

    include_dirs = [resolve_repo_ref(ref, repo_roots) for ref in include_refs]
    if new_c_path.parent not in include_dirs:
        include_dirs.append(new_c_path.parent)
    define_flags = [f"-D{d}" for d in defines]
    include_flags = [f"-I{inc}" for inc in include_dirs] + [f"-I{RESOURCES_DIR.resolve()}"]
    cbmc_arch = cbmc_arch_name(arch)
    check_flags = build_cbmc_check_flags(disable_checks)

    exported_syms = _discover_external_symbols(
        runner,
        cbmc_exe,
        cbmc_arch,
        define_flags,
        include_flags,
        raw_old_c,
        home_dir,
        timeout_seconds,
    )
    if not exported_syms:
        raise AssuranceError(
            f"baseline '{base_rev}:{src_rel}' defines zero external symbols to compare"
        )

    har_sym_run = runner.run(
        [
            str(cbmc_exe),
            "--arch",
            cbmc_arch,
            *define_flags,
            *include_flags,
            "--show-symbol-table",
            str(resolved_harness),
        ],
        cwd=home_dir,
        timeout_seconds=min(timeout_seconds, 120),
    )
    harness_stubs: set[str] = set()
    if har_sym_run.status == "completed":
        har_ext = external_defs_in_files(
            parse_cbmc_symbol_table_text(har_sym_run.stdout), {resolved_harness}
        )
        harness_stubs = har_ext - {entry}

    call_violations = find_calls_in_harness_assertions(
        resolved_harness, harness_stubs, allowed_pure_callees=pure_inlines
    )
    if call_violations:
        lineno, fn_name, callee, raw_cond = call_violations[0]
        raise AssuranceError(
            f"{resolved_harness}:{lineno}: function '{fn_name}' calls function '{callee}(...)' directly inside "
            f"assert({raw_cond}) [fix: assign return value of '{callee}(...)' to a local variable before assert(...)]"
        )

    renamed_old_text = rename_c_external_identifiers(old_source_text, set(exported_syms), prefix)
    prefixed_old_c = work_dir / f"old_{new_c_path.name}"
    prefixed_old_c.write_text(priv_prologue + renamed_old_text, encoding="utf-8")
    prefixed_list = [f"{prefix}{s}" for s in exported_syms]

    sym_cmd = [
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
        str(prefixed_old_c),
        str(new_c_path),
        str(resolved_harness),
    ]
    sym_run = runner.run(sym_cmd, cwd=home_dir, timeout_seconds=min(timeout_seconds, 120))
    if sym_run.status != "completed":
        items_err = []
        try:
            items_err = parse_cbmc_json(sym_run.stdout, "equivalence link check")
        except AssuranceError:
            pass
        detail = (
            extract_error_messages(items_err)
            or (sym_run.stderr or sym_run.stdout)[-1000:].strip()
        )
        raise AssuranceError(f"CBMC equivalence link failed: {detail}")
    sym_items = parse_cbmc_json(sym_run.stdout, "equivalence link check")
    sym_funcs = [
        fn
        for item in sym_items
        for fn in (item.get("functions", []) if isinstance(item.get("functions"), list) else [])
        if isinstance(fn, dict) and not fn.get("isInternal", False)
    ]
    missing_bodies = sorted(
        str(fn["name"])
        for fn in sym_funcs
        if not fn.get("isBodyAvailable") and not _is_allowed_bodyless(str(fn["name"]))
    )
    if missing_bodies:
        raise AssuranceError(
            f"equivalence harness calls undefined functions without bodies: {missing_bodies} "
            f"[fix: add stubs or check baseline symbol names; available prefixed baseline symbols: {prefixed_list}]"
        )

    reachable_bodies = {str(fn["name"]) for fn in sym_funcs if fn.get("isBodyAvailable")}
    called_old_funcs = sorted(name for name in reachable_bodies if name in set(prefixed_list))
    called_new_funcs = sorted(name for name in reachable_bodies if name in set(exported_syms))
    if not called_old_funcs:
        raise AssuranceError(
            f"equivalence harness '{resolved_harness.name}' (entry '{entry}') does not call any baseline "
            f"'{prefix}*' function from {base_rev}:{src_rel} (available: {prefixed_list}) "
            f"[fix: pass a differential equivalence harness that calls both '{prefix}<fn>(...)' and '<fn>(...)' "
            "on identical symbolic inputs, not a single-version contract harness]"
        )
    if not called_new_funcs:
        raise AssuranceError(
            f"equivalence harness '{resolved_harness.name}' (entry '{entry}') does not call any working-tree "
            f"function from {source_ref} (available: {exported_syms}) "
            f"[fix: invoke both baseline '{prefix}<fn>(...)' and working-tree '<fn>(...)' inside '{entry}']"
        )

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
    target_files = [str(prefixed_old_c), str(new_c_path), str(resolved_harness)]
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
    if verify_run.status == "timeout":
        raise AssuranceError(f"CBMC equivalence check timed out after {timeout_seconds}s")
    verify_items = parse_cbmc_json(verify_run.stdout, "equivalence verification")
    all_results = [
        res
        for item in verify_items
        for res in (item.get("result", []) if isinstance(item.get("result"), list) else [])
        if isinstance(res, dict)
    ]
    compact_failures = extract_compact_failures(verify_items)
    if not all_results and not compact_failures:
        detail = extract_error_messages(verify_items) or verify_run.stderr.strip()
        raise AssuranceError(f"CBMC equivalence produced no results: {detail}")

    harness_assertions = [
        res
        for res in all_results
        if isinstance(res.get("sourceLocation"), dict)
        and res["sourceLocation"].get("file") == str(resolved_harness)
        and res["sourceLocation"].get("function") not in harness_stubs
        and ".assertion." in str(res.get("property", ""))
        and not str(res.get("description", "")).startswith("faf_witness:")
    ]
    if all_results and not harness_assertions:
        raise AssuranceError(
            f"equivalence harness '{resolved_harness.name}' contains zero postcondition assertions "
            "[fix: assert(rc_old == rc_new && ...) inside the entry function]"
        )

    failed_results = (
        [res for res in all_results if res.get("status") == "FAILURE"] or compact_failures
    )
    if failed_results or verify_run.returncode != 0:
        first = compact_failures[0] if compact_failures else {}
        loc_str = f"{first.get('file')}:{first.get('line')}" if first else "unknown"
        trace_preview = ", ".join(
            f"{step['lhs']}={step['value']}" for step in first.get("trace_tail", [])
        )
        raise AssuranceError(
            f"behavioral divergence detected between {base_rev}:{src_rel} and working tree "
            f"({len(failed_results)}/{len(all_results)} failed); "
            f"first failure [{first.get('property')}] at {loc_str}: {first.get('description')}"
            + (f" | counterexample: {trace_preview}" if trace_preview else "")
            + " [fix: preserve the legacy special case in refactored C, or guard an intentional bugfix behind an explicit intended_diff(...) predicate for human review]"
        )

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
        str(prefixed_old_c),
        str(new_c_path),
        str(resolved_harness),
    ]
    cover_run = runner.run(
        cover_cmd,
        cwd=home_dir,
        timeout_seconds=timeout_seconds,
        memory_mb=memory_mb,
    )
    if cover_run.status != "completed":
        raise AssuranceError("CBMC equivalence reachability check (--cover assertion) failed")
    cover_items = parse_cbmc_json(cover_run.stdout, "equivalence coverage")
    harness_goals = [
        g
        for item in cover_items
        for g in (item.get("goals", []) if isinstance(item.get("goals"), list) else [])
        if isinstance(g, dict)
        and isinstance(g.get("sourceLocation"), dict)
        and g["sourceLocation"].get("file") == str(resolved_harness)
        and g["sourceLocation"].get("function") not in harness_stubs
        and str(g.get("description", "")).startswith(("assertion ", "faf_check:", "faf_witness:"))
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
            f"vacuous equivalence harness: unreachable assertions/witnesses {unreachable} "
            "[fix: ensure both normal equivalence assertions and any intended_diff/helper branches are satisfiable]"
        )

    assumptions = extract_c_assumptions(resolved_harness, str(resolved_harness))
    shutil.rmtree(home_dir, ignore_errors=True)
    return {
        "ok": True,
        "base": base_rev,
        "source": source_ref,
        "entry": entry,
        "prefix": prefix,
        "renamed_symbols": [f"{s} -> {prefix}{s}" for s in exported_syms],
        "compared_old_functions": called_old_funcs,
        "compared_new_functions": called_new_funcs,
        "unwind": unwind,
        "disabled_checks": sorted(disable_checks),
        "properties_total": len(all_results),
        "entry_assertions_total": len(harness_assertions),
        "verify_duration_ms": verify_run.duration_ms,
        "cover_duration_ms": cover_run.duration_ms,
        "assumptions": assumptions,
    }
