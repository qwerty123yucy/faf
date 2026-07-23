"""Bubblewrap execution with a constructed environment and resource limits."""

from __future__ import annotations

import hashlib
import resource
import shutil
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


def bwrap_identity() -> dict[str, str]:
    executable = shutil.which("bwrap", path="/usr/sbin:/usr/bin:/bin")
    if not executable:
        raise AssuranceError("bubblewrap is required for assurance execution")
    process = subprocess.run(
        [executable, "--version"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
    )
    if process.returncode != 0:
        raise AssuranceError(f"cannot identify bubblewrap: {process.stderr.strip()}")
    digest = hashlib.sha256(Path(executable).read_bytes()).hexdigest()
    return {"version": process.stdout.strip(), "sha256": digest}


class BubblewrapRunner:
    def __init__(
        self,
        toolchain_root: Path,
        repositories: Mapping[str, Path],
        home: Path,
        output: Path,
        audit: Path | None = None,
    ):
        self.toolchain_root = toolchain_root.resolve()
        self.repositories = {key: value.resolve() for key, value in repositories.items()}
        self.home = home.resolve()
        self.output = output.resolve()
        self.audit = audit.resolve() if audit else None
        self.home.mkdir(parents=True, exist_ok=True)
        self.output.mkdir(parents=True, exist_ok=True)

    def _base(self, cwd: str, extra_env: Mapping[str, str]) -> list[str]:
        executable = shutil.which("bwrap", path="/usr/sbin:/usr/bin:/bin")
        if not executable:
            raise AssuranceError("bubblewrap is required for assurance execution")
        command = [
            executable,
            "--unshare-all",
            "--unshare-user",
            "--disable-userns",
            "--new-session",
            "--die-with-parent",
            "--hostname",
            "faf7",
            "--clearenv",
            "--ro-bind",
            "/usr",
            "/usr",
            "--ro-bind-try",
            "/bin",
            "/bin",
            "--ro-bind-try",
            "/lib",
            "/lib",
            "--ro-bind-try",
            "/lib64",
            "/lib64",
            "--ro-bind",
            "/etc",
            "/etc",
            "--dir",
            "/var",
            "--dir",
            "/var/cache",
            "--ro-bind-try",
            "/var/cache/fontconfig",
            "/var/cache/fontconfig",
            "--ro-bind",
            str(self.toolchain_root),
            "/opt/isabelle",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--dir",
            "/home",
            "--bind",
            str(self.home),
            "/home/runner",
            "--dir",
            "/workspace",
            "--dir",
            "/workspace/repos",
            "--bind",
            str(self.output),
            "/workspace/output",
        ]
        for ident, path in sorted(self.repositories.items()):
            command.extend(["--ro-bind", str(path), f"/workspace/repos/{ident}"])
        if self.audit:
            command.extend(["--ro-bind", str(self.audit), "/workspace/audit"])
        environment = {
            "HOME": "/home/runner",
            "USER_HOME": "/home/runner",
            "ISABELLE_HOME_USER": "/home/runner/.isabelle",
            "USER": "runner",
            "LOGNAME": "runner",
            "PATH": "/opt/isabelle/bin:/usr/bin:/bin",
            "LC_ALL": "C.UTF-8",
            "LANG": "C.UTF-8",
            "TZ": "UTC",
            "SOURCE_DATE_EPOCH": "0",
        }
        environment.update(extra_env)
        for key, value in sorted(environment.items()):
            command.extend(["--setenv", key, value])
        command.extend(["--chdir", cwd, "--"])
        return command

    def run(
        self,
        argv: Sequence[str],
        cwd: str,
        timeout_seconds: int,
        memory_mb: int,
        extra_env: Mapping[str, str] | None = None,
        cpu_time_multiplier: int = 1,
    ) -> RunResult:
        command = self._base(cwd, extra_env or {}) + list(argv)

        def limits() -> None:
            # JVM and Poly/ML reserve substantially more virtual address space than
            # their resident set. RLIMIT_AS is an 8x safety envelope; hard RSS
            # isolation remains part of the qualified host runtime policy.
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
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                preexec_fn=limits,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
            )
        except OSError as exc:
            raise AssuranceError(f"cannot start isolated adapter: {exc}") from exc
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
            returncode = process.wait(timeout=timeout_seconds + 10)
            status = "completed" if returncode == 0 else "error"
        except subprocess.TimeoutExpired:
            status = "timeout"
            returncode = None
            process.kill()
            process.wait()
        stdout_thread.join()
        stderr_thread.join()
        process.stdout.close()
        process.stderr.close()
        stdout = b"".join(stdout_chunks).decode("utf-8", errors="replace")
        stderr = b"".join(stderr_chunks).decode("utf-8", errors="replace")
        duration_ms = int((time.monotonic() - started) * 1000)
        return RunResult(status, returncode, duration_ms, stdout, stderr)
