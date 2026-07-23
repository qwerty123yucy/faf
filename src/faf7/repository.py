"""Git capture and exact materialization from immutable tree objects."""

from __future__ import annotations

import os
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .errors import AssuranceError, Problems


def git(root: Path, *args: str, check: bool = True) -> str:
    process = subprocess.run(
        ["git", "-C", str(root), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C.UTF-8"},
    )
    if check and process.returncode != 0:
        raise AssuranceError(
            f"git {' '.join(args)} failed in {root}: {process.stderr.strip()}"
        )
    return process.stdout.strip()


@dataclass(frozen=True)
class RepositoryState:
    id: str
    role: str
    root: Path
    commit: str
    tree: str

    def as_contract(self) -> dict[str, str]:
        return {
            "id": self.id,
            "role": self.role,
            "commit": self.commit,
            "tree": self.tree,
        }


def _inspect_repositories(
    repositories: dict[str, dict[str, Any]],
    roots: dict[str, Path],
    problems: Problems,
) -> dict[str, RepositoryState]:
    states: dict[str, RepositoryState] = {}
    for ident, item in repositories.items():
        root = roots[ident]
        label = f"repository {ident}"
        try:
            top = Path(git(root, "rev-parse", "--show-toplevel")).resolve()
            if top != root.resolve():
                problems.error(f"{label} path is not a Git repository root")
                continue
            commit = git(root, "rev-parse", "HEAD")
            tree = git(root, "rev-parse", "HEAD^{tree}")
            status = git(
                root,
                "-c",
                "core.quotepath=false",
                "status",
                "--porcelain=v1",
                "--untracked-files=all",
            )
            if status:
                problems.error(f"{label} must be clean before freezing")
            revision = item.get("revision")
            if revision != "clean-head" and commit != revision:
                problems.error(f"{label} HEAD does not match declared revision")
            index = git(root, "ls-files", "--stage")
            if any(line.startswith("160000 ") for line in index.splitlines()):
                problems.error(
                    f"{label} contains Git links; declare each assurance-relevant repository explicitly"
                )
            states[ident] = RepositoryState(
                id=ident,
                role=str(item.get("role", "")),
                root=root,
                commit=commit,
                tree=tree,
            )
        except AssuranceError as exc:
            problems.error(str(exc))
    return states


def capture_repositories(project_root: Path, problems: Problems) -> dict[str, RepositoryState]:
    """Capture repository object IDs from the working candidate's bootstrap manifest."""

    project_root = project_root.resolve()
    baseline = project_root / "assurance" / "baseline.toml"
    try:
        doc = tomllib.loads(baseline.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        problems.error(f"cannot read bootstrap baseline: {exc}")
        return {}
    values = doc.get("repositories")
    if not isinstance(values, list):
        problems.error("bootstrap baseline.repositories must be an array")
        return {}
    repositories: dict[str, dict[str, Any]] = {}
    roots: dict[str, Path] = {}
    for number, item in enumerate(values, 1):
        label = f"bootstrap repositories[{number}]"
        if not isinstance(item, dict):
            problems.error(f"{label} must be a table")
            continue
        ident = item.get("id")
        role = item.get("role")
        raw_path = item.get("path")
        revision = item.get("revision")
        if not all(isinstance(value, str) and value for value in (ident, role, raw_path, revision)):
            problems.error(f"{label} fields must be non-empty text")
            continue
        if ident in repositories:
            problems.error(f"duplicate bootstrap repository id: {ident}")
            continue
        root = (project_root / raw_path).resolve()
        if role == "proof" and root != project_root:
            problems.error("bootstrap proof repository must be the project root")
        repositories[ident] = item
        roots[ident] = root
    return _inspect_repositories(repositories, roots, problems)


def validate_snapshot_binding(project: object, states: dict[str, RepositoryState]) -> Problems:
    """Check that the baseline parsed from the snapshot describes the captured objects."""

    problems = Problems()
    repositories = getattr(project, "repositories")
    if set(repositories) != set(states):
        problems.error("snapshot repository set differs from bootstrap capture")
        return problems
    for ident, state in states.items():
        item = repositories[ident]
        if item.get("role") != state.role:
            problems.error(f"snapshot repository role changed during capture: {ident}")
        revision = item.get("revision")
        if state.role == "proof":
            if revision != "clean-head":
                problems.error("snapshot proof repository must use clean-head")
        elif revision != state.commit:
            problems.error(f"snapshot repository revision changed during capture: {ident}")
    return problems


def validate_snapshot_inputs(project: object, states: dict[str, RepositoryState]) -> Problems:
    """All normative inputs must be regular blobs from a captured repository."""

    problems = Problems()
    roots = getattr(project, "repository_roots")
    for path in sorted(getattr(project, "input_paths")):
        repository = project.repository_for(path)
        if not repository or repository not in states:
            problems.error(f"declared input belongs to no captured repository: {path}")
            continue
        try:
            relative = path.resolve().relative_to(roots[repository].resolve()).as_posix()
        except (OSError, RuntimeError, ValueError):
            problems.error(f"declared input escapes repository {repository}: {path}")
            continue
        if not path.is_file() or path.is_symlink():
            problems.error(f"declared input is not a regular snapshot file: {repository}:{relative}")
    return problems


def _safe_path(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts:
        raise AssuranceError(f"unsafe path in Git tree: {name}")
    return path


def _safe_symlink(path: PurePosixPath, target_value: str) -> None:
    target = PurePosixPath(target_value)
    if target.is_absolute():
        raise AssuranceError(f"absolute symlink is not accepted: {path}")
    resolved = path.parent.joinpath(target)
    depth = 0
    for part in resolved.parts:
        depth = depth - 1 if part == ".." else depth + (0 if part == "." else 1)
        if depth < 0:
            raise AssuranceError(f"escaping symlink is not accepted: {path}")


def _tree_entries(state: RepositoryState) -> list[tuple[str, str, str]]:
    process = subprocess.run(
        ["git", "-C", str(state.root), "ls-tree", "-r", "-z", "--full-tree", state.commit],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C.UTF-8"},
    )
    if process.returncode != 0:
        raise AssuranceError(
            f"git ls-tree failed for {state.id}: {process.stderr.decode(errors='replace').strip()}"
        )
    entries: list[tuple[str, str, str]] = []
    for raw in process.stdout.split(b"\0"):
        if not raw:
            continue
        try:
            header, raw_name = raw.split(b"\t", 1)
            mode, kind, object_id = header.decode("ascii").split(" ", 2)
            name = raw_name.decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise AssuranceError(f"unsupported path or entry in Git tree {state.id}") from exc
        _safe_path(name)
        if kind != "blob" or mode not in {"100644", "100755", "120000"}:
            raise AssuranceError(f"unsupported Git tree entry in {state.id}: {mode} {kind} {name}")
        entries.append((mode, object_id, name))
    return entries


def _read_blobs(state: RepositoryState, object_ids: list[str]) -> list[bytes]:
    process = subprocess.Popen(
        ["git", "-C", str(state.root), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C.UTF-8"},
    )
    assert process.stdin is not None and process.stdout is not None
    result: list[bytes] = []
    try:
        for object_id in object_ids:
            process.stdin.write(object_id.encode("ascii") + b"\n")
            process.stdin.flush()
            header = process.stdout.readline().decode("ascii", errors="strict").strip()
            parts = header.split(" ")
            if len(parts) != 3 or parts[0] != object_id or parts[1] != "blob":
                raise AssuranceError(f"unexpected git cat-file response for {state.id}: {header}")
            size = int(parts[2])
            content = process.stdout.read(size)
            if len(content) != size or process.stdout.read(1) != b"\n":
                raise AssuranceError(f"truncated git blob for {state.id}: {object_id}")
            result.append(content)
        process.stdin.close()
        stderr = process.stderr.read().decode("utf-8", errors="replace") if process.stderr else ""
        returncode = process.wait()
        if returncode != 0:
            raise AssuranceError(f"git cat-file failed for {state.id}: {stderr.strip()}")
        return result
    except Exception:
        process.kill()
        process.wait()
        raise
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None and not stream.closed:
                stream.close()


def materialize_repository(state: RepositoryState, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    entries = _tree_entries(state)
    contents = _read_blobs(state, [object_id for _, object_id, _ in entries])
    for (mode, _, name), content in zip(entries, contents, strict=True):
        relative = _safe_path(name)
        path = destination.joinpath(*relative.parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        if mode == "120000":
            try:
                target = content.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise AssuranceError(f"non-UTF-8 symlink target in {state.id}: {name}") from exc
            _safe_symlink(relative, target)
            path.symlink_to(target)
        else:
            path.write_bytes(content)
            path.chmod(0o755 if mode == "100755" else 0o644)


def materialize_all(
    states: dict[str, RepositoryState], destination: Path
) -> dict[str, Path]:
    destination.mkdir(parents=True, exist_ok=False)
    paths: dict[str, Path] = {}
    for ident in sorted(states):
        path = destination / ident
        materialize_repository(states[ident], path)
        paths[ident] = path
    return paths
