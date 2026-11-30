"""Shared Git repository fixture builders for FAF 8 tests."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_ROOT = REPO_ROOT / "examples" / "golden"


def run_git(root: Path, *args: str) -> str:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LC_ALL": "C.UTF-8",
        "GIT_AUTHOR_NAME": "FAF Test",
        "GIT_AUTHOR_EMAIL": "faf@example.invalid",
        "GIT_COMMITTER_NAME": "FAF Test",
        "GIT_COMMITTER_EMAIL": "faf@example.invalid",
    }
    proc = subprocess.run(
        ["git", "-C", str(root), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        check=True,
        env=env,
    )
    return proc.stdout.strip()


def init_git_repo(directory: Path, message: str = "initial commit") -> str:
    run_git(directory, "init", "-b", "main")
    run_git(directory, "add", "-A")
    run_git(directory, "commit", "-m", message)
    return run_git(directory, "rev-parse", "HEAD")


class GoldenWorkspace:
    """Isolated temporary Git clones of examples/golden/{proof,impl}."""

    def __init__(self, *, cbmc_only: bool = False) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="faf8-test-ws-")
        self.base = Path(self._tmp.name)
        self.proof = self.base / "proof"
        self.impl = self.base / "impl"
        shutil.copytree(GOLDEN_ROOT / "proof", self.proof)
        shutil.copytree(GOLDEN_ROOT / "impl", self.impl)
        if cbmc_only:
            # Drop the Isabelle obligation so full 'faf release' runs offline with CBMC alone
            obl_path = self.proof / "assurance" / "obligations.toml"
            text = obl_path.read_text(encoding="utf-8")
            cut = text.index("[[obligations]]\nid = \"OBL-TX-FORMAL\"")
            obl_path.write_text(text[:cut].rstrip() + "\n", encoding="utf-8")
        self.impl_commit = init_git_repo(self.impl, "initial impl")
        self.proof_commit = init_git_repo(self.proof, "initial proof")

    def commit_proof(self, message: str = "update proof") -> str:
        run_git(self.proof, "add", "-A")
        run_git(self.proof, "commit", "-m", message)
        self.proof_commit = run_git(self.proof, "rev-parse", "HEAD")
        return self.proof_commit

    def commit_impl(self, message: str = "update impl") -> str:
        run_git(self.impl, "add", "-A")
        run_git(self.impl, "commit", "-m", message)
        self.impl_commit = run_git(self.impl, "rev-parse", "HEAD")
        return self.impl_commit

    def close(self) -> None:
        self._tmp.cleanup()
