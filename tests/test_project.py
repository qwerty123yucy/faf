from __future__ import annotations

import unittest

from faf7.bundle import build_bundle, verify_change_against_parent
from faf7.contract import verify_contract
from faf7.project import Project

from support import GoldenRepository, configure_c_claim, dummy_trust


class ProjectTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = GoldenRepository()
        self.addCleanup(self.fixture.close)

    def test_golden_source_is_valid(self) -> None:
        candidate, problems = self.fixture.candidate()
        self.assertIsNotNone(candidate)
        self.assertTrue(problems.ok, problems.errors)

    def test_job_cannot_self_declare_capability(self) -> None:
        job = self.fixture.root / "assurance/jobs/sync-isabelle.toml"
        job.write_text(job.read_text(encoding="utf-8") + 'provides = ["proof"]\n', encoding="utf-8")
        project = Project(self.fixture.root)
        self.assertFalse(project.problems.ok)
        self.assertTrue(any("unknown field: provides" in error for error in project.problems.errors))

    def test_undeclared_local_import_is_rejected(self) -> None:
        hidden = self.fixture.root / "formal/Hidden.thy"
        hidden.write_text("theory Hidden imports Main begin lemma hidden: True by simp end\n", encoding="utf-8")
        model = self.fixture.root / "formal/Sync_Model.thy"
        model.write_text(
            model.read_text(encoding="utf-8").replace("imports Sync_Contract", "imports Sync_Contract Hidden"),
            encoding="utf-8",
        )
        self.fixture.commit("add undeclared imported theory")
        project = Project(self.fixture.root)
        self.assertFalse(project.problems.ok)
        self.assertTrue(any("undeclared local theory Hidden" in error for error in project.problems.errors))

    def test_path_qualified_undeclared_local_import_is_rejected(self) -> None:
        hidden = self.fixture.root / "formal/extra/Hidden.thy"
        hidden.parent.mkdir()
        hidden.write_text(
            "theory Hidden imports Main begin lemma hidden: True by simp end\n",
            encoding="utf-8",
        )
        model = self.fixture.root / "formal/Sync_Model.thy"
        model.write_text(
            model.read_text(encoding="utf-8").replace(
                "imports Sync_Contract", 'imports Sync_Contract "extra/Hidden"'
            ),
            encoding="utf-8",
        )
        self.fixture.commit("add path-qualified undeclared theory")
        candidate, problems = self.fixture.candidate()
        self.assertIsNotNone(candidate)
        self.assertFalse(problems.ok)
        self.assertTrue(
            any("undeclared local theory Hidden" in error for error in problems.errors)
        )

    def test_proof_escape_is_rejected(self) -> None:
        model = self.fixture.root / "formal/Sync_Model.thy"
        model.write_text(
            model.read_text(encoding="utf-8").replace(
                "using assms by (auto simp: valid_return_def strictly_synchronized_def)",
                "sorry",
            ),
            encoding="utf-8",
        )
        project = Project(self.fixture.root)
        self.assertFalse(project.problems.ok)
        self.assertTrue(any("proof escape" in error for error in project.problems.errors))

    def test_proof_escape_words_in_documentation_are_ignored(self) -> None:
        model = self.fixture.root / "formal/Sync_Model.thy"
        model.write_text(
            model.read_text(encoding="utf-8").replace(
                "begin", "begin\n\ntext " + r"\<open>The word sorry is documentation.\<close>", 1
            ),
            encoding="utf-8",
        )
        self.assertTrue(Project(self.fixture.root).problems.ok)

    def test_embedded_isabelle_ml_is_rejected(self) -> None:
        model = self.fixture.root / "formal/Sync_Model.thy"
        model.write_text(
            model.read_text(encoding="utf-8").replace(
                "begin", "begin\n\nML " + r'\<open>error "untrusted"\<close>', 1
            ),
            encoding="utf-8",
        )
        project = Project(self.fixture.root)
        self.assertFalse(project.problems.ok)
        self.assertTrue(
            any("embedded Isabelle/ML commands" in error for error in project.problems.errors)
        )

    def test_embedded_code_words_in_documentation_are_ignored(self) -> None:
        model = self.fixture.root / "formal/Sync_Model.thy"
        model.write_text(
            model.read_text(encoding="utf-8").replace(
                "begin",
                "begin\n\ntext " + r"\<open>ML and oracle are documentation.\<close>",
                1,
            ),
            encoding="utf-8",
        )
        self.assertTrue(Project(self.fixture.root).problems.ok)

    def test_duplicate_local_theory_names_are_rejected(self) -> None:
        duplicate = self.fixture.root / "formal/copy/Sync_Model.thy"
        duplicate.parent.mkdir()
        duplicate.write_text(
            (self.fixture.root / "formal/Sync_Model.thy").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        self.fixture.commit("add ambiguous theory")
        project = Project(self.fixture.root)
        self.assertFalse(project.problems.ok)
        self.assertTrue(any("theory name is ambiguous" in error for error in project.problems.errors))

    def test_ignored_theories_and_jobs_are_absent_from_candidate(self) -> None:
        exclude = self.fixture.root / ".git/info/exclude"
        exclude.write_text(
            exclude.read_text(encoding="utf-8")
            + "\nformal/Ignored.thy\nassurance/jobs/ignored.toml\n",
            encoding="utf-8",
        )
        (self.fixture.root / "formal/Ignored.thy").write_text(
            "theory Ignored imports Main begin lemma ignored: True by simp end\n",
            encoding="utf-8",
        )
        (self.fixture.root / "assurance/jobs/ignored.toml").write_text(
            "this is not even valid TOML = [\n", encoding="utf-8"
        )
        candidate, problems = self.fixture.candidate()
        self.assertTrue(problems.ok, problems.errors)
        self.assertIsNotNone(candidate)
        assert candidate is not None
        self.assertFalse((candidate.repositories["proof"] / "formal/Ignored.thy").exists())

    def test_blocked_c_claim_can_expose_established_formal_fact(self) -> None:
        configure_c_claim(self.fixture)
        contract, _, problems = self.fixture.frozen({"isabelle.v1": dummy_trust()})
        self.assertTrue(problems.ok, problems.errors)
        self.assertTrue(verify_contract(contract).ok, verify_contract(contract).errors)
        claim = contract["claims"][0]
        self.assertEqual(claim["target"], "c")
        self.assertEqual(claim["outcome"], "blocked")
        self.assertEqual(claim["established"][0]["theorem"], "strict_sync_return")

    def test_middle_change_invalidates_input_not_governed_boundary(self) -> None:
        first, _, first_problems = self.fixture.frozen(
            {"isabelle.v1": dummy_trust()}
        )
        self.assertTrue(first_problems.ok, first_problems.errors)
        source = self.fixture.root / "requirements/PROJECT.md"
        source.write_text(source.read_text(encoding="utf-8") + "\nInternal clarification.\n", encoding="utf-8")
        self.fixture.commit("refine project model")
        second, _, second_problems = self.fixture.frozen(
            {"isabelle.v1": dummy_trust()}
        )
        self.assertTrue(second_problems.ok, second_problems.errors)
        self.assertNotEqual(first["inputs"], second["inputs"])
        self.assertEqual(
            first["governed_boundary"]["content_sha256"],
            second["governed_boundary"]["content_sha256"],
        )

    def test_boundary_change_changes_governed_digest(self) -> None:
        first, _, problems = self.fixture.frozen({"isabelle.v1": dummy_trust()})
        self.assertTrue(problems.ok, problems.errors)
        source = self.fixture.root / "requirements/BOUNDARY.md"
        source.write_text(source.read_text(encoding="utf-8") + "\nBoundary change.\n", encoding="utf-8")
        self.fixture.commit("change boundary")
        second, _, problems = self.fixture.frozen({"isabelle.v1": dummy_trust()})
        self.assertTrue(problems.ok, problems.errors)
        self.assertNotEqual(
            first["governed_boundary"]["content_sha256"],
            second["governed_boundary"]["content_sha256"],
        )

    def test_active_job_requires_external_trust_policy(self) -> None:
        _, _, problems = self.fixture.frozen({})
        self.assertFalse(problems.ok)
        self.assertTrue(any("no external trust policy" in error for error in problems.errors))

    def test_requirement_decision_is_transition_evidence_not_governed_state(self) -> None:
        first, _, problems = self.fixture.frozen()
        self.assertTrue(problems.ok, problems.errors)
        parent = build_bundle(first, [])
        decision = self.fixture.root / "requirements/DECISION.md"
        decision.write_text("Approved boundary extension.\n", encoding="utf-8")
        boundary = self.fixture.root / "requirements/BOUNDARY.md"
        boundary.write_text(
            boundary.read_text(encoding="utf-8") + "\nApproved extension.\n",
            encoding="utf-8",
        )
        baseline = self.fixture.root / "assurance/baseline.toml"
        prefix = baseline.read_text(encoding="utf-8").split("[change]\n", 1)[0]
        baseline.write_text(
            prefix
            + "[change]\n"
            + 'summary = "Approve the extended boundary."\n'
            + f'parent = "{parent["content_sha256"]}"\n'
            + 'requirements = [{ id = "DECISION-BOUNDARY", '
            + 'decision = "proof:requirements/DECISION.md", '
            + 'reason = "External approval." }]\n'
            + "implementations = []\n",
            encoding="utf-8",
        )
        self.fixture.commit("approve boundary extension")
        second, _, problems = self.fixture.frozen()
        self.assertTrue(problems.ok, problems.errors)
        self.assertTrue(verify_change_against_parent(second, parent).ok)
        self.assertNotIn(
            "proof:requirements/DECISION.md", second["governed_boundary"]["files"]
        )

        second_bundle = build_bundle(second, [])
        prefix = baseline.read_text(encoding="utf-8").split("[change]\n", 1)[0]
        baseline.write_text(
            prefix
            + "[change]\n"
            + 'summary = "Continue from the accepted boundary."\n'
            + f'parent = "{second_bundle["content_sha256"]}"\n'
            + "requirements = []\n"
            + "implementations = []\n",
            encoding="utf-8",
        )
        self.fixture.commit("continue accepted frontier")
        third, _, problems = self.fixture.frozen()
        self.assertTrue(problems.ok, problems.errors)
        self.assertTrue(verify_change_against_parent(third, second_bundle).ok)
        self.assertEqual(
            second["governed_boundary"]["content_sha256"],
            third["governed_boundary"]["content_sha256"],
        )

    def test_intermediate_requirement_renaming_preserves_governed_boundary(self) -> None:
        first, _, problems = self.fixture.frozen()
        self.assertTrue(problems.ok, problems.errors)
        requirements = self.fixture.root / "assurance/requirements.toml"
        requirements.write_text(
            requirements.read_text(encoding="utf-8")
            .replace("REQ-SYNC-PROJECT", "REQ-SYNC-PROJECT-V2")
            .replace("REQ-SYNC-FORMAL", "REQ-SYNC-FORMAL-V2"),
            encoding="utf-8",
        )
        claims = self.fixture.root / "assurance/claims.toml"
        claims.write_text(
            claims.read_text(encoding="utf-8").replace(
                "REQ-SYNC-FORMAL", "REQ-SYNC-FORMAL-V2"
            ),
            encoding="utf-8",
        )
        self.fixture.commit("refactor intermediate requirement identities")
        second, _, problems = self.fixture.frozen()
        self.assertTrue(problems.ok, problems.errors)
        self.assertEqual(
            first["governed_boundary"]["content_sha256"],
            second["governed_boundary"]["content_sha256"],
        )

    def test_singular_requirement_parent_is_not_accepted(self) -> None:
        requirements = self.fixture.root / "assurance/requirements.toml"
        requirements.write_text(
            requirements.read_text(encoding="utf-8").replace(
                'parents = ["REQ-SYNC-ORIGINAL"]',
                'parent = "REQ-SYNC-ORIGINAL"',
            ),
            encoding="utf-8",
        )
        project = Project(self.fixture.root)
        self.assertFalse(project.problems.ok)
        self.assertTrue(
            any("unknown field: parent" in error for error in project.problems.errors)
        )
        self.assertTrue(
            any("parents must be a non-empty array" in error for error in project.problems.errors)
        )

    def test_multiple_requirement_parents_expand_exact_lineage(self) -> None:
        second_original = self.fixture.root / "requirements/ORIGINAL-INTEGRITY.md"
        second_original.write_text(
            "# Original integrity requirement\n\nThe acknowledged set remains coherent.\n",
            encoding="utf-8",
        )
        requirements = self.fixture.root / "assurance/requirements.toml"
        source = requirements.read_text(encoding="utf-8")
        source = source.replace(
            'parents = ["REQ-SYNC-PROJECT"]',
            'parents = ["REQ-SYNC-PROJECT", "REQ-SYNC-INTEGRITY-PROJECT"]',
        )
        source += """

[[requirements]]
id = "REQ-SYNC-INTEGRITY-ORIGINAL"
level = "original"
source = "proof:requirements/ORIGINAL-INTEGRITY.md"

[[requirements]]
id = "REQ-SYNC-INTEGRITY-PROJECT"
level = "project"
source = "proof:requirements/PROJECT.md"
parents = ["REQ-SYNC-ORIGINAL", "REQ-SYNC-INTEGRITY-ORIGINAL"]
profile = "PROFILE-SYNC"
subject = "SUBJECT-SYNC-PROTOCOL"
"""
        requirements.write_text(source, encoding="utf-8")
        self.fixture.commit("add overlapping requirement lineage")

        contract, _, problems = self.fixture.frozen()
        self.assertTrue(problems.ok, problems.errors)
        self.assertTrue(verify_contract(contract).ok, verify_contract(contract).errors)
        self.assertEqual(
            {
                requirement["id"]
                for requirement in contract["requirements"]["requirements"]
            },
            {
                "REQ-SYNC-ORIGINAL",
                "REQ-SYNC-PROJECT",
                "REQ-SYNC-INTEGRITY-ORIGINAL",
                "REQ-SYNC-INTEGRITY-PROJECT",
                "REQ-SYNC-FORMAL",
            },
        )
        self.assertEqual(
            {
                obligation["original"]
                for obligation in contract["governed_boundary"]["obligations"]
            },
            {"REQ-SYNC-ORIGINAL", "REQ-SYNC-INTEGRITY-ORIGINAL"},
        )


if __name__ == "__main__":
    unittest.main()
