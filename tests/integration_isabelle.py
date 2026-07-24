from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

from faf7.development import validate_working_tree
from faf7.errors import AssuranceError
from faf7.isabelle_adapter import run_isabelle_job
from faf7.receipt import verify_receipt

from support import GoldenRepository, configure_c_claim, dummy_trust


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--isabelle-root", type=Path, required=True)
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--c-claim", action="store_true")
    parser.add_argument("--oracle", action="store_true")
    args = parser.parse_args()
    fixture = GoldenRepository()
    try:
        if args.c_claim:
            configure_c_claim(fixture)
        if args.oracle:
            model = fixture.root / "formal/Sync_Model.thy"
            source = model.read_text(encoding="utf-8")
            source = source.replace(
                "begin\n",
                r'''begin

oracle faf7_test_oracle = \<open>fn ct => ct\<close>
method_setup faf7_test_oracle = \<open>
  Scan.succeed (fn ctxt =>
    SIMPLE_METHOD (HEADGOAL (SUBGOAL (fn (goal, _) =>
      resolve_tac ctxt [faf7_test_oracle (Thm.cterm_of ctxt goal)] 1))))
\<close>
''',
                1,
            ).replace(
                """theorem strict_sync_return:
  assumes "valid_return state" and "returned state"
  shows "strictly_synchronized (targets state) (acknowledged state)"
  using assms by (auto simp: valid_return_def strictly_synchronized_def)""",
                r'''lemma oracle_backed_sync:
  assumes "valid_return state" and "returned state"
  shows "strictly_synchronized (targets state) (acknowledged state)"
  by faf7_test_oracle

theorem strict_sync_return:
  assumes "valid_return state" and "returned state"
  shows "strictly_synchronized (targets state) (acknowledged state)"
  using assms by (rule oracle_backed_sync)''',
            )
            model.write_text(source, encoding="utf-8")
            fixture.commit("inject oracle for negative integration test")
        trust = dummy_trust(args.isabelle_root.resolve())
        if args.development:
            project_requirement = fixture.root / "requirements/PROJECT.md"
            project_requirement.write_text(
                project_requirement.read_text(encoding="utf-8")
                + "\nUncommitted development clarification.\n",
                encoding="utf-8",
            )
            with tempfile.TemporaryDirectory(prefix="faf7-development-integration-") as directory:
                work_root = Path(directory)
                summaries, problems = validate_working_tree(
                    fixture.root,
                    {"isabelle.v1": trust},
                    work_root,
                )
                if not problems.ok:
                    raise AssertionError(problems.errors)
                if len(summaries) != 1 or set(summaries[0]) != {
                    "job",
                    "adapter",
                    "execution",
                }:
                    raise AssertionError(f"unexpected development summary: {summaries}")
                if list(work_root.rglob("*.json")):
                    raise AssertionError("development validation emitted JSON evidence")
                print("development validation passed")
            return 0
        contract, candidate, problems = fixture.frozen({"isabelle.v1": trust})
        if not problems.ok and not (
            args.oracle
            and problems.errors
            and all("embedded Isabelle/ML commands" in error for error in problems.errors)
        ):
            raise AssertionError(problems.errors)
        if candidate is None:
            raise AssertionError("candidate preparation failed")
        with tempfile.TemporaryDirectory(prefix="faf7-integration-") as directory:
            root = Path(directory)
            job = contract["jobs"][0]
            try:
                receipt = run_isabelle_job(
                    contract,
                    job,
                    trust,
                    candidate.repositories,
                    root / "job",
                )
            except AssuranceError as exc:
                if args.oracle and "depends on Isabelle oracles" in str(exc):
                    print("oracle rejected")
                    return 0
                raise
            if args.oracle:
                raise AssertionError("oracle-backed theorem was accepted")
            receipt_problems = verify_receipt(receipt, contract)
            if not receipt_problems.ok:
                raise AssertionError(receipt_problems.errors)
            if any(anchor["skip_proof"] for anchor in receipt["anchors"]):
                raise AssertionError("kernel receipt contains skip_proof")
            if (root / "job/home").exists() or (root / "job/audit").exists():
                raise AssertionError("temporary Isabelle state survived successful audit")
            print(receipt["content_sha256"])
        return 0
    finally:
        fixture.close()


if __name__ == "__main__":
    raise SystemExit(main())
