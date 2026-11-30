"""Tests for workspace bindings, streaming Git materialization, and envelope bundle verification."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from faf.bundle import verify_envelope, verify_release_bundle
from faf.errors import Problems
from faf.model import load_project_slots
from faf.workspace import (
    inspect_repositories,
    materialize_needed_repositories,
    parse_repo_bindings,
)

from support import GoldenWorkspace


class WorkspaceAndBundleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = GoldenWorkspace(cbmc_only=True)

    def tearDown(self) -> None:
        self.ws.close()

    def test_workspace_toml_and_cli_bindings(self) -> None:
        ws_toml = self.ws.base / "workspace.toml"
        ws_toml.write_text(
            'schema_version = 1\n\n[[repositories]]\nid = "impl"\npath = "impl"\n',
            encoding="utf-8",
        )
        problems = Problems()
        slots = load_project_slots(self.ws.proof, problems)
        bindings = parse_repo_bindings(self.ws.proof, [], ws_toml, problems)
        states = inspect_repositories(slots, bindings, problems, require_clean=True)
        self.assertTrue(problems.ok, problems.errors)
        self.assertEqual(states["impl"].commit, self.ws.impl_commit)
        self.assertEqual(states["proof"].commit, self.ws.proof_commit)

    def test_dirty_repository_rejected_when_require_clean(self) -> None:
        (self.ws.impl / "untracked.c").write_text("int x;\n", encoding="utf-8")
        problems = Problems()
        slots = load_project_slots(self.ws.proof, problems)
        bindings = parse_repo_bindings(self.ws.proof, [f"impl={self.ws.impl}"], None, problems)
        inspect_repositories(slots, bindings, problems, require_clean=True)
        self.assertFalse(problems.ok)
        self.assertTrue(any("clean working tree" in e for e in problems.errors), problems.errors)

    def test_streaming_materialization_ignores_gitattributes_and_untracked(self) -> None:
        (self.ws.impl / ".gitattributes").write_text(
            "src/counter_lock.c export-ignore export-subst\n", encoding="utf-8"
        )
        src = self.ws.impl / "src" / "counter_lock.c"
        original_bytes = src.read_bytes()
        self.ws.commit_impl("add gitattributes")
        (self.ws.impl / "ignored_local.txt").write_text("ambient\n", encoding="utf-8")

        problems = Problems()
        slots = load_project_slots(self.ws.proof, problems)
        # Only check impl after removing untracked file for clean state, or inspect with require_clean=False
        bindings = parse_repo_bindings(self.ws.proof, [f"impl={self.ws.impl}"], None, problems)
        states = inspect_repositories(slots, bindings, problems, require_clean=False)
        self.assertTrue(problems.ok, problems.errors)

        with tempfile.TemporaryDirectory(prefix="faf8-mat-") as tmp:
            roots = materialize_needed_repositories(states, {"impl"}, Path(tmp) / "snap")
            self.assertEqual((roots["impl"] / "src" / "counter_lock.c").read_bytes(), original_bytes)
            self.assertFalse((roots["impl"] / "ignored_local.txt").exists())

    def test_envelope_and_bundle_validators_are_total_over_malformed_inputs(self) -> None:
        for bad in (None, 42, [], {}, {"schema_version": 1, "kind": "faf.release", "sha256": "0" * 64, "payload": {}}):
            probs = verify_release_bundle(bad)
            self.assertFalse(probs.ok)
            p2 = Problems()
            self.assertIsNone(verify_envelope(bad, "faf.release", "test", p2))
            self.assertFalse(p2.ok)


if __name__ == "__main__":
    unittest.main()
