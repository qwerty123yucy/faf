from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from faf7.errors import Problems
from faf7.repository import capture_repositories, materialize_all

from support import GoldenRepository


class RepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = GoldenRepository()
        self.addCleanup(self.fixture.close)

    def test_materialization_excludes_ignored_files(self) -> None:
        ignored = self.fixture.root / "ignored-secret.thy"
        ignored.write_text("theory Ignored imports Main begin end\n", encoding="utf-8")
        gitignore = self.fixture.root / ".gitignore"
        gitignore.write_text(gitignore.read_text(encoding="utf-8") + "ignored-secret.thy\n", encoding="utf-8")
        self.fixture.commit("ignore ambient theory")
        problems = Problems()
        states = capture_repositories(self.fixture.root, problems)
        self.assertTrue(problems.ok, problems.errors)
        with tempfile.TemporaryDirectory(prefix="faf7-materialize-test-") as directory:
            paths = materialize_all(states, Path(directory) / "repos")
            self.assertFalse((paths["proof"] / "ignored-secret.thy").exists())

    def test_dirty_repository_cannot_freeze(self) -> None:
        source = self.fixture.root / "requirements/PROJECT.md"
        source.write_text(source.read_text(encoding="utf-8") + "dirty\n", encoding="utf-8")
        problems = Problems()
        capture_repositories(self.fixture.root, problems)
        self.assertFalse(problems.ok)
        self.assertTrue(any("must be clean" in error for error in problems.errors))

    def test_git_attributes_cannot_rewrite_candidate_tree(self) -> None:
        payload = self.fixture.root / "payload.txt"
        payload.write_bytes(b"exact\r\nbytes\n")
        (self.fixture.root / ".gitattributes").write_text(
            "payload.txt export-ignore\n", encoding="utf-8"
        )
        self.fixture.commit("add attribute-sensitive payload")
        problems = Problems()
        states = capture_repositories(self.fixture.root, problems)
        self.assertTrue(problems.ok, problems.errors)
        with tempfile.TemporaryDirectory(prefix="faf7-materialize-test-") as directory:
            paths = materialize_all(states, Path(directory) / "repos")
            self.assertEqual((paths["proof"] / "payload.txt").read_bytes(), b"exact\r\nbytes\n")


if __name__ == "__main__":
    unittest.main()
