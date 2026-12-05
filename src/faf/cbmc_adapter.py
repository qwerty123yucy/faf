"""Qualified CBMC adapter (cbmc.v1): single-source C contract simulation, Assume-Guarantee dual caller stubs, pure-spec induction, preprocessor contract checks, and partitioned witness gate."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import shlex
import shutil
import time
from pathlib import Path
from typing import Any

from . import RESOURCES_DIR
from .bundle import wrap_envelope
from .c_syntax import (
    active_stub_guards,
    check_preprocessed_contract_slice,
    external_defs_in_files,
    extract_c_assumptions,
    extract_inline_function_names,
    extract_stub_guards,
    find_calls_in_harness_assertions,
    parse_cbmc_symbol_table_text,
)
from .errors import AssuranceError
from .runner import ProcessRunner, bounded_worker_count
from .schema_json import file_sha256
from .workspace import ref_for_resolved, resolve_repo_ref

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
    "__CPROVER_assert",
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


DEFAULT_CBMC_MEMORY_MB = 12288


def cbmc_object_bits(cbmc_arch: str) -> str:
    return "12" if cbmc_arch == "arm" else "16"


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


def _is_builtin_or_system_header(path: Path) -> bool:
    resolved = path.resolve()
    if resolved.is_relative_to(RESOURCES_DIR.resolve()):
        return True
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
) -> tuple[list[str], set[str], dict[str, str]]:
    """Verify transitive C headers respect module ownership and sealing."""
    if not modules_model:
        return [], set(), {}
    mod_by_id = {m["id"]: m for m in modules_model}
    allowed_deps = set(mod_by_id.get(obligation_module, {}).get("dependencies", []))

    owner_map: dict[str, tuple[str, str]] = {}
    contract_owner: dict[str, str] = {}
    all_contracts: set[str] = set()
    for m in modules_model:
        mid = m["id"]
        for cref in m.get("contracts", []):
            if cref.endswith(".h"):
                owner_map[cref] = (mid, "contract")
                contract_owner[cref] = mid
                all_contracts.add(cref)
        for cf in m.get("c_files", []):
            owner_map[cf["ref"]] = (mid, cf["visibility"])
            if cf["visibility"] == "contract" and cf["ref"].endswith(".h"):
                contract_owner[cf["ref"]] = mid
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
    return used_contracts, all_contracts, contract_owner


def _verify_preprocessed_contracts(
    runner: ProcessRunner,
    cc_exe: Path,
    obligation_id: str,
    obligation_module: str,
    contract_headers_used: list[str],
    contract_owner: dict[str, str],
    define_flags: list[str],
    include_flags: list[str],
    repo_roots: dict[str, Path],
    home_dir: Path,
    timeout_seconds: int,
) -> None:
    """Run `cc -E -D__CPROVER__=1` on consumed C contract headers to catch macro-hidden loops or self-stubs."""
    non_stub_defines = [
        d for d in define_flags if not d[2:].partition("=")[0].startswith("FAF_STUB_")
    ]
    for cref in contract_headers_used:
        cpath = resolve_repo_ref(cref, repo_roots)
        pure_cmd = [
            str(cc_exe),
            "-E",
            "-D__CPROVER__=1",
            *non_stub_defines,
            *include_flags,
            str(cpath),
        ]
        pure_run = runner.run(pure_cmd, cwd=home_dir, timeout_seconds=min(timeout_seconds, 60))
        if pure_run.status != "completed":
            raise AssuranceError(
                f"C contract header '{cref}' failed standalone preprocessing for {obligation_id}: "
                f"{(pure_run.stderr or pure_run.stdout).strip()}"
            )
        errs = check_preprocessed_contract_slice(
            pure_run.stdout, cpath, cref, forbid_assume=True
        )
        if errs:
            raise AssuranceError(errs[0])

        is_own_contract = contract_owner.get(cref) == obligation_module
        if is_own_contract:
            caller_base_defines = [
                d for d in non_stub_defines if not d[2:].partition("=")[0].startswith("FAF_PRIV_")
            ]
            for guard in extract_stub_guards(cpath):
                stub_defines = [*caller_base_defines, f"-D{guard}=1"]
                stub_tu = home_dir / f"_faf_stub_check_{guard}.c"
                stub_tu.write_text(f'#include "{cpath.as_posix()}"\n', encoding="utf-8")
                try:
                    stub_pre = runner.run(
                        [
                            str(cc_exe),
                            "-E",
                            "-D__CPROVER__=1",
                            *stub_defines,
                            *include_flags,
                            str(stub_tu),
                        ],
                        cwd=home_dir,
                        timeout_seconds=min(timeout_seconds, 60),
                    )
                    if stub_pre.status != "completed":
                        raise AssuranceError(
                            f"dual caller stub '#ifdef {guard}' in '{cref}' failed preprocessing for {obligation_id}: "
                            f"{(stub_pre.stderr or stub_pre.stdout).strip()}"
                        )
                    stub_errs = check_preprocessed_contract_slice(
                        stub_pre.stdout, cpath, cref, forbid_assume=False
                    )
                    if stub_errs:
                        raise AssuranceError(stub_errs[0])

                    stub_tc = runner.run(
                        [
                            str(cc_exe),
                            "-fsyntax-only",
                            "-D__CPROVER__=1",
                            "-Werror=int-conversion",
                            "-Werror=incompatible-pointer-types",
                            "-Werror=implicit-function-declaration",
                            "-Wno-unused-function",
                            "-Wno-unused-variable",
                            "-Wno-unknown-pragmas",
                            *stub_defines,
                            *include_flags,
                            str(stub_tu),
                        ],
                        cwd=home_dir,
                        timeout_seconds=min(timeout_seconds, 60),
                    )
                    if stub_tc.status != "completed":
                        detail = (stub_tc.stderr or stub_tc.stdout).strip()
                        raise AssuranceError(
                            f"dual caller stub '#ifdef {guard}' in '{cref}' failed caller-view type check for {obligation_id}:\n"
                            f"{detail}\n"
                            f"[fix: ensure '#ifdef {guard}' stubs in '{cref}' compile cleanly without FAF_PRIV_*=1 "
                            "and match the public header prototypes]"
                        )
                finally:
                    stub_tu.unlink(missing_ok=True)

        if define_flags != non_stub_defines:
            act_cmd = [
                str(cc_exe),
                "-E",
                "-D__CPROVER__=1",
                *define_flags,
                *include_flags,
                str(cpath),
            ]
            act_run = runner.run(act_cmd, cwd=home_dir, timeout_seconds=min(timeout_seconds, 60))
            if act_run.status != "completed":
                raise AssuranceError(
                    f"C contract header '{cref}' failed active preprocessing for {obligation_id}: "
                    f"{(act_run.stderr or act_run.stdout).strip()}"
                )
            act_errs = check_preprocessed_contract_slice(
                act_run.stdout, cpath, cref, forbid_assume=is_own_contract
            )
            if act_errs:
                raise AssuranceError(act_errs[0])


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
    worker_budget: int = 4,
    entry_filter: list[str] | None = None,
) -> dict[str, Any]:
    eff_memory_mb = memory_mb if memory_mb is not None else DEFAULT_CBMC_MEMORY_MB
    cbmc_cfg = obligation["cbmc"]
    status_goal = obligation["status"]
    raw_entries = cbmc_cfg.get("entries")
    full_entry_list = (
        [str(x) for x in raw_entries]
        if isinstance(raw_entries, list) and raw_entries
        else [str(cbmc_cfg["entry"])]
    )
    if entry_filter:
        unknown_eps = [ep for ep in entry_filter if ep not in full_entry_list]
        if unknown_eps:
            raise AssuranceError(
                f"unknown --entry slice {unknown_eps} for {obligation['id']} "
                f"(declared entries: {full_entry_list})"
            )
        entry_list = list(dict.fromkeys(entry_filter))
    else:
        entry_list = full_entry_list
    is_partial_slice = bool(entry_filter) and set(entry_list) != set(full_entry_list)
    entry = entry_list[0]
    multi_entry = len(entry_list) > 1 or is_partial_slice
    unwind = int(cbmc_cfg["unwind"])
    unwindset: list[str] = list(cbmc_cfg.get("unwindset", []))
    unwindset_flags = ["--unwindset", ",".join(unwindset)] if unwindset else []
    declared_stubs = set(cbmc_cfg.get("stubs", []))
    disabled_checks = set(cbmc_cfg.get("disable_checks", []))
    contract_header_ref: str | None = cbmc_cfg.get("contract_header")
    required_witnesses: list[str] = list(cbmc_cfg.get("witnesses", []))
    raw_defines: list[str] = list(cbmc_cfg.get("defines", []))
    active_guards = active_stub_guards(raw_defines)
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
    source_refs: list[str] = list(cbmc_cfg.get("sources", []))
    source_paths = [resolve_repo_ref(ref, repo_roots) for ref in source_refs]
    include_dirs = [resolve_repo_ref(ref, repo_roots) for ref in cbmc_cfg.get("includes", [])]
    if contract_header_ref is not None:
        ch_dir = resolve_repo_ref(contract_header_ref, repo_roots).parent
        if ch_dir not in include_dirs:
            include_dirs.append(ch_dir)
    define_flags = [f"-D{d}" for d in raw_defines]
    include_flags = [f"-I{inc}" for inc in include_dirs] + [f"-I{RESOURCES_DIR.resolve()}"]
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
        elif not _is_builtin_or_system_header(resolved):
            raise AssuranceError(
                f"CBMC included file outside bound repositories and system headers: {resolved}"
            )

    contract_headers_used, all_contract_c_set, contract_owner = _check_transitive_c_sealing(
        obligation["id"], obligation["module"], set(consumed_sources), modules_model
    )
    if contract_header_ref is not None and contract_header_ref not in contract_headers_used:
        raise AssuranceError(
            f"CBMC obligation {obligation['id']} declares contract_header '{contract_header_ref}' "
            f"which is not #included by {cbmc_cfg['harness']}"
        )

    _verify_preprocessed_contracts(
        runner,
        cc_exe,
        obligation["id"],
        obligation["module"],
        contract_headers_used,
        contract_owner,
        define_flags,
        include_flags,
        repo_roots,
        home_dir,
        timeout_seconds,
    )

    pure_inlines: set[str] = set()
    for cref in contract_headers_used:
        pure_inlines |= extract_inline_function_names(resolve_repo_ref(cref, repo_roots))

    call_violations = find_calls_in_harness_assertions(
        harness_path, declared_stubs, allowed_pure_callees=pure_inlines
    )
    if call_violations:
        lineno, fn_name, callee, raw_cond = call_violations[0]
        raise AssuranceError(
            f"{cbmc_cfg['harness']}:{lineno}: function '{fn_name}' calls function '{callee}(...)' directly inside "
            f"assert({raw_cond}) [fix: assign return value of '{callee}(...)' to a local variable before assert(...)]"
        )

    shim_headers_used: list[str] = []
    for ref in sorted(consumed_sources):
        resolved = resolve_repo_ref(ref, repo_roots)
        if ref in source_refs and not ref.startswith("proof:"):
            src_assumes = extract_c_assumptions(resolved, ref)
            if src_assumes:
                raise AssuranceError(
                    f"implementation source {ref} contains __CPROVER_assume / FAF_ASSUME "
                    "[fix: move assumptions to the CBMC harness]"
                )
        elif ref in all_contract_c_set:
            if active_guards and contract_owner.get(ref) != obligation["module"]:
                assumptions_found.extend(
                    extract_c_assumptions(resolved, ref, only_stub_guards=active_guards)
                )
        elif ref.startswith("proof:"):
            if resolved != harness_path and ref.endswith(".h") and ref.startswith("proof:c_shims/"):
                shim_headers_used.append(ref)
            if resolved == harness_path or ref.startswith("proof:c_shims/"):
                assumptions_found.extend(extract_c_assumptions(resolved, ref))

    # Step 1.5: Strict C type check via cc -fsyntax-only before invoking CBMC.
    # Catches shim macro/prototype mismatches (e.g. int passed as pointer) in ~30ms
    # with crisp compiler line numbers instead of obscure CBMC null-deref traces.
    for src_path in source_paths:
        tc_cmd = [
            str(cc_exe),
            "-fsyntax-only",
            "-Werror=int-conversion",
            "-Werror=incompatible-pointer-types",
            "-Werror=implicit-function-declaration",
            "-Wno-unused-function",
            "-Wno-unused-variable",
            "-Wno-unknown-pragmas",
            *define_flags,
            *include_flags,
            str(src_path),
        ]
        tc_run = runner.run(tc_cmd, cwd=home_dir, timeout_seconds=min(timeout_seconds, 60))
        if tc_run.status != "completed":
            detail = (tc_run.stderr or tc_run.stdout).strip()
            raise AssuranceError(
                f"C strict type check failed on source '{src_path.name}' for {obligation['id']}:\n"
                f"{detail}\n"
                "[fix: verify shim header prototypes/macros match the real C call sites and include real impl headers where possible]"
            )

    har_tc_cmd = [
        str(cc_exe),
        "-fsyntax-only",
        "-D__CPROVER__=1",
        "-Werror=int-conversion",
        "-Werror=incompatible-pointer-types",
        "-Wno-unused-function",
        "-Wno-unused-variable",
        "-Wno-unknown-pragmas",
        *define_flags,
        *include_flags,
        str(harness_path),
    ]
    har_tc_run = runner.run(har_tc_cmd, cwd=home_dir, timeout_seconds=min(timeout_seconds, 60))
    if har_tc_run.status != "completed":
        detail = (har_tc_run.stderr or har_tc_run.stdout).strip()
        raise AssuranceError(
            f"C strict type check failed on harness '{harness_path.name}' for {obligation['id']}:\n"
            f"{detail}\n"
            "[fix: fix pointer/integer type mismatches in the harness or shim headers before running CBMC]"
        )

    # Step 2: Symbol table, duplicate-override guard, & stub provenance audit
    source_defined: set[str] = set()
    source_missing: set[str] = set()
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

        har_all_defs = {
            sym
            for sym, info in har_sym_table.items()
            if info.get("location_file") and info.get("is_definition")
        }
        overridden = sorted(src_ext_defs & har_all_defs)
        if overridden:
            raise AssuranceError(
                f"CBMC harness/includes redefine implementation symbols {overridden} "
                "[fix: remove duplicate definitions or self-stubs from the harness so CBMC executes the real C source]"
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
        src_sym_run = runner.run(
            src_sym_cmd, cwd=home_dir, timeout_seconds=min(timeout_seconds, 120)
        )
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

    max_workers = bounded_worker_count(worker_budget, len(entry_list), per_worker_mb=6144)

    def _scan_entry_symbols(item: tuple[int, str]) -> tuple[str, set[str], set[str]]:
        idx, ep = item
        ep_home = home_dir / f"sym_{idx}" if multi_entry else home_dir
        ep_runner = (
            ProcessRunner(ep_home, extra_path_dirs=[cbmc_exe.parent, cc_exe.parent])
            if multi_entry
            else runner
        )
        cmd = [
            str(cbmc_exe),
            "--arch",
            cbmc_arch,
            *define_flags,
            *include_flags,
            "--function",
            ep,
            "--drop-unused-functions",
            "--list-goto-functions",
            "--json-ui",
            *[str(p) for p in source_paths],
            str(harness_path),
        ]
        sym_run = ep_runner.run(cmd, cwd=ep_home, timeout_seconds=min(timeout_seconds, 120))
        if sym_run.status != "completed":
            items_err = []
            try:
                items_err = parse_cbmc_json(sym_run.stdout, "combined symbol scan")
            except AssuranceError:
                pass
            detail = (
                extract_error_messages(items_err)
                or (sym_run.stderr or sym_run.stdout)[-1000:].strip()
            )
            raise AssuranceError(f"CBMC symbol link failed for {obligation['id']} ({ep}): {detail}")
        c_items = parse_cbmc_json(sym_run.stdout, "combined symbol scan")
        c_funcs = [
            fn
            for it in c_items
            for fn in (it.get("functions", []) if isinstance(it.get("functions"), list) else [])
            if isinstance(fn, dict) and not fn.get("isInternal", False)
        ]
        ep_def = {str(fn["name"]) for fn in c_funcs if fn.get("isBodyAvailable")}
        ep_miss = {
            str(fn["name"])
            for fn in c_funcs
            if not fn.get("isBodyAvailable") and not _is_allowed_bodyless(str(fn["name"]))
        }
        return ep, ep_def, ep_miss

    comb_defined: set[str] = set()
    comb_missing_set: set[str] = set()
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        sym_results = list(pool.map(_scan_entry_symbols, enumerate(entry_list)))
    for ep, ep_def, ep_miss in sym_results:
        if ep not in ep_def:
            raise AssuranceError(
                f"CBMC harness entry function '{ep}' has no body in {cbmc_cfg['harness']}"
            )
        comb_defined |= ep_def
        comb_missing_set |= ep_miss
    comb_missing = sorted(comb_missing_set)
    if source_paths and not (comb_defined & source_defined):
        raise AssuranceError(
            f"CBMC entry '{','.join(entry_list)}' does not exercise any function from declared implementation sources "
            f"{source_refs} [fix: call the target C functions from '{entry}', or set sources=[] for a pure spec obligation]"
        )
    if comb_missing:
        raise AssuranceError(
            f"CBMC obligation {obligation['id']} calls unstubbed external functions without bodies: "
            f"{comb_missing} [fix: enable a governed FAF_STUB_<DEP> contract stub or implement stub bodies in {cbmc_cfg['harness']}, and list them in 'stubs']"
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

    # Step 3: Primary bit-precise safety + postcondition check with --unwinding-assertions
    target_files = [*[str(p) for p in source_paths], str(harness_path)]

    def _build_verify_args(ep: str) -> list[str]:
        return [
            str(cbmc_exe),
            "--arch",
            cbmc_arch,
            "--object-bits",
            cbmc_object_bits(cbmc_arch),
            "--sat-solver",
            "cadical",
            "--slice-formula",
            *define_flags,
            *include_flags,
            "--function",
            ep,
            "--drop-unused-functions",
            "--unwind",
            str(unwind),
            *unwindset_flags,
            "--unwinding-assertions",
            "--no-self-loops-to-assumptions",
            *check_flags,
        ]

    verify_cmd = [*_build_verify_args(entry), "--compact-trace", "--json-ui", *target_files]

    def _run_verify_slice(
        item: tuple[int, str],
    ) -> tuple[int, str, Any, list[dict[str, Any]], list[dict[str, Any]], str]:
        idx, ep = item
        ep_home = home_dir / f"verify_{idx}" if multi_entry else home_dir
        ep_runner = (
            ProcessRunner(ep_home, extra_path_dirs=[cbmc_exe.parent, cc_exe.parent])
            if multi_entry
            else runner
        )
        b_args = _build_verify_args(ep)
        v_cmd = [*b_args, "--compact-trace", "--json-ui", *target_files]
        v_run = ep_runner.run(
            v_cmd,
            cwd=ep_home,
            timeout_seconds=timeout_seconds,
            memory_mb=eff_memory_mb,
        )
        if v_run.returncode != 0 and "[FAF output truncated" in v_run.stdout:
            v_run = ep_runner.run(
                [*b_args, "--stop-on-fail", "--compact-trace", "--json-ui", *target_files],
                cwd=ep_home,
                timeout_seconds=timeout_seconds,
                memory_mb=eff_memory_mb,
            )
        if v_run.status == "timeout":
            raise AssuranceError(
                f"CBMC verification timed out after {timeout_seconds}s for {obligation['id']} (entry '{ep}') "
                "[fix: split multi-scenario harness into entries = ['scen_a', 'scen_b', ...] in [obligations.cbmc], "
                "or set per-loop bounds via unwindset = ['fn.0:k', ...] (inspect loop IDs with cbmc --show-loops)]"
            )
        if v_run.returncode is not None and (
            v_run.returncode < 0
            or "bad_alloc" in v_run.stderr
            or "out of memory" in v_run.stderr.lower()
        ):
            reason = (
                f"signal {-v_run.returncode}"
                if v_run.returncode < 0
                else f"memory limit ({eff_memory_mb} MiB)"
            )
            raise AssuranceError(
                f"CBMC verification terminated by {reason} for {obligation['id']} (entry '{ep}') "
                "[fix: split harness scenarios via entries = [...] or tighten loop bounds via unwindset]"
            )
        v_items = parse_cbmc_json(v_run.stdout, f"verification ({ep})")
        v_res = [
            res
            for it in v_items
            for res in (it.get("result", []) if isinstance(it.get("result"), list) else [])
            if isinstance(res, dict)
        ]
        v_fail = extract_compact_failures(v_items)
        v_err_msg = extract_error_messages(v_items)
        if not v_res and not v_fail:
            detail = v_err_msg or v_run.stderr.strip()
            oom_hint = (
                " [fix: split harness scenarios via entries = [...] or tighten nested loop bounds via "
                "unwindset = ['fn.0:k', ...] (inspect loop IDs with cbmc --show-loops)]"
                if "out of memory" in detail.lower() or "bad_alloc" in detail.lower()
                else ""
            )
            raise AssuranceError(
                f"CBMC produced no verification results for {obligation['id']} (entry '{ep}'): {detail}{oom_hint}"
            )
        return idx, ep, v_run, v_res, v_fail, v_err_msg

    v_started = time.monotonic()
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        v_slices = list(pool.map(_run_verify_slice, enumerate(entry_list)))
    verify_wall_ms = int((time.monotonic() - v_started) * 1000)

    artifacts: list[dict[str, str]] = []
    all_results: list[dict[str, Any]] = []
    compact_failures: list[dict[str, Any]] = []
    any_verify_nonzero = False
    for idx, ep, v_run, v_res, v_fail, _v_err_msg in v_slices:
        art_name = f"verify_{idx:02d}_{ep}.json" if multi_entry else "verify.json"
        artifacts.append(_write_artifact(out_dir, art_name, v_run.stdout))
        all_results.extend(v_res)
        compact_failures.extend(v_fail)
        if v_run.returncode != 0:
            any_verify_nonzero = True
    verify_duration_ms = v_slices[0][2].duration_ms if not multi_entry else verify_wall_ms

    contract_resolved_set = {
        str(resolve_repo_ref(cref, repo_roots)) for cref in contract_headers_used
    }
    anchored_contract_str = (
        str(resolve_repo_ref(contract_header_ref, repo_roots))
        if contract_header_ref is not None
        else None
    )
    allowed_assert_files = {str(harness_path)} | contract_resolved_set

    postcondition_assertions = [
        res
        for res in all_results
        if isinstance(res.get("sourceLocation"), dict)
        and res["sourceLocation"].get("file") in allowed_assert_files
        and res["sourceLocation"].get("function") not in declared_stubs
        and ".assertion." in str(res.get("property", ""))
        and not str(res.get("description", "")).startswith("faf_witness:")
    ]
    contract_header_assertions = (
        [
            res
            for res in postcondition_assertions
            if res["sourceLocation"].get("file") == anchored_contract_str
        ]
        if anchored_contract_str is not None
        else []
    )

    if all_results and not postcondition_assertions:
        raise AssuranceError(
            f"CBMC obligation {obligation['id']} exercises zero postcondition assertions "
            f"[fix: add FAF_CHECK(...) / assert(...) postconditions in '{contract_header_ref or cbmc_cfg['harness']}']"
        )
    if anchored_contract_str is not None and all_results and not contract_header_assertions:
        raise AssuranceError(
            f"CBMC obligation {obligation['id']} does not execute any FAF_CHECK / assert from anchored "
            f"contract_header '{contract_header_ref}' [fix: call the contract check function from '{entry}']"
        )

    failed_results = (
        [res for res in all_results if res.get("status") == "FAILURE"] or compact_failures
    )

    if status_goal == "refuted":
        if not failed_results:
            raise AssuranceError(
                f"obligation {obligation['id']} is marked 'refuted' but CBMC verification succeeded without counterexample"
            )
        shutil.rmtree(home_dir, ignore_errors=True)
        return {
            "execution": {
                "outcome": "ok",
                "verify_duration_ms": verify_duration_ms,
                "cover_duration_ms": 0,
            },
            "sources": [
                {"ref": k, "sha256": consumed_sources[k]} for k in sorted(consumed_sources)
            ],
            "evidence": {
                "mode": "impl-c" if source_paths else "spec-invariant",
                "entry": entry,
                **({"entries": entry_list} if multi_entry else {}),
                **(
                    {
                        "partial_slice": True,
                        "entries_total": len(full_entry_list),
                        "witnesses_total": len(required_witnesses),
                    }
                    if is_partial_slice
                    else {}
                ),
                "unwind": unwind,
                **({"unwindset": unwindset} if unwindset else {}),
                "contract_header": contract_header_ref,
                "disabled_checks": sorted(disabled_checks),
                "unwinding_assertions": True,
                "properties_total": len(all_results),
                "properties_failed": len(failed_results),
                "entry_assertions_total": len(postcondition_assertions),
                "contract_header_assertions": len(contract_header_assertions),
                "witnesses_satisfied": [],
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
    if failed_results or any_verify_nonzero:
        if not failed_results:
            bad_slices = [
                f"{ep} (exit {v_run.returncode}: {(v_err_msg or v_run.stderr.strip() or 'interrupted/aborted')[:300]})"
                for _idx, ep, v_run, _v_res, _v_fail, v_err_msg in v_slices
                if v_run.returncode != 0
            ]
            raise AssuranceError(
                f"CBMC verification aborted with non-zero exit status for {obligation['id']}: "
                + "; ".join(bad_slices)
            )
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

    # Step 4: Non-Vacuity + Partitioned Contract Witness Gate (--cover assertion)
    def _run_cover_slice(item: tuple[int, str]) -> tuple[int, str, Any, list[dict[str, Any]]]:
        idx, ep = item
        ep_home = home_dir / f"cover_{idx}" if multi_entry else home_dir
        ep_runner = (
            ProcessRunner(ep_home, extra_path_dirs=[cbmc_exe.parent, cc_exe.parent])
            if multi_entry
            else runner
        )
        c_cmd = [
            str(cbmc_exe),
            "--arch",
            cbmc_arch,
            "--object-bits",
            cbmc_object_bits(cbmc_arch),
            "--sat-solver",
            "cadical",
            "--slice-formula",
            *define_flags,
            *include_flags,
            "--function",
            ep,
            "--drop-unused-functions",
            "--unwind",
            str(unwind),
            *unwindset_flags,
            "--cover",
            "assertion",
            "--json-ui",
            *target_files,
        ]
        c_run = ep_runner.run(
            c_cmd,
            cwd=ep_home,
            timeout_seconds=timeout_seconds,
            memory_mb=eff_memory_mb,
        )
        if c_run.status == "timeout":
            raise AssuranceError(
                f"CBMC reachability check (--cover assertion) timed out after {timeout_seconds}s for {obligation['id']} (entry '{ep}') "
                "[fix: pass --timeout <seconds>, split large scenarios via entries = [...], or tighten loop bounds via unwindset]"
            )
        if c_run.status != "completed":
            c_err_items: list[dict[str, Any]] = []
            try:
                c_err_items = parse_cbmc_json(c_run.stdout, "coverage error")
            except AssuranceError:
                pass
            c_detail = (
                extract_error_messages(c_err_items)
                or c_run.stderr.strip()
                or f"exit {c_run.returncode}"
            )
            raise AssuranceError(
                f"CBMC reachability check (--cover assertion) failed for {obligation['id']} (entry '{ep}'): {c_detail[:300]}"
            )
        c_items = parse_cbmc_json(c_run.stdout, f"coverage ({ep})")
        ep_goals = [
            g
            for it in c_items
            for g in (it.get("goals", []) if isinstance(it.get("goals"), list) else [])
            if isinstance(g, dict)
        ]
        return idx, ep, c_run, ep_goals

    c_started = time.monotonic()
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        c_slices = list(pool.map(_run_cover_slice, enumerate(entry_list)))
    cover_wall_ms = int((time.monotonic() - c_started) * 1000)

    goals: list[dict[str, Any]] = []
    for idx, ep, c_run, ep_goals in c_slices:
        art_name = f"cover_{idx:02d}_{ep}.json" if multi_entry else "cover.json"
        artifacts.append(_write_artifact(out_dir, art_name, c_run.stdout))
        ep_assert_sat = [
            g
            for g in ep_goals
            if isinstance(g.get("sourceLocation"), dict)
            and g["sourceLocation"].get("file") in allowed_assert_files
            and g["sourceLocation"].get("function") not in declared_stubs
            and str(g.get("description", "")).startswith(("assertion ", "faf_check:"))
            and g.get("status") == "satisfied"
        ]
        if multi_entry and not ep_assert_sat:
            raise AssuranceError(
                f"CBMC non-vacuity check failed for {obligation['id']}: entry slice '{ep}' satisfied zero postcondition assertions "
                "[fix: ensure each entry in 'entries' calls a contract check with satisfiable preconditions]"
            )
        goals.extend(ep_goals)
    cover_duration_ms = c_slices[0][2].duration_ms if not multi_entry else cover_wall_ms

    non_stub_goals = [
        g
        for g in goals
        if isinstance(g.get("sourceLocation"), dict)
        and g["sourceLocation"].get("file") in allowed_assert_files
        and g["sourceLocation"].get("function") not in declared_stubs
    ]

    assert_goals = [
        g
        for g in non_stub_goals
        if str(g.get("description", "")).startswith(("assertion ", "faf_check:"))
    ]
    witness_goals = [
        g
        for g in non_stub_goals
        if str(g.get("description", "")).startswith("faf_witness:")
    ]

    assert_site_status: dict[tuple[Any, Any, Any, Any], bool] = {}
    assert_site_meta: dict[tuple[Any, Any, Any, Any], dict[str, Any]] = {}
    for g in assert_goals:
        sl = g.get("sourceLocation", {})
        key = (sl.get("file"), sl.get("function"), sl.get("line"), g.get("description"))
        sat = g.get("status") == "satisfied"
        assert_site_status[key] = assert_site_status.get(key, False) or sat
        assert_site_meta.setdefault(
            key,
            {
                "goal": g.get("goal"),
                "function": sl.get("function"),
                "line": sl.get("line"),
                "description": g.get("description"),
            },
        )

    unreachable = [meta for key, meta in assert_site_meta.items() if not assert_site_status[key]]
    if not assert_goals or (unreachable and not is_partial_slice):
        raise AssuranceError(
            f"CBMC non-vacuity check failed for {obligation['id']}: unreachable assertions: {unreachable} "
            "[fix: check over-constraining __CPROVER_assume / FAF_ASSUME preconditions or dead branches]"
        )

    witness_status_by_id: dict[str, list[bool]] = {}
    witness_meta_by_id: dict[str, dict[str, Any]] = {}
    for wg in witness_goals:
        desc = str(wg.get("description", ""))
        wid = desc[len("faf_witness:") :]
        sat = wg.get("status") == "satisfied"
        witness_status_by_id.setdefault(wid, []).append(sat)
        witness_meta_by_id.setdefault(
            wid,
            {
                "witness": wid,
                "function": wg.get("sourceLocation", {}).get("function"),
                "line": wg.get("sourceLocation", {}).get("line"),
            },
        )

    dead_witnesses = [
        witness_meta_by_id[wid]
        for wid, statuses in witness_status_by_id.items()
        if not any(statuses)
    ]

    if dead_witnesses and not is_partial_slice:
        raise AssuranceError(
            f"CBMC contract witness gate failed for {obligation['id']}: unreachable FAF_WITNESS partitions {dead_witnesses} "
            "[fix: ensure the C implementation realizes every contract outcome partition and harness preconditions do not exclude them]"
        )

    missing_required = [
        w for w in required_witnesses if not any(witness_status_by_id.get(w, []))
    ]
    if missing_required and not is_partial_slice:
        raise AssuranceError(
            f"CBMC obligation {obligation['id']} did not satisfy declared contract witnesses {missing_required} "
            f"[fix: invoke FAF_WITNESS(\"<id>\", ...) for each declared partition in '{contract_header_ref or cbmc_cfg['harness']}']"
        )

    satisfied_witnesses = [
        w for w in required_witnesses if any(witness_status_by_id.get(w, []))
    ]
    for extra_w in sorted(witness_status_by_id):
        if extra_w not in satisfied_witnesses and any(witness_status_by_id[extra_w]):
            satisfied_witnesses.append(extra_w)

    shutil.rmtree(home_dir, ignore_errors=True)
    return {
        "execution": {
            "outcome": "ok",
            "verify_duration_ms": verify_duration_ms,
            "cover_duration_ms": cover_duration_ms,
        },
        "sources": [
            {"ref": k, "sha256": consumed_sources[k]} for k in sorted(consumed_sources)
        ],
        "evidence": {
            "command_preview": shlex.join(verify_cmd),
            "mode": "impl-c" if source_paths else "spec-invariant",
            "entry": entry,
            **({"entries": entry_list} if multi_entry else {}),
            **(
                {
                    "partial_slice": True,
                    "entries_total": len(full_entry_list),
                    "witnesses_total": len(required_witnesses),
                }
                if is_partial_slice
                else {}
            ),
            "unwind": unwind,
            **({"unwindset": unwindset} if unwindset else {}),
            "contract_header": contract_header_ref,
            "disabled_checks": sorted(disabled_checks),
            "unwinding_assertions": True,
            "properties_total": len(all_results),
            "properties_failed": 0,
            "entry_assertions_total": len(postcondition_assertions),
            "contract_header_assertions": len(contract_header_assertions),
            "unreachable_entry_assertions": [],
            "witnesses_satisfied": satisfied_witnesses,
            "missing_body_functions": [],
            "active_stubs": actually_stubbed,
            "contract_stubs": contract_stubs,
            "adhoc_stubs": adhoc_stubs,
            "undeclared_stubs": [],
            "overridden_source_functions": [],
            "contract_headers": contract_headers_used,
            "shim_headers": sorted(set(shim_headers_used)),
            "assumptions": assumptions_found,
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
    worker_budget: int = 4,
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
        worker_budget=worker_budget,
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
