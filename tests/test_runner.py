from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from faf7.errors import AssuranceError
from faf7.isabelle_adapter import _available_thread_count
from faf7.runner import ProcessRunner, _cpu_time_limit


class RunnerTests(unittest.TestCase):
    def test_parallel_cpu_envelope_preserves_wall_timeout(self) -> None:
        self.assertEqual(_cpu_time_limit(1800, 24), 43200)
        self.assertEqual(_cpu_time_limit(1800, 0), 1800)

    def test_isabelle_threads_follow_process_affinity_with_cpu_count_fallback(self) -> None:
        with patch(
            "faf7.isabelle_adapter.os.sched_getaffinity",
            return_value={0, 2, 4},
        ):
            self.assertEqual(_available_thread_count(), 3)
        with (
            patch(
                "faf7.isabelle_adapter.os.sched_getaffinity",
                side_effect=OSError,
            ),
            patch("faf7.isabelle_adapter.os.cpu_count", return_value=6),
        ):
            self.assertEqual(_available_thread_count(), 6)

    def test_constructed_environment_and_working_directory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faf7-runner-test-") as directory:
            root = Path(directory)
            work = root / "work"
            work.mkdir()
            home = root / "home"
            runner = ProcessRunner(root / "toolchain", home)
            with patch.dict("os.environ", {"FAF7_AMBIENT": "forbidden"}, clear=False):
                result = runner.run(
                    [
                        "/usr/bin/python3",
                        "-c",
                        "import os, pathlib; "
                        "assert 'FAF7_AMBIENT' not in os.environ; "
                        "assert os.environ['FAF7_DECLARED'] == 'yes'; "
                        "assert pathlib.Path.cwd() == pathlib.Path(os.environ['EXPECTED_CWD']); "
                        "assert pathlib.Path(os.environ['HOME']) == pathlib.Path(os.environ['EXPECTED_HOME'])",
                    ],
                    work,
                    10,
                    1024,
                    {
                        "FAF7_DECLARED": "yes",
                        "EXPECTED_CWD": str(work),
                        "EXPECTED_HOME": str(home),
                    },
                )
            self.assertEqual(result.status, "completed", result.stderr)

    def test_output_capture_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faf7-runner-output-test-") as directory:
            root = Path(directory)
            work = root / "work"
            work.mkdir()
            runner = ProcessRunner(root / "toolchain", root / "home")
            result = runner.run(
                [
                    "/usr/bin/python3",
                    "-c",
                    "import sys; sys.stdout.write('x' * (9 * 1024 * 1024))",
                ],
                work,
                10,
                1024,
            )
            self.assertEqual(result.status, "completed", result.stderr)
            self.assertIn("output truncated at 8 MiB", result.stdout)
            self.assertLess(len(result.stdout), 9 * 1024 * 1024)

    def test_wall_timeout_is_enforced_without_hidden_grace_period(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faf7-runner-timeout-test-") as directory:
            root = Path(directory)
            work = root / "work"
            work.mkdir()
            runner = ProcessRunner(root / "toolchain", root / "home")
            result = runner.run(
                ["/usr/bin/python3", "-c", "import time; time.sleep(30)"],
                work,
                1,
                1024,
            )
            self.assertEqual(result.status, "timeout")
            self.assertIsNone(result.returncode)
            self.assertLess(result.duration_ms, 5000)

    def test_process_setup_failure_is_an_assurance_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faf7-runner-start-test-") as directory:
            root = Path(directory)
            work = root / "work"
            work.mkdir()
            runner = ProcessRunner(root / "toolchain", root / "home")
            with (
                patch(
                    "faf7.runner.subprocess.Popen",
                    side_effect=subprocess.SubprocessError("resource setup failed"),
                ),
                self.assertRaisesRegex(AssuranceError, "cannot start adapter process"),
            ):
                runner.run(["unused"], work, 10, 1024)


if __name__ == "__main__":
    unittest.main()
