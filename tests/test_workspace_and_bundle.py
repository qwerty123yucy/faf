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

        # Parent-directory faf-workspace.toml is auto-discovered when workspace_file is None
        auto_ws = self.ws.base / "faf-workspace.toml"
        auto_ws.write_text(ws_toml.read_text(encoding="utf-8"), encoding="utf-8")
        p_auto = Problems()
        b_auto = parse_repo_bindings(self.ws.proof, [], None, p_auto)
        s_auto = inspect_repositories(slots, b_auto, p_auto, require_clean=True)
        self.assertTrue(p_auto.ok, p_auto.errors)
        self.assertEqual(s_auto["impl"].commit, self.ws.impl_commit)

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

        with tempfile.TemporaryDirectory(prefix="faf-mat-") as tmp:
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

    def test_cbmc_receipt_symmetry_and_audit_unwindset(self) -> None:
        from faf.audit import build_audit_report, format_audit_markdown
        from faf.bundle import _verify_cbmc_evidence
        from faf.model import AssuranceProject

        obl_toml = self.ws.proof / "assurance" / "obligations.toml"
        obl_toml.write_text(
            obl_toml.read_text(encoding="utf-8").replace(
                "unwind = 2",
                'unwind = 2\nunwindset = ["loop_a.0:4"]',
                1,
            ),
            encoding="utf-8",
        )
        proj = AssuranceProject(self.ws.proof, {"proof": self.ws.proof, "impl": self.ws.impl})
        self.assertTrue(proj.problems.ok, proj.problems.errors)
        rep = build_audit_report(proj)
        self.assertEqual(rep["cbmc_obligations"][0]["unwindset"], ["loop_a.0:4"])
        md = format_audit_markdown(rep)
        self.assertIn("unwind=2 (unwindset=loop_a.0:4)", md)

        obl_dict = {
            "status": "verified",
            "cbmc": {
                "entry": "scen_a",
                "unwind": 2,
                "unwindset": ["loop_a.0:4"],
                "contract_header": "proof:contracts/lock_contract.h",
                "witnesses": ["ok"],
            },
        }
        base_ev = {
            "entry": "scen_a",
            "unwind": 2,
            "unwindset": ["loop_a.0:4"],
            "contract_header": "proof:contracts/lock_contract.h",
            "disabled_checks": [],
            "missing_body_functions": [],
            "undeclared_stubs": [],
            "overridden_source_functions": [],
            "active_stubs": [],
            "contract_stubs": [],
            "adhoc_stubs": [],
            "unwinding_assertions": True,
            "properties_total": 4,
            "properties_failed": 0,
            "entry_assertions_total": 2,
            "contract_header_assertions": 2,
            "unreachable_entry_assertions": [],
            "witnesses_satisfied": ["ok"],
        }
        p_ok = Problems()
        _verify_cbmc_evidence("OBL-1", obl_dict, dict(base_ev), p_ok)
        self.assertTrue(p_ok.ok, p_ok.errors)

        for bad_patch, expected_sub in (
            ({"partial_slice": True}, "partial --entry slice"),
            ({"entries": ["scen_a", "scen_b"]}, "entries list mismatch"),
            ({"unwindset": []}, "unwindset mismatch"),
        ):
            p_bad = Problems()
            _verify_cbmc_evidence("OBL-1", obl_dict, {**base_ev, **bad_patch}, p_bad)
            self.assertFalse(p_bad.ok)
            self.assertTrue(any(expected_sub in e for e in p_bad.errors), p_bad.errors)

    def test_workspace_resolves_project_root_when_omitted(self) -> None:
        from faf.cli import main
        from faf.workspace import resolve_workspace_and_project_root

        ws_parent = self.ws.proof.parent
        ws_toml = ws_parent / "faf-workspace.toml"
        ws_toml.write_text(
            "schema_version = 1\n\n"
            '[[repositories]]\nid = "proof"\npath = "proof"\n\n'
            '[[repositories]]\nid = "impl"\npath = "impl"\n',
            encoding="utf-8",
        )
        proj_from_cwd, ws_from_cwd = resolve_workspace_and_project_root(
            None, None, cwd=ws_parent
        )
        self.assertEqual(proj_from_cwd, self.ws.proof.resolve())
        self.assertEqual(ws_from_cwd, ws_toml.resolve())

        proj_from_flag, ws_from_flag = resolve_workspace_and_project_root(
            None, ws_toml, cwd=self.ws.impl
        )
        self.assertEqual(proj_from_flag, self.ws.proof.resolve())
        self.assertEqual(ws_from_flag, ws_toml.resolve())

        rc = main(["check", "--workspace", str(ws_toml)])
        self.assertEqual(rc, 0)

        # Also support impl-only faf-workspace.toml with a unique sibling proof directory
        ws_toml.write_text(
            "schema_version = 1\n\n"
            '[[repositories]]\nid = "impl"\npath = "impl"\n',
            encoding="utf-8",
        )
        proj_impl_only, _ = resolve_workspace_and_project_root(
            None, ws_toml, cwd=ws_parent
        )
        self.assertEqual(proj_impl_only, self.ws.proof.resolve())
        rc2 = main(["check", "--workspace", str(ws_toml)])
        self.assertEqual(rc2, 0)


if __name__ == "__main__":
    unittest.main()
