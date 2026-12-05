"""Direct tool execution with constructed environment, timeout cleanup, and bounded capture."""

from __future__ import annotations

import ctypes
import os
import resource
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

from .errors import AssuranceError

_PR_SET_PDEATHSIG = 1
_LIBC = ctypes.CDLL(None) if sys.platform == "linux" else None


def available_cpu_slots() -> int:
    try:
        return max(1, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        return max(1, os.cpu_count() or 2)


def available_memory_mb() -> int | None:
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None
    try:
        for line in meminfo.read_text(encoding="ascii", errors="ignore").splitlines():
            if line.startswith("MemAvailable:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1]) // 1024
    except OSError:
        return None
    return None


def bounded_worker_count(
    requested_budget: int,
    task_count: int = 1,
    *,
    per_worker_mb: int = 0,
) -> int:
    limit = min(max(1, requested_budget), max(1, task_count), available_cpu_slots())
    if per_worker_mb > 0:
        avail = available_memory_mb()
        if avail is not None:
            limit = min(limit, max(1, avail // per_worker_mb))
    return max(1, limit)


@dataclass(frozen=True)
class RunResult:
    status: str  # "completed" | "error" | "timeout"
    returncode: int | None
    duration_ms: int
    stdout: str
    stderr: str


class ProcessRunner:
    """Execute fixed adapter commands without a shell in a clean constructed environment."""

    def __init__(self, home: Path, extra_path_dirs: Sequence[Path] = ()):
        self.home = home.resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "tmp").mkdir(exist_ok=True)
        path_entries = [str(p.resolve()) for p in extra_path_dirs] + ["/usr/bin", "/bin"]
        self._path = ":".join(dict.fromkeys(path_entries))

    def _environment(self, extra: Mapping[str, str]) -> dict[str, str]:
        env = {
            "HOME": str(self.home),
            "USER_HOME": str(self.home),
            "ISABELLE_HOME_USER": str(self.home / ".isabelle"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "USER": "runner",
            "LOGNAME": "runner",
            "PATH": self._path,
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
            "TZ": "UTC",
            "SOURCE_DATE_EPOCH": "0",
            "TMPDIR": str(self.home / "tmp"),
        }
        overlap = set(env) & set(extra)
        if overlap:
            raise AssuranceError(f"adapter environment overrides reserved keys: {sorted(overlap)}")
        env.update(extra)
        return env

    def run(
        self,
        argv: Sequence[str],
        cwd: Path,
        *,
        timeout_seconds: int = 600,
        memory_mb: int | None = None,
        extra_env: Mapping[str, str] | None = None,
        cpu_time_multiplier: int = 1,
    ) -> RunResult:
        command = list(argv)
        directory = cwd.resolve()
        if not command:
            raise AssuranceError("adapter command must not be empty")
        if not directory.is_dir():
            raise AssuranceError(f"adapter working directory does not exist: {directory}")
        if timeout_seconds < 1:
            raise AssuranceError("timeout_seconds must be >= 1")

        def apply_limits() -> None:
            if _LIBC is not None:
                try:
                    _LIBC.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
                except Exception:
                    pass
            cpu_limit = timeout_seconds * max(1, cpu_time_multiplier)
            try:
                resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit + 5))
            except (OSError, ValueError):
                pass
            file_limit = 16 * 1024**3
            try:
                resource.setrlimit(resource.RLIMIT_FSIZE, (file_limit, file_limit))
            except (OSError, ValueError):
                pass
            if memory_mb is not None and memory_mb > 0:
                as_bytes = memory_mb * 1024 * 1024
                try:
                    _, hard = resource.getrlimit(resource.RLIMIT_AS)
                    if hard == resource.RLIM_INFINITY or as_bytes <= hard:
                        resource.setrlimit(resource.RLIMIT_AS, (as_bytes, hard))
                except (OSError, ValueError):
                    pass

        started = time.monotonic()
        try:
            proc = subprocess.Popen(
                command,
                cwd=directory,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                preexec_fn=apply_limits,
                start_new_session=True,
                env=self._environment(extra_env or {}),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise AssuranceError(f"cannot start process '{command[0]}': {exc}") from exc

        capture_limit = 32 * 1024 * 1024

        def drain(stream: object, chunks: list[bytes]) -> None:
            retained = 0
            truncated = False
            while True:
                data = stream.read(65536)  # type: ignore[attr-defined]
                if not data:
                    break
                if retained < capture_limit:
                    piece = data[: capture_limit - retained]
                    chunks.append(piece)
                    retained += len(piece)
                    if len(piece) < len(data):
                        truncated = True
                else:
                    truncated = True
            if truncated:
                chunks.append(b"\n[FAF output truncated at 32 MiB]\n")

        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        assert proc.stdout is not None and proc.stderr is not None
        t_out = threading.Thread(target=drain, args=(proc.stdout, out_chunks), daemon=True)
        t_err = threading.Thread(target=drain, args=(proc.stderr, err_chunks), daemon=True)
        t_out.start()
        t_err.start()

        def reap_group() -> None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            if proc.poll() is None:
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                proc.wait()

        try:
            try:
                rc = proc.wait(timeout=timeout_seconds)
                if rc == -signal.SIGXCPU:
                    status = "timeout"
                else:
                    status = "completed" if rc == 0 else "error"
            except subprocess.TimeoutExpired:
                status = "timeout"
                rc = None
                reap_group()
        finally:
            reap_group()
            t_out.join(timeout=2)
            t_err.join(timeout=2)
            proc.stdout.close()
            proc.stderr.close()

        stdout = b"".join(out_chunks).decode("utf-8", errors="replace")
        stderr = b"".join(err_chunks).decode("utf-8", errors="replace")
        duration_ms = int((time.monotonic() - started) * 1000)
        return RunResult(status=status, returncode=rc, duration_ms=duration_ms, stdout=stdout, stderr=stderr)
