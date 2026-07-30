"""Thin command-line orchestration for FAF 7."""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import VERSION
from .bundle import build_bundle, load_bundle, verify_bundle, verify_change_against_parent
from .candidate import prepare_candidate
from .canonical import write_canonical_json
from .contract import verify_contract
from .development import NOTICE, validate_working_tree
from .errors import AssuranceError, Problems
from .freezer import framework_identity, freeze
from .isabelle_adapter import run_isabelle_job
from .package import verify_trusted_core
from .trust import load_trust_policy, measure_isabelle

FRAMEWORK_IDENTITY = framework_identity()


def _print_problems(problems: Problems) -> int:
    for warning in problems.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    for error in problems.errors:
        print(f"error: {error}", file=sys.stderr)
    return 0 if problems.ok else 1


def _load_policies(paths: list[Path], verify_tree: bool) -> tuple[dict[str, dict[str, Any]], Problems]:
    problems = Problems()
    policies: dict[str, dict[str, Any]] = {}
    for path in paths:
        policy = load_trust_policy(path, problems, verify_tree=verify_tree)
        adapter = policy.get("adapter")
        if isinstance(adapter, str):
            if adapter in policies:
                problems.error(f"multiple trust policies for adapter {adapter}")
            policies[adapter] = policy
    return policies, problems


def _parent(path: Path | None) -> tuple[dict[str, Any] | None, Problems]:
    if path is None:
        return None, Problems()
    value, problems = load_bundle(path)
    if problems.ok:
        problems.extend(
            verify_bundle(value, None, check_frontier=False)
        )
    return value, problems


def command_check(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory(prefix="faf7-candidate-") as temporary:
        _, problems = prepare_candidate(args.project_root, Path(temporary) / "repos")
        return _print_problems(problems)


def command_develop(args: argparse.Namespace) -> int:
    policies, problems = _load_policies(args.trust, verify_tree=False)
    logs = args.logs.resolve() if args.logs is not None else None
    if logs is not None and logs.exists():
        problems.error(f"development log directory already exists: {logs}")
        return _print_problems(problems)
    print(NOTICE, file=sys.stderr)
    if not problems.ok:
        return _print_problems(problems)
    with tempfile.TemporaryDirectory(prefix="faf7-develop-") as temporary:
        work_root = Path(temporary) / "jobs"
        summaries, validation_problems = validate_working_tree(
            args.project_root,
            policies,
            work_root,
        )
        problems.extend(validation_problems)
        if logs is not None:
            for job_work in sorted(work_root.iterdir()) if work_root.is_dir() else []:
                output = job_work / "output"
                if output.is_dir():
                    destination = logs / job_work.name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(output, destination)
        for summary in summaries:
            execution = summary.get("execution")
            if isinstance(execution, dict):
                print(
                    f"{summary['job']}: completed "
                    f"(build {execution.get('build_duration_ms')} ms, "
                    f"audit {execution.get('audit_duration_ms')} ms)"
                )
        return _print_problems(problems)


def command_freeze(args: argparse.Namespace) -> int:
    policies, policy_problems = _load_policies(args.trust, verify_tree=True)
    with tempfile.TemporaryDirectory(prefix="faf7-candidate-") as temporary:
        candidate, problems = prepare_candidate(args.project_root, Path(temporary) / "repos")
        problems.extend(policy_problems)
        if candidate is None or not problems.ok:
            return _print_problems(problems)
        contract, freeze_problems = freeze(
            candidate.project, candidate.states, policies
        )
        problems.extend(freeze_problems)
        problems.extend(verify_contract(contract))
        if not problems.ok:
            return _print_problems(problems)
        if args.output.exists():
            problems.error(f"contract output already exists: {args.output}")
            return _print_problems(problems)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write_canonical_json(args.output, contract)
        print(contract["content_sha256"])
        return _print_problems(problems)


def command_execute(args: argparse.Namespace) -> int:
    policies, policy_problems = _load_policies(args.trust, verify_tree=True)
    with tempfile.TemporaryDirectory(prefix="faf7-candidate-") as temporary:
        candidate, problems = prepare_candidate(args.project_root, Path(temporary) / "repos")
        problems.extend(policy_problems)
        if candidate is None or not problems.ok:
            return _print_problems(problems)
        contract, freeze_problems = freeze(
            candidate.project, candidate.states, policies
        )
        problems.extend(freeze_problems)
        problems.extend(verify_contract(contract))
        parent, parent_problems = _parent(args.parent)
        problems.extend(parent_problems)
        problems.extend(verify_change_against_parent(contract, parent))
        if not problems.ok:
            return _print_problems(problems)
        artifact_base = args.artifacts.resolve()
        final_artifact_root = artifact_base / contract["content_sha256"]
        if final_artifact_root.exists():
            problems.error(f"artifact directory already exists: {final_artifact_root}")
            return _print_problems(problems)
        if args.bundle.exists():
            problems.error(f"bundle output already exists: {args.bundle}")
            return _print_problems(problems)
        artifact_base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(
            prefix=f".{contract['content_sha256']}.", dir=artifact_base
        ) as staging:
            artifact_root = Path(staging)
            write_canonical_json(artifact_root / "contract.json", contract)
            receipts: list[dict[str, Any]] = []
            try:
                for job in contract.get("jobs", []):
                    job_id = str(job["id"])
                    job_work = artifact_root / "jobs" / job_id
                    job_work.mkdir(parents=True)
                    adapter = job.get("adapter")
                    if adapter == "isabelle.v1":
                        receipt = run_isabelle_job(
                            contract,
                            job,
                            policies[adapter],
                            candidate.repositories,
                            job_work,
                        )
                    else:
                        raise AssuranceError(
                            f"contract contains unsupported adapter: {adapter}"
                        )
                    receipts.append(receipt)
                    receipts_dir = artifact_root / "receipts"
                    receipts_dir.mkdir(exist_ok=True)
                    write_canonical_json(receipts_dir / f"{job_id}.json", receipt)
                bundle = build_bundle(contract, receipts)
                bundle_problems = verify_bundle(
                    bundle, FRAMEWORK_IDENTITY, parent, artifact_root
                )
                if not bundle_problems.ok:
                    return _print_problems(bundle_problems)
                artifact_root.rename(final_artifact_root)
                args.bundle.parent.mkdir(parents=True, exist_ok=True)
                write_canonical_json(args.bundle, bundle)
                print(bundle["content_sha256"])
                return 0
            except AssuranceError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1


def command_verify(args: argparse.Namespace) -> int:
    bundle, problems = load_bundle(args.bundle)
    for error in verify_trusted_core():
        problems.error(f"framework trusted-core integrity: {error}")
    parent, parent_problems = _parent(args.parent)
    problems.extend(parent_problems)
    if problems.ok:
        artifact_root = args.artifacts.resolve() / bundle.get("contract", {}).get("content_sha256", "") if args.artifacts else None
        problems.extend(
            verify_bundle(bundle, FRAMEWORK_IDENTITY, parent, artifact_root)
        )
    if problems.ok:
        print(bundle.get("content_sha256"))
    return _print_problems(problems)


def _toml_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def command_measure(args: argparse.Namespace) -> int:
    if args.output.exists():
        print(f"error: trust policy output already exists: {args.output}", file=sys.stderr)
        return 1
    try:
        policy = measure_isabelle(args.root, args.id, args.runtime_id)
    except AssuranceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    lines = [
        "schema_version = 1",
        f"id = {_toml_string(str(policy['id']))}",
        f"adapter = {_toml_string(str(policy['adapter']))}",
        f"toolchain_root = {_toml_string(str(policy['toolchain_root']))}",
        f"toolchain_version = {_toml_string(str(policy['toolchain_version']))}",
        f"toolchain_sha256 = {_toml_string(str(policy['toolchain_sha256']))}",
        f"runtime_id = {_toml_string(str(policy['runtime_id']))}",
        "",
    ]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(lines), encoding="utf-8")
    print(policy["toolchain_sha256"])
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="faf7")
    result.add_argument("--version", action="version", version=VERSION)
    sub = result.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="validate source manifests without executing tools")
    check.add_argument("--project-root", type=Path, default=Path.cwd())
    check.set_defaults(function=command_check)
    develop = sub.add_parser(
        "develop",
        help="validate the current working tree without producing release evidence",
    )
    develop.add_argument("--project-root", type=Path, default=Path.cwd())
    develop.add_argument("--trust", type=Path, action="append", default=[])
    develop.add_argument("--logs", type=Path)
    develop.set_defaults(function=command_develop)
    freeze_parser = sub.add_parser("freeze", help="create an immutable validation contract")
    freeze_parser.add_argument("--project-root", type=Path, default=Path.cwd())
    freeze_parser.add_argument("--trust", type=Path, action="append", default=[])
    freeze_parser.add_argument("--output", type=Path, required=True)
    freeze_parser.set_defaults(function=command_freeze)
    execute = sub.add_parser(
        "execute",
        help="run every active job under the accepted runtime and build a release bundle",
    )
    execute.add_argument("--project-root", type=Path, default=Path.cwd())
    execute.add_argument("--trust", type=Path, action="append", default=[])
    execute.add_argument("--parent", type=Path)
    execute.add_argument("--artifacts", type=Path, required=True)
    execute.add_argument("--bundle", type=Path, required=True)
    execute.set_defaults(function=command_execute)
    verify = sub.add_parser("verify", help="pure verification of a release bundle")
    verify.add_argument("--bundle", type=Path, required=True)
    verify.add_argument("--parent", type=Path)
    verify.add_argument("--artifacts", type=Path)
    verify.set_defaults(function=command_verify)
    measure = sub.add_parser(
        "measure-isabelle", help="measure Isabelle for an external trust policy"
    )
    measure.add_argument("--root", type=Path, required=True)
    measure.add_argument("--id", required=True)
    measure.add_argument("--runtime-id", required=True)
    measure.add_argument("--output", type=Path, required=True)
    measure.set_defaults(function=command_measure)
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return int(args.function(args))


if __name__ == "__main__":
    raise SystemExit(main())
