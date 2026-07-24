from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from faf7.canonical import file_sha256
from faf7.cli import parser
from faf7.development import validate_working_tree
from faf7.errors import AssuranceError
from faf7.project import Project

from support import GoldenRepository, dummy_trust


class DevelopmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = GoldenRepository()
        self.addCleanup(self.fixture.close)

    def _validation(self, extra_sources: list[dict[str, str]] | None = None) -> dict:
        project = Project(self.fixture.root)
        sources = [
            {
                "ref": str(theory["ref"]),
                "sha256": file_sha256(theory["path"]),
            }
            for theory in project.theories.values()
        ]
        sources.extend(extra_sources or [])
        return {
            "execution": {
                "status": "completed",
                "build_duration_ms": 10,
                "audit_duration_ms": 2,
            },
            "sources": sources,
            "anchors": [],
            "artifacts": [],
        }

    def test_dirty_working_tree_validates_without_commit_identity(self) -> None:
        project_requirement = self.fixture.root / "requirements/PROJECT.md"
        project_requirement.write_text(
            project_requirement.read_text(encoding="utf-8")
            + "\nUncommitted clarification.\n",
            encoding="utf-8",
        )
        with (
            tempfile.TemporaryDirectory(prefix="faf7-development-test-") as directory,
            patch(
                "faf7.development.run_isabelle_validation",
                return_value=self._validation(),
            ),
        ):
            summaries, problems = validate_working_tree(
                self.fixture.root,
                {"isabelle.v1": dummy_trust()},
                Path(directory),
            )
        self.assertTrue(problems.ok, problems.errors)
        self.assertEqual(len(summaries), 1)
        self.assertEqual(set(summaries[0]), {"job", "adapter", "execution"})
        self.assertNotIn("commit", repr(summaries))
        self.assertNotIn("tree", repr(summaries))
        self.assertNotIn("content_sha256", repr(summaries))

    def test_development_rejects_undeclared_built_theory(self) -> None:
        validation = self._validation(
            [{"ref": "proof:formal/Hidden.thy", "sha256": "1" * 64}]
        )
        with (
            tempfile.TemporaryDirectory(prefix="faf7-development-test-") as directory,
            patch(
                "faf7.development.run_isabelle_validation",
                return_value=validation,
            ),
        ):
            summaries, problems = validate_working_tree(
                self.fixture.root,
                {"isabelle.v1": dummy_trust()},
                Path(directory),
            )
        self.assertFalse(problems.ok)
        self.assertEqual(summaries, [])
        self.assertTrue(
            any("undeclared local theories" in error for error in problems.errors)
        )

    def test_development_adapter_failure_cannot_report_success(self) -> None:
        with (
            tempfile.TemporaryDirectory(prefix="faf7-development-test-") as directory,
            patch(
                "faf7.development.run_isabelle_validation",
                side_effect=AssuranceError("Isabelle build error"),
            ),
        ):
            summaries, problems = validate_working_tree(
                self.fixture.root,
                {"isabelle.v1": dummy_trust()},
                Path(directory),
            )
        self.assertFalse(problems.ok)
        self.assertEqual(summaries, [])
        self.assertTrue(any("Isabelle build error" in error for error in problems.errors))

    def test_development_command_has_no_evidence_output_options(self) -> None:
        args = parser().parse_args(["develop"])
        for forbidden in ("bundle", "artifacts", "output", "parent"):
            self.assertFalse(hasattr(args, forbidden))


if __name__ == "__main__":
    unittest.main()
