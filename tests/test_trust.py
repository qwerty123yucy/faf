from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from faf7.cli import parser
from faf7.errors import AssuranceError, Problems
from faf7.trust import load_trust_policy, measure_isabelle


class TrustTests(unittest.TestCase):
    def test_measurement_rejects_empty_external_identities(self) -> None:
        with self.assertRaisesRegex(AssuranceError, "policy id"):
            measure_isabelle(Path("/nonexistent"), "", "runtime")
        with self.assertRaisesRegex(AssuranceError, "runtime id"):
            measure_isabelle(Path("/nonexistent"), "policy", "")

    def test_measurement_does_not_overwrite_an_existing_policy(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faf7-trust-test-") as directory:
            output = Path(directory) / "isabelle.toml"
            output.write_text("accepted policy\n", encoding="utf-8")
            args = parser().parse_args(
                [
                    "measure-isabelle",
                    "--root",
                    "/nonexistent",
                    "--id",
                    "policy",
                    "--runtime-id",
                    "runtime",
                    "--output",
                    str(output),
                ]
            )
            with contextlib.redirect_stderr(io.StringIO()):
                status = args.function(args)
            self.assertEqual(status, 1)
            self.assertEqual(
                output.read_text(encoding="utf-8"),
                "accepted policy\n",
            )

    def test_unexecutable_toolchain_is_reported_without_a_traceback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faf7-trust-tool-test-") as directory:
            root = Path(directory) / "Isabelle"
            executable = root / "bin" / "isabelle"
            executable.parent.mkdir(parents=True)
            executable.write_text("#!/bin/sh\n", encoding="utf-8")
            policy_path = Path(directory) / "policy.toml"
            policy_path.write_text(
                "schema_version = 1\n"
                'id = "policy"\n'
                'adapter = "isabelle.v1"\n'
                f'toolchain_root = "{root}"\n'
                'toolchain_version = "Isabelle"\n'
                f'toolchain_sha256 = "{"1" * 64}"\n'
                'runtime_id = "runtime"\n',
                encoding="utf-8",
            )
            problems = Problems()
            load_trust_policy(policy_path, problems, verify_tree=False)
            self.assertTrue(
                any("cannot run trust-policy Isabelle" in error for error in problems.errors)
            )
            with self.assertRaisesRegex(AssuranceError, "cannot run Isabelle"):
                measure_isabelle(root, "policy", "runtime")


if __name__ == "__main__":
    unittest.main()
