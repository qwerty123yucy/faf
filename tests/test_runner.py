from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from faf7.isabelle_adapter import _available_thread_count
from faf7.runner import BubblewrapRunner, _cpu_time_limit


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

    def test_environment_network_and_mount_boundaries(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faf7-runner-test-") as directory:
            root = Path(directory)
            repository = root / "repo"
            repository.mkdir()
            toolchain = root / "toolchain"
            toolchain.mkdir()
            (repository / "input.txt").write_text("fixed\n", encoding="utf-8")
            runner = BubblewrapRunner(
                toolchain,
                {"proof": repository},
                root / "home",
                root / "output",
            )
            environment = runner.run(
                [
                    "/usr/bin/python3",
                    "-c",
                    "import os; assert 'FAF7_AMBIENT' not in os.environ; "
                    "assert not os.path.exists('/home/yucy'); "
                    "open('/workspace/output/result', 'w').write('ok')",
                ],
                "/workspace/repos/proof",
                10,
                1024,
                {"FAF7_DECLARED": "yes"},
            )
            self.assertEqual(environment.status, "completed", environment.stderr)
            self.assertEqual((root / "output/result").read_text(encoding="utf-8"), "ok")
            readonly = runner.run(
                [
                    "/usr/bin/python3",
                    "-c",
                    "open('/workspace/repos/proof/input.txt', 'w').write('changed')",
                ],
                "/workspace/repos/proof",
                10,
                1024,
            )
            self.assertEqual(readonly.status, "error")
            network = runner.run(
                [
                    "/usr/bin/python3",
                    "-c",
                    "import socket; socket.create_connection(('1.1.1.1', 53), 1)",
                ],
                "/workspace/repos/proof",
                10,
                1024,
            )
            self.assertEqual(network.status, "error")

    def test_output_capture_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faf7-runner-output-test-") as directory:
            root = Path(directory)
            repository = root / "repo"
            repository.mkdir()
            toolchain = root / "toolchain"
            toolchain.mkdir()
            runner = BubblewrapRunner(
                toolchain,
                {"proof": repository},
                root / "home",
                root / "output",
            )
            result = runner.run(
                [
                    "/usr/bin/python3",
                    "-c",
                    "import sys; sys.stdout.write('x' * (9 * 1024 * 1024))",
                ],
                "/workspace/repos/proof",
                10,
                1024,
            )
            self.assertEqual(result.status, "completed", result.stderr)
            self.assertIn("output truncated at 8 MiB", result.stdout)
            self.assertLess(len(result.stdout), 9 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
