from __future__ import annotations

import copy
import shutil
import subprocess
import tempfile
from pathlib import Path

from faf7.candidate import Candidate, prepare_candidate
from faf7.canonical import canonical_sha256, tree_sha256
from faf7.errors import Problems
from faf7.freezer import freeze
from faf7.runner import bwrap_identity

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "examples" / "golden"


def malformed_variants(value: object):
    paths: list[tuple[object, ...]] = []

    def walk(current: object, path: tuple[object, ...] = ()) -> None:
        if isinstance(current, dict):
            for key, child in current.items():
                paths.append(path + (key,))
                walk(child, path + (key,))
        elif isinstance(current, list):
            for index, child in enumerate(current):
                paths.append(path + (index,))
                walk(child, path + (index,))

    walk(value)
    for path in paths:
        for replacement in (None, [], {}, 0, "", float("nan")):
            result = copy.deepcopy(value)
            parent = result
            for key in path[:-1]:
                parent = parent[key]
            if parent[path[-1]] == replacement:
                continue
            parent[path[-1]] = replacement
            yield result


def run(*argv: str, cwd: Path) -> str:
    process = subprocess.run(
        list(argv),
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if process.returncode != 0:
        raise AssertionError(f"command failed: {argv}\n{process.stdout}\n{process.stderr}")
    return process.stdout


class GoldenRepository:
    def __init__(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="faf7-test-")
        self.root = Path(self.temporary.name) / "project"
        self.snapshots: list[tempfile.TemporaryDirectory[str]] = []
        shutil.copytree(GOLDEN, self.root)
        run("git", "init", "-b", "main", cwd=self.root)
        run("git", "config", "user.name", "FAF7 Test", cwd=self.root)
        run("git", "config", "user.email", "faf7@example.invalid", cwd=self.root)
        self.commit("initial")

    def commit(self, message: str) -> None:
        run("git", "add", "-A", cwd=self.root)
        run("git", "commit", "-m", message, cwd=self.root)

    def close(self) -> None:
        for snapshot in self.snapshots:
            snapshot.cleanup()
        self.temporary.cleanup()

    def candidate(self) -> tuple[Candidate | None, Problems]:
        snapshot = tempfile.TemporaryDirectory(prefix="faf7-snapshot-")
        self.snapshots.append(snapshot)
        return prepare_candidate(self.root, Path(snapshot.name) / "repos")

    def frozen(
        self, policies: dict[str, dict[str, object]] | None = None
    ) -> tuple[dict[str, object], Candidate | None, Problems]:
        candidate, problems = self.candidate()
        if candidate is None:
            return {}, None, problems
        contract, freeze_problems = freeze(
            candidate.project,
            candidate.states,
            policies if policies is not None else {"isabelle.v1": dummy_trust()},
        )
        problems.extend(freeze_problems)
        return contract, candidate, problems


def configure_c_claim(fixture: GoldenRepository) -> None:
    implementation = Path(fixture.temporary.name) / "implementation"
    implementation.mkdir()
    (implementation / "sync.c").write_text(
        "int sync_call(void) { return 0; }\n", encoding="utf-8"
    )
    run("git", "init", "-b", "main", cwd=implementation)
    run("git", "config", "user.name", "FAF7 Test", cwd=implementation)
    run("git", "config", "user.email", "faf7@example.invalid", cwd=implementation)
    run("git", "add", "-A", cwd=implementation)
    run("git", "commit", "-m", "implementation baseline", cwd=implementation)
    revision = run("git", "rev-parse", "HEAD", cwd=implementation).strip()
    baseline = fixture.root / "assurance/baseline.toml"
    baseline.write_text(
        baseline.read_text(encoding="utf-8")
        + "\n[[repositories]]\n"
        + 'id = "xvisor"\n'
        + 'role = "implementation"\n'
        + 'path = "../implementation"\n'
        + f'revision = "{revision}"\n',
        encoding="utf-8",
    )
    requirements = fixture.root / "assurance/requirements.toml"
    requirements.write_text(
        requirements.read_text(encoding="utf-8")
        .replace("repositories = []", 'repositories = ["xvisor"]')
        .replace('target = "formal"', 'target = "c"'),
        encoding="utf-8",
    )
    claims = fixture.root / "assurance/claims.toml"
    claims.write_text(
        """schema_version = 1

[[claims]]
id = "CLAIM-SYNC-FORMAL"
module = "sync-model"
requirement = "REQ-SYNC-FORMAL"
outcome = "blocked"
summary = "The abstract model theorem is proved; strict C refinement is unavailable."
reason = "No qualified C-semantics adapter exists."
blocker = "adapter"
established = [{ theory = "Sync_Model", theorem = "strict_sync_return" }]
supporting_evidence = "JOB-SYNC-ISABELLE"
""",
        encoding="utf-8",
    )
    fixture.commit("configure blocked C claim")


def dummy_trust(toolchain_root: Path = Path("/nonexistent")) -> dict[str, object]:
    runner = bwrap_identity()
    toolchain_digest = tree_sha256(toolchain_root) if toolchain_root.is_dir() else "1" * 64
    policy: dict[str, object] = {
        "schema_version": 1,
        "id": "test-isabelle",
        "adapter": "isabelle.v1",
        "toolchain_version": "Isabelle2025-2",
        "toolchain_sha256": toolchain_digest,
        "runtime_id": "test-runtime",
        "runner_version": runner["version"],
        "runner_sha256": runner["sha256"],
        "toolchain_root": str(toolchain_root),
    }
    policy["policy_sha256"] = canonical_sha256(
        {
            key: policy[key]
            for key in (
                "schema_version",
                "id",
                "adapter",
                "toolchain_version",
                "toolchain_sha256",
                "runtime_id",
                "runner_version",
                "runner_sha256",
            )
        }
    )
    return policy
