"""Command-line interface for FAF."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from . import VERSION
from .audit import build_audit_report, format_audit_markdown
from .bundle import (
    build_release_bundle,
    load_envelope_file,
    verify_contract_payload,
    verify_release_bundle,
    wrap_envelope,
)
from .cbmc_adapter import run_cbmc_receipt, run_cbmc_validation
from .equiv import run_c_equivalence
from .errors import AssuranceError, Problems
from .isabelle_adapter import (
    run_isabelle_receipt_batch,
    run_isabelle_validation_batch,
)
from .model import CBMC_CHECKS, AssuranceProject, load_project_slots
from .runner import bounded_worker_count
from .schema_json import canonical_sha256, write_canonical_json
from .trust import (
    auto_dev_policies,
    format_policy_toml,
    load_trust_policy,
    measure_cbmc_policy,
    measure_isabelle_policy,
)
from .workspace import (
    inspect_repositories,
    materialize_needed_repositories,
    parse_repo_bindings,
    resolve_workspace_and_project_root,
)

DEV_NOTICE = "development run only; no release contract, receipt, or bundle emitted"


def _worker_pool_budget(threads_override: int | None = None) -> int:
    req = (
        min(4, threads_override)
        if (threads_override is not None and threads_override >= 1)
        else 4
    )
    return bounded_worker_count(req, req, per_worker_mb=6144)


def _emit_problems(problems: Problems, as_json: bool = False) -> int:
    if as_json:
        print(
            json.dumps(
                {"ok": problems.ok, "warnings": problems.warnings, "errors": problems.errors},
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if problems.ok else 1
    for w in problems.warnings:
        print(f"warning: {w}", file=sys.stderr)
    for e in problems.errors:
        print(f"error: {e}", file=sys.stderr)
    return 0 if problems.ok else 1


def _load_policies(paths: list[Path], problems: Problems) -> dict[str, dict[str, Any]]:
    policies: dict[str, dict[str, Any]] = {}
    for p in paths:
        pol = load_trust_policy(p.resolve(), problems)
        adapter = pol.get("adapter")
        if isinstance(adapter, str) and adapter:
            if adapter in policies:
                problems.error(f"duplicate trust policy supplied for adapter '{adapter}'")
            policies[adapter] = pol
    return policies


def _prepare_working_project(
    args: argparse.Namespace,
    *,
    require_clean: bool,
    target_obligation: str | None = None,
) -> tuple[AssuranceProject | None, dict[str, Any], Problems]:
    problems = Problems()
    project_root, ws_file = resolve_workspace_and_project_root(
        args.project_root, args.workspace
    )
    slots = load_project_slots(project_root, problems)
    if not problems.ok:
        return None, {}, problems
    bindings = parse_repo_bindings(project_root, args.repo, ws_file, problems)
    states = inspect_repositories(
        slots, bindings, problems, require_clean=require_clean, require_all_bound=True
    )
    if not problems.ok:
        return None, states, problems
    roots = {rid: st.root for rid, st in states.items()}
    project = AssuranceProject(
        project_root, roots, target_obligation=target_obligation
    )
    problems.extend(project.problems)
    return project, states, problems


def command_check(args: argparse.Namespace) -> int:
    project, _, problems = _prepare_working_project(args, require_clean=False)
    if args.json:
        payload: dict[str, Any] = {
            "ok": problems.ok,
            "warnings": problems.warnings,
            "errors": problems.errors,
        }
        if project is not None and problems.ok:
            gov = project.governed_projection()
            payload["project_id"] = project.project_id
            payload["governed_sha256"] = canonical_sha256(gov)
            payload["obligations_total"] = len(project.obligations)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if problems.ok else 1
    return _emit_problems(problems, as_json=False)


def command_audit(args: argparse.Namespace) -> int:
    project, _, problems = _prepare_working_project(args, require_clean=False)
    if project is None or not problems.ok:
        return _emit_problems(problems, as_json=args.json)

    prev_governed: dict[str, Any] | None = None
    if args.against is not None:
        against_env, b_probs = load_envelope_file(args.against.resolve(), "faf.release")
        problems.extend(b_probs)
        if not problems.ok or against_env is None:
            return _emit_problems(problems, as_json=args.json)
        prev_governed = against_env["payload"]["contract"]["payload"]["governed_boundary"]

    attested_bundle: dict[str, Any] | None = None
    if args.bundle is not None:
        bundle_env, v_probs = load_envelope_file(args.bundle.resolve(), "faf.release")
        problems.extend(v_probs)
        if bundle_env is not None:
            problems.extend(verify_release_bundle(bundle_env))
        if not problems.ok or bundle_env is None:
            return _emit_problems(problems, as_json=args.json)
        attested_bundle = bundle_env

    report = build_audit_report(
        project,
        previous_governed=prev_governed,
        attested_bundle=attested_bundle,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for w in problems.warnings:
            print(f"warning: {w}", file=sys.stderr)
        print(format_audit_markdown(report), end="")
    return 0


def command_run(args: argparse.Namespace) -> int:
    project, states, problems = _prepare_working_project(
        args, require_clean=False, target_obligation=args.obligation
    )
    if project is None or not problems.ok:
        return _emit_problems(problems, as_json=args.json)

    if args.logs is not None:
        logs_dir = args.logs.resolve()
        if logs_dir.exists() and (not logs_dir.is_dir() or any(logs_dir.iterdir())):
            problems.error(f"--logs directory already exists and is not empty: {args.logs}")
            return _emit_problems(problems, as_json=args.json)

    entry_filter: list[str] = [
        tok.strip()
        for raw in getattr(args, "entry", [])
        for tok in raw.split(",")
        if tok.strip()
    ]
    if entry_filter and args.obligation is None:
        problems.error("--entry slice filter requires --obligation <ID>")
        return _emit_problems(problems, as_json=args.json)

    policies = (
        _load_policies(args.trust, problems)
        if args.trust
        else auto_dev_policies(args.isabelle_root)
    )
    if not problems.ok:
        return _emit_problems(problems, as_json=args.json)

    if args.obligation is not None:
        obl_target = project.obligations.get(args.obligation)
        if obl_target is None:
            problems.error(f"unknown obligation id: {args.obligation}")
            return _emit_problems(problems, as_json=args.json)
        if not obl_target.is_runnable_spec():
            cfg_key = "cbmc" if obl_target.tier == "bounded-c" else "isabelle"
            problems.error(
                f"obligation '{obl_target.id}' (status='{obl_target.status}') lacks a complete "
                f"adapter/[obligations.{cfg_key}] configuration"
            )
            return _emit_problems(problems, as_json=args.json)
        if args.adapter is not None and obl_target.adapter != args.adapter:
            problems.error(
                f"obligation '{obl_target.id}' uses adapter '{obl_target.adapter}', not '{args.adapter}'"
            )
            return _emit_problems(problems, as_json=args.json)
        if entry_filter and obl_target.adapter != "cbmc.v1":
            problems.error("--entry slice filter is only supported for cbmc.v1 obligations")
            return _emit_problems(problems, as_json=args.json)
        candidates = [obl_target]
    else:
        candidates = [
            obl
            for obl in project.active_obligations(None)
            if args.adapter is None or obl.adapter == args.adapter
        ]
        if not candidates:
            problems.error("no active verified/refuted obligations matched selection")
            return _emit_problems(problems, as_json=args.json)

    if not args.json:
        print(DEV_NOTICE, file=sys.stderr)

    roots = {rid: st.root for rid, st in states.items()}
    assert project.profile is not None
    modules_model = project.modules_runtime_model()
    session_roots_map = {
        obl.isabelle.session: obl.isabelle.session_root
        for obl in project.obligations.values()
        if obl.isabelle is not None and obl.isabelle.session and obl.isabelle.session_root
    }

    results_summary: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="faf-run-") as tmp:
        work_base = Path(tmp)
        isa_pol = policies.get("isabelle.v1")
        if isa_pol is not None and "toolchain_root" in isa_pol:
            dev_cache_id = canonical_sha256(
                {
                    "project_root": str(project.root),
                    "toolchain_root": str(Path(isa_pol["toolchain_root"]).resolve()),
                }
            )[:16]
            shared_isa_home = (
                Path(tempfile.gettempdir()) / f"faf-isa-dev-{os.getuid()}-{dev_cache_id}"
            )
        else:
            shared_isa_home = work_base / "_isabelle_home"
        cbmc_obls = [
            obl for obl in candidates if str(obl.adapter) == "cbmc.v1" and "cbmc.v1" in policies
        ]
        isa_obls = [
            obl
            for obl in candidates
            if str(obl.adapter) == "isabelle.v1" and "isabelle.v1" in policies
        ]

        outcomes_by_id: dict[str, dict[str, Any]] = {}
        if cbmc_obls:
            total_budget = _worker_pool_budget(args.threads)
            outer_w = min(total_budget, len(cbmc_obls))
            inner_budget = max(1, total_budget // outer_w)

            def _exec_cbmc(obl_item: Any) -> tuple[str, dict[str, Any]]:
                obl_work = work_base / obl_item.id
                try:
                    res = run_cbmc_validation(
                        obl_item.as_dict(),
                        project.profile.arch,
                        policies["cbmc.v1"],
                        roots,
                        obl_work,
                        modules_model=modules_model,
                        timeout_seconds=args.timeout or 300,
                        memory_mb=args.memory_mb,
                        worker_budget=inner_budget,
                        entry_filter=entry_filter or None,
                    )
                    return obl_item.id, {"ok": True, "res": res}
                except AssuranceError as exc:
                    return obl_item.id, {"ok": False, "error": str(exc)}

            with ThreadPoolExecutor(max_workers=outer_w) as pool:
                for oid, outcome in pool.map(_exec_cbmc, cbmc_obls):
                    outcomes_by_id[oid] = outcome

        if isa_obls:
            isa_res_map = run_isabelle_validation_batch(
                [obl.as_dict() for obl in isa_obls],
                modules_model,
                policies["isabelle.v1"],
                roots,
                {obl.id: work_base / obl.id for obl in isa_obls},
                shared_home_dir=shared_isa_home,
                session_roots_map=session_roots_map,
                timeout_seconds=args.timeout or 1800,
                memory_mb=args.memory_mb,
                threads=args.threads,
                collect_errors=True,
            )
            for oid, res_or_err in isa_res_map.items():
                if "error" in res_or_err:
                    outcomes_by_id[oid] = {"ok": False, "error": res_or_err["error"]}
                else:
                    outcomes_by_id[oid] = {"ok": True, "res": res_or_err}

        for obl in candidates:
            adapter = str(obl.adapter)
            if adapter not in policies:
                problems.error(
                    f"obligation '{obl.id}' requires toolchain for '{adapter}', which is unavailable locally"
                )
                continue
            if adapter not in {"cbmc.v1", "isabelle.v1"}:
                err_msg = f"unsupported adapter: {adapter}"
                problems.error(f"{obl.id}: {err_msg}")
                results_summary.append(
                    {
                        "obligation": obl.id,
                        "adapter": adapter,
                        "tier": obl.tier,
                        "status": obl.status,
                        "outcome": "failed",
                        "error": err_msg,
                    }
                )
                continue

            outcome = outcomes_by_id[obl.id]
            if outcome["ok"]:
                res = outcome["res"]
                results_summary.append(
                    {
                        "obligation": obl.id,
                        "adapter": adapter,
                        "tier": obl.tier,
                        "status": obl.status,
                        "outcome": "passed",
                        "execution": res["execution"],
                        "evidence": res["evidence"],
                    }
                )
            else:
                problems.error(f"{obl.id}: {outcome['error']}")
                results_summary.append(
                    {
                        "obligation": obl.id,
                        "adapter": adapter,
                        "tier": obl.tier,
                        "status": obl.status,
                        "outcome": "failed",
                        "error": outcome["error"],
                    }
                )
            obl_work = work_base / obl.id
            if args.logs is not None and (obl_work / "output").is_dir():
                dest = args.logs.resolve() / obl.id
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(obl_work / "output", dest)

    if args.json:
        print(
            json.dumps(
                {
                    "notice": DEV_NOTICE,
                    "ok": problems.ok,
                    "results": results_summary,
                    "warnings": problems.warnings,
                    "errors": problems.errors,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if problems.ok else 1

    for item in results_summary:
        if item["outcome"] == "passed":
            exec_info = item["execution"]
            open_note = (
                " [candidate check passed while status='open'; promote to status='verified' in "
                "assurance/obligations.toml to include in batch faf run and faf release]"
                if item["status"] == "open"
                else ""
            )
            if item["adapter"] == "cbmc.v1":
                ev = item["evidence"]
                wit_cnt = len(ev.get("witnesses_satisfied", []))
                mode_tag = ev.get("mode", "impl-c")
                slice_note = (
                    f" [entry-slice run ({len(ev.get('entries', []))}/{ev.get('entries_total')} entries, "
                    f"{wit_cnt}/{ev.get('witnesses_total')} witnesses); run without --entry to verify full obligation]"
                    if ev.get("partial_slice")
                    else ""
                )
                prop_cnt = ev.get("properties_total", 0)
                print(
                    f"{item['obligation']} [{mode_tag}:{item['status']}]: ok "
                    f"(verify {exec_info['verify_duration_ms']} ms, cover {exec_info['cover_duration_ms']} ms, "
                    f"properties {prop_cnt}, witnesses {wit_cnt} satisfied){slice_note}{open_note}"
                )
            else:
                print(
                    f"{item['obligation']} [{item['tier']}:{item['status']}]: ok "
                    f"(build {exec_info['build_duration_ms']} ms, audit {exec_info['audit_duration_ms']} ms){open_note}"
                )
    return _emit_problems(problems, as_json=False)


def command_equiv(args: argparse.Namespace) -> int:
    project, states, problems = _prepare_working_project(args, require_clean=False)
    if project is None or not problems.ok:
        return _emit_problems(problems, as_json=args.json)

    policies = _load_policies(args.trust, problems) if args.trust else auto_dev_policies()
    if "cbmc.v1" not in policies:
        problems.error("CBMC toolchain is required for 'faf equiv'")
        return _emit_problems(problems, as_json=args.json)

    source_ref = args.source
    include_refs: list[str] = list(args.include)
    defines: list[str] = list(args.define)
    unwind = args.unwind
    unwindset: list[str] = [
        tok.strip()
        for raw in args.unwindset
        for tok in raw.split(",")
        if tok.strip()
    ]
    disable_checks: set[str] = set(args.disable_check)

    if args.from_obligation is not None:
        obl = project.obligations.get(args.from_obligation)
        if obl is None or obl.cbmc is None:
            problems.error(
                f"--from-obligation '{args.from_obligation}' is not a valid CBMC obligation"
            )
            return _emit_problems(problems, as_json=args.json)
        if source_ref is None:
            if len(obl.cbmc.sources) != 1:
                problems.error(
                    f"obligation '{obl.id}' has {len(obl.cbmc.sources)} sources; specify --source explicitly"
                )
                return _emit_problems(problems, as_json=args.json)
            source_ref = obl.cbmc.sources[0]
        if not include_refs:
            include_refs = list(obl.cbmc.includes)
        if not defines:
            defines = list(obl.cbmc.defines)
        if unwind is None:
            unwind = obl.cbmc.unwind
        if not unwindset:
            unwindset = list(obl.cbmc.unwindset)
        disable_checks |= set(obl.cbmc.disable_checks)

    if not source_ref:
        problems.error("specify --source <repo:path.c> (or --from-obligation <ID>)")
        return _emit_problems(problems, as_json=args.json)

    roots = {rid: st.root for rid, st in states.items()}
    assert project.profile is not None
    cbmc_exe = Path(policies["cbmc.v1"]["cbmc_path"]).resolve()

    with tempfile.TemporaryDirectory(prefix="faf-equiv-") as tmp:
        try:
            res = run_c_equivalence(
                repo_roots=roots,
                arch=project.profile.arch,
                cbmc_exe=cbmc_exe,
                base_rev=args.base,
                source_ref=source_ref,
                harness_path=args.harness,
                entries=args.entry,
                include_refs=include_refs,
                defines=defines,
                unwind=unwind or 4,
                unwindset=unwindset,
                disable_checks=disable_checks,
                prefix=args.prefix,
                work_dir=Path(tmp),
                pure_inlines=project._pure_contract_inlines,
                timeout_seconds=args.timeout or 300,
                memory_mb=args.memory_mb,
            )
        except AssuranceError as exc:
            problems.error(str(exc))
            return _emit_problems(problems, as_json=args.json)

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        entries_label = ",".join(res.get("entries", [res["entry"]]))
        print(
            f"equiv {res['base']} vs worktree on {res['source']} ({entries_label}): ok "
            f"(verify {res['verify_duration_ms']} ms, cover {res['cover_duration_ms']} ms, "
            f"{len(res['renamed_symbols'])} symbols prefixed with '{res['prefix']}')"
        )
    return 0


def command_release(args: argparse.Namespace) -> int:
    problems = Problems()
    policies = _load_policies(args.trust, problems)
    project_root, ws_file = resolve_workspace_and_project_root(
        args.project_root, args.workspace
    )
    slots = load_project_slots(project_root, problems)
    bindings = parse_repo_bindings(project_root, args.repo, ws_file, problems)
    states = inspect_repositories(
        slots, bindings, problems, require_clean=True, require_all_bound=True
    )
    if not problems.ok:
        return _emit_problems(problems)

    parent_env: dict[str, Any] | None = None
    parent_sha: str | None = None
    if args.parent is not None:
        parent_env, p_probs = load_envelope_file(args.parent.resolve(), "faf.release")
        problems.extend(p_probs)
        if parent_env is not None:
            problems.extend(verify_release_bundle(parent_env))
            parent_sha = str(parent_env["sha256"])
    if not problems.ok:
        return _emit_problems(problems)

    if args.bundle.resolve().exists():
        problems.error(f"bundle output already exists: {args.bundle}")
        return _emit_problems(problems)

    with tempfile.TemporaryDirectory(prefix="faf-candidate-") as tmp_dir:
        snap_base = Path(tmp_dir) / "repos"
        try:
            snap_roots = materialize_needed_repositories(states, set(states), snap_base)
        except (AssuranceError, OSError) as exc:
            problems.error(f"cannot materialize clean Git trees: {exc}")
            return _emit_problems(problems)

        candidate_project = AssuranceProject(snap_roots["proof"], snap_roots)
        contract_payload, c_probs = candidate_project.build_contract_payload(states, policies)
        problems.extend(c_probs)
        problems.extend(verify_contract_payload(contract_payload))
        if not problems.ok:
            return _emit_problems(problems)

        modules_model = candidate_project.modules_runtime_model()
        rel_session_roots_map = {
            obl.isabelle.session: obl.isabelle.session_root
            for obl in candidate_project.obligations.values()
            if obl.isabelle is not None and obl.isabelle.session and obl.isabelle.session_root
        }
        contract_env = wrap_envelope("faf.contract", contract_payload)
        contract_sha = contract_env["sha256"]

        artifacts_base = args.artifacts.resolve()
        final_artifacts = artifacts_base / contract_sha
        if final_artifacts.exists():
            problems.error(f"artifact directory already exists: {final_artifacts}")
            return _emit_problems(problems)
        artifacts_base.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(
            prefix=f".{contract_sha}.", dir=artifacts_base
        ) as staging_str:
            staging = Path(staging_str)
            write_canonical_json(staging / "contract.json", contract_env)
            receipt_envs: list[dict[str, Any]] = []
            try:
                active_dicts = [
                    d
                    for d in contract_payload["obligations"]
                    if d["status"] in {"verified", "refuted"}
                ]
                for d in active_dicts:
                    if d["adapter"] not in {"cbmc.v1", "isabelle.v1"}:
                        raise AssuranceError(f"unsupported adapter: {d['adapter']}")

                cbmc_dicts = [d for d in active_dicts if d["adapter"] == "cbmc.v1"]
                isa_dicts = [d for d in active_dicts if d["adapter"] == "isabelle.v1"]
                receipts_by_id: dict[str, dict[str, Any]] = {}

                if cbmc_dicts:
                    total_budget = _worker_pool_budget(args.threads)
                    outer_w = min(total_budget, len(cbmc_dicts))
                    inner_budget = max(1, total_budget // outer_w)

                    def _exec_cbmc_receipt(obl_d: dict[str, Any]) -> tuple[str, dict[str, Any]]:
                        oid_local = obl_d["id"]
                        r_local = run_cbmc_receipt(
                            contract_sha,
                            obl_d,
                            contract_payload["profile"]["arch"],
                            contract_payload["trust_policies"]["cbmc.v1"],
                            policies["cbmc.v1"],
                            snap_roots,
                            staging / "work" / oid_local,
                            modules_model=modules_model,
                            timeout_seconds=args.timeout or 300,
                            memory_mb=args.memory_mb,
                            worker_budget=inner_budget,
                        )
                        return oid_local, r_local

                    with ThreadPoolExecutor(max_workers=outer_w) as pool:
                        for oid_done, r_env_done in pool.map(_exec_cbmc_receipt, cbmc_dicts):
                            receipts_by_id[oid_done] = r_env_done

                if isa_dicts:
                    isa_receipts = run_isabelle_receipt_batch(
                        contract_sha,
                        isa_dicts,
                        modules_model,
                        contract_payload["trust_policies"]["isabelle.v1"],
                        policies["isabelle.v1"],
                        snap_roots,
                        {d["id"]: staging / "work" / d["id"] for d in isa_dicts},
                        shared_home_dir=staging / "work" / "_isabelle_home",
                        session_roots_map=rel_session_roots_map,
                        timeout_seconds=args.timeout or 1800,
                        memory_mb=args.memory_mb,
                        threads=args.threads,
                    )
                    receipts_by_id.update(isa_receipts)

                for obl_dict in active_dicts:
                    oid = obl_dict["id"]
                    obl_stage = staging / "work" / oid
                    r_env = receipts_by_id[oid]
                    out_src = obl_stage / "output"
                    out_dst = staging / "obligations" / oid
                    out_dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(out_src), str(out_dst))
                    write_canonical_json(staging / "receipts" / f"{oid}.json", r_env)
                    receipt_envs.append(r_env)
                shutil.rmtree(staging / "work", ignore_errors=True)

                bundle_env = build_release_bundle(
                    contract_env,
                    receipt_envs,
                    parent_sha256=parent_sha,
                    governance_note=args.governance_note,
                )
                v_probs = verify_release_bundle(
                    bundle_env, parent_env=parent_env, artifacts_root=staging
                )
                if not v_probs.ok:
                    return _emit_problems(v_probs)

                staging.rename(final_artifacts)
                write_canonical_json(args.bundle.resolve(), bundle_env)
                print(bundle_env["sha256"])
                return 0
            except AssuranceError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1


def command_verify(args: argparse.Namespace) -> int:
    bundle_env, problems = load_envelope_file(args.bundle.resolve(), "faf.release")
    parent_env: dict[str, Any] | None = None
    if args.parent is not None:
        parent_env, p_probs = load_envelope_file(args.parent.resolve(), "faf.release")
        problems.extend(p_probs)
    if problems.ok and bundle_env is not None:
        contract_sha = bundle_env["payload"]["contract"]["sha256"]
        art_root = args.artifacts.resolve() / contract_sha if args.artifacts else None
        problems.extend(
            verify_release_bundle(bundle_env, parent_env=parent_env, artifacts_root=art_root)
        )
    if args.json:
        print(
            json.dumps(
                {
                    "ok": problems.ok,
                    "bundle_sha256": bundle_env["sha256"] if bundle_env and problems.ok else None,
                    "errors": problems.errors,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if problems.ok else 1
    if problems.ok and bundle_env is not None:
        print(bundle_env["sha256"])
    return _emit_problems(problems)


def command_measure_cbmc(args: argparse.Namespace) -> int:
    out = args.output.resolve()
    if out.exists():
        print(f"error: output file already exists: {out}", file=sys.stderr)
        return 1
    try:
        pol = measure_cbmc_policy(
            policy_id=args.id,
            runtime_id=args.runtime_id,
            cbmc_bin=args.cbmc,
            cc_bin=args.cc,
        )
    except AssuranceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(format_policy_toml(pol), encoding="utf-8")
    print(pol["cbmc_sha256"])
    return 0


def command_measure_isabelle(args: argparse.Namespace) -> int:
    out = args.output.resolve()
    if out.exists():
        print(f"error: output file already exists: {out}", file=sys.stderr)
        return 1
    try:
        pol = measure_isabelle_policy(
            isabelle_root=args.root,
            policy_id=args.id,
            runtime_id=args.runtime_id,
        )
    except AssuranceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(format_policy_toml(pol), encoding="utf-8")
    print(pol["toolchain_sha256"])
    return 0


def _add_workspace_args(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--project-root", type=Path, default=None)
    sub.add_argument(
        "--repo",
        action="append",
        default=[],
        metavar="ID=PATH",
        help="bind logical repository slot ID to local path",
    )
    sub.add_argument(
        "--workspace",
        type=Path,
        help="external workspace TOML mapping repository IDs to paths",
    )


def build_parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="faf")
    root.add_argument("--version", action="version", version=VERSION)
    subs = root.add_subparsers(dest="command", required=True)

    p_check = subs.add_parser(
        "check", help="validate manifests, module sealing, and governed boundary"
    )
    _add_workspace_args(p_check)
    p_check.add_argument("--json", action="store_true")
    p_check.set_defaults(func=command_check)

    p_audit = subs.add_parser(
        "audit", help="emit single-page transparency audit and attestation status"
    )
    _add_workspace_args(p_audit)
    p_audit.add_argument(
        "--bundle",
        type=Path,
        help="verify release bundle receipts to mark obligations ATTESTED",
    )
    p_audit.add_argument(
        "--against",
        type=Path,
        help="compare governed boundary against a previous release bundle",
    )
    p_audit.add_argument("--json", action="store_true")
    p_audit.set_defaults(func=command_audit)

    p_run = subs.add_parser(
        "run", help="run working-tree verification (non-evidence development loop)"
    )
    _add_workspace_args(p_run)
    p_run.add_argument("--obligation", help="run a single obligation ID")
    p_run.add_argument(
        "--entry",
        action="append",
        default=[],
        help="run only specific CBMC entry slice(s) when --obligation is set",
    )
    p_run.add_argument(
        "--adapter", choices=["cbmc.v1", "isabelle.v1"], help="filter by adapter"
    )
    p_run.add_argument("--trust", type=Path, action="append", default=[])
    p_run.add_argument("--isabelle-root", type=Path)
    p_run.add_argument("--timeout", type=int)
    p_run.add_argument("--memory-mb", type=int)
    p_run.add_argument("--threads", type=int)
    p_run.add_argument("--logs", type=Path)
    p_run.add_argument("--json", action="store_true")
    p_run.set_defaults(func=command_run)

    p_eq = subs.add_parser(
        "equiv",
        help="stateless differential C equivalence check (base rev vs worktree) for refactoring",
    )
    _add_workspace_args(p_eq)
    p_eq.add_argument(
        "--base", default="HEAD", help="Git revision for baseline C unit (default: HEAD)"
    )
    p_eq.add_argument(
        "--from-obligation",
        help="inherit source/includes/defines/unwind from an obligation ID",
    )
    p_eq.add_argument("--source", help="target implementation file 'repo:path.c'")
    p_eq.add_argument("--harness", type=Path, required=True, help="equivalence C harness path")
    p_eq.add_argument(
        "--entry",
        action="append",
        required=True,
        help="harness entry function name (repeatable to slice per function group)",
    )
    p_eq.add_argument("--include", action="append", default=[], help="include dir 'repo:dir'")
    p_eq.add_argument(
        "--define", action="append", default=[], help="preprocessor macro KEY or KEY=VAL"
    )
    p_eq.add_argument("--unwind", type=int, help="loop unwind bound (default: 4 or inherited)")
    p_eq.add_argument(
        "--unwindset",
        action="append",
        default=[],
        metavar="LOOP:BOUND",
        help="per-loop unwind bound (repeatable or comma-separated, e.g. fn.0:3)",
    )
    p_eq.add_argument(
        "--disable-check",
        action="append",
        choices=list(CBMC_CHECKS),
        default=[],
        help="disable specific CBMC check",
    )
    p_eq.add_argument(
        "--prefix", default="faf_old_", help="prefix added to baseline global symbols"
    )
    p_eq.add_argument("--trust", type=Path, action="append", default=[])
    p_eq.add_argument("--timeout", type=int)
    p_eq.add_argument("--memory-mb", type=int)
    p_eq.add_argument("--json", action="store_true")
    p_eq.set_defaults(func=command_equiv)

    p_rel = subs.add_parser(
        "release", help="verify clean Git commits and emit immutable release bundle"
    )
    _add_workspace_args(p_rel)
    p_rel.add_argument("--trust", type=Path, action="append", required=True)
    p_rel.add_argument("--artifacts", type=Path, required=True)
    p_rel.add_argument("--bundle", type=Path, required=True)
    p_rel.add_argument("--parent", type=Path)
    p_rel.add_argument("--governance-note")
    p_rel.add_argument("--timeout", type=int)
    p_rel.add_argument("--memory-mb", type=int)
    p_rel.add_argument("--threads", type=int)
    p_rel.set_defaults(func=command_release)

    p_ver = subs.add_parser("verify", help="offline verification of a release bundle")
    p_ver.add_argument("--bundle", type=Path, required=True)
    p_ver.add_argument("--artifacts", type=Path)
    p_ver.add_argument("--parent", type=Path)
    p_ver.add_argument("--json", action="store_true")
    p_ver.set_defaults(func=command_verify)

    p_mc = subs.add_parser(
        "measure-cbmc", help="measure CBMC + C compiler for external trust policy"
    )
    p_mc.add_argument("--id", required=True)
    p_mc.add_argument("--runtime-id", required=True)
    p_mc.add_argument("--cbmc", type=Path)
    p_mc.add_argument("--cc", type=Path)
    p_mc.add_argument("--output", type=Path, required=True)
    p_mc.set_defaults(func=command_measure_cbmc)

    p_mi = subs.add_parser(
        "measure-isabelle",
        help="measure Isabelle2025-2 distribution for external trust policy",
    )
    p_mi.add_argument("--root", type=Path, required=True)
    p_mi.add_argument("--id", required=True)
    p_mi.add_argument("--runtime-id", required=True)
    p_mi.add_argument("--output", type=Path, required=True)
    p_mi.set_defaults(func=command_measure_isabelle)

    return root


def main(argv: list[str] | None = None) -> int:
    prev_term = None
    if threading.current_thread() is threading.main_thread() and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL:
        def _handle_term(signum: int, _frame: Any) -> None:
            raise SystemExit(128 + signum)

        prev_term = signal.signal(signal.SIGTERM, _handle_term)
    try:
        args = build_parser().parse_args(argv)
        return int(args.func(args))
    finally:
        if prev_term is not None:
            signal.signal(signal.SIGTERM, prev_term)


if __name__ == "__main__":
    raise SystemExit(main())
