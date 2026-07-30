"""Direct adapter execution with a constructed environment and resource limits."""

from __future__ import annotations

import os
import resource
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

from .errors import AssuranceError


@dataclass
class RunResult:
    status: str
    returncode: int | None
    duration_ms: int
    stdout: str
    stderr: str


def _cpu_time_limit(timeout_seconds: int, multiplier: int) -> int:
    return timeout_seconds * max(1, multiplier)


class ProcessRunner:
    """Run one fixed adapter command under the accepted external runtime."""

    def __init__(self, toolchain_root: Path, home: Path):
        self.toolchain_root = toolchain_root.resolve()
        self.home = home.resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "tmp").mkdir(exist_ok=True)

    def _environment(self, extra: Mapping[str, str]) -> dict[str, str]:
        environment = {
            "HOME": str(self.home),
            "USER_HOME": str(self.home),
            "ISABELLE_HOME_USER": str(self.home / ".isabelle"),
            "USER": "runner",
            "LOGNAME": "runner",
            "PATH": f"{self.toolchain_root / 'bin'}:/usr/bin:/bin",
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
            "TZ": "UTC",
            "SOURCE_DATE_EPOCH": "0",
            "TMPDIR": str(self.home / "tmp"),
        }
        overlap = set(environment) & set(extra)
        if overlap:
            raise AssuranceError(
                f"adapter environment overrides reserved variables: {sorted(overlap)}"
            )
        environment.update(extra)
        return environment

    def run(
        self,
        argv: Sequence[str],
        cwd: Path,
        timeout_seconds: int,
        memory_mb: int,
        extra_env: Mapping[str, str] | None = None,
        cpu_time_multiplier: int = 1,
    ) -> RunResult:
        command = list(argv)
        directory = cwd.resolve()
        if not command:
            raise AssuranceError("adapter command must not be empty")
        if not directory.is_dir():
            raise AssuranceError(f"adapter working directory does not exist: {directory}")

        def limits() -> None:
            # JVM and Poly/ML reserve substantially more virtual address space than
            # their resident set. RLIMIT_AS is an 8x safety envelope; hard RSS
            # accounting remains part of the accepted external runtime.
            memory = memory_mb * 8 * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
            cpu_time = _cpu_time_limit(timeout_seconds, cpu_time_multiplier)
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_time, cpu_time + 5))
            file_limit = max(16 * 1024**3, memory_mb * 2 * 1024 * 1024)
            resource.setrlimit(resource.RLIMIT_FSIZE, (file_limit, file_limit))
            resource.setrlimit(resource.RLIMIT_NOFILE, (1024, 1024))

        started = time.monotonic()
        try:
            process = subprocess.Popen(
                command,
                cwd=directory,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                preexec_fn=limits,
                start_new_session=True,
                env=self._environment(extra_env or {}),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise AssuranceError(f"cannot start adapter process: {exc}") from exc
        limit = 8 * 1024 * 1024

        def drain(stream: object, chunks: list[bytes]) -> None:
            retained = 0
            truncated = False
            while True:
                data = stream.read(65536)
                if not data:
                    break
                if retained < limit:
                    value = data[: limit - retained]
                    chunks.append(value)
                    retained += len(value)
                    truncated = len(value) != len(data)
                else:
                    truncated = True
            if truncated:
                chunks.append(b"\n[FAF7 output truncated at 8 MiB]\n")

        stdout_chunks: list[bytes] = []
        stderr_chunks: list[bytes] = []
        assert process.stdout is not None and process.stderr is not None
        stdout_thread = threading.Thread(
            target=drain, args=(process.stdout, stdout_chunks), daemon=True
        )
        stderr_thread = threading.Thread(
            target=drain, args=(process.stderr, stderr_chunks), daemon=True
        )
        stdout_thread.start()
        stderr_thread.start()
        try:
            returncode = process.wait(timeout=timeout_seconds)
            status = "completed" if returncode == 0 else "error"
        except subprocess.TimeoutExpired:
            status = "timeout"
            returncode = None
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        stdout_thread.join()
        stderr_thread.join()
        process.stdout.close()
        process.stderr.close()
        stdout = b"".join(stdout_chunks).decode("utf-8", errors="replace")
        stderr = b"".join(stderr_chunks).decode("utf-8", errors="replace")
        duration_ms = int((time.monotonic() - started) * 1000)
        return RunResult(status, returncode, duration_ms, stdout, stderr)
