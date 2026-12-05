"""External workspace bindings, Git state inspection, and streaming snapshot materialization."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .errors import AssuranceError, Problems
from .schema import LOWER_ID, check_schema, load_toml, text, unknown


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
    clean: bool

    def as_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "role": self.role,
            "commit": self.commit,
            "tree": self.tree,
        }


def resolve_repo_ref(ref: str, repo_roots: dict[str, Path]) -> Path:
    repo, rel = ref.split(":", 1)
    if repo not in repo_roots:
        raise AssuranceError(f"unbound repository '{repo}' in reference '{ref}'")
    root = repo_roots[repo].resolve()
    resolved = (root / rel).resolve()
    if not resolved.is_relative_to(root):
        raise AssuranceError(f"path escapes repository '{repo}': {ref}")
    return resolved


def ref_for_resolved(path: Path, repo_roots: dict[str, Path]) -> str | None:
    resolved = path.resolve()
    matches = [
        (ident, root.resolve())
        for ident, root in repo_roots.items()
        if resolved.is_relative_to(root.resolve())
    ]
    if not matches:
        return None
    ident, root = max(matches, key=lambda item: len(item[1].parts))
    return f"{ident}:{resolved.relative_to(root).as_posix()}"


def _proof_root_from_workspace(ws_path: Path, *, fallback_cwd: Path | None = None) -> Path | None:
    probs = Problems()
    doc = load_toml(ws_path, probs, f"workspace {ws_path}")
    if not probs.ok or not isinstance(doc, dict):
        return None
    entries = doc.get("repositories")
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if isinstance(entry, dict) and entry.get("id") == "proof":
            raw_path = entry.get("path")
            if isinstance(raw_path, str) and raw_path.strip():
                return (ws_path.parent / raw_path.strip()).resolve()
    if fallback_cwd is not None and (fallback_cwd / "assurance" / "project.toml").is_file():
        return fallback_cwd.resolve()
    try:
        candidates = [
            child.resolve()
            for child in ws_path.parent.iterdir()
            if child.is_dir() and (child / "assurance" / "project.toml").is_file()
        ]
    except OSError:
        return None
    if len(candidates) == 1:
        return candidates[0]
    return None


def resolve_workspace_and_project_root(
    project_root: Path | None,
    workspace_file: Path | None,
    *,
    cwd: Path | None = None,
) -> tuple[Path, Path | None]:
    """Resolve (project_root, workspace_file) when --project-root or --workspace is omitted."""
    base_cwd = (cwd or Path.cwd()).resolve()
    ws_resolved = workspace_file.resolve() if workspace_file is not None else None
    if project_root is not None:
        return project_root.resolve(), ws_resolved
    if ws_resolved is not None and ws_resolved.is_file():
        inferred = _proof_root_from_workspace(ws_resolved, fallback_cwd=base_cwd)
        if inferred is not None:
            return inferred, ws_resolved
        return base_cwd, ws_resolved
    if (base_cwd / "assurance" / "project.toml").is_file():
        return base_cwd, None
    cwd_ws = base_cwd / "faf-workspace.toml"
    if cwd_ws.is_file():
        inferred = _proof_root_from_workspace(cwd_ws, fallback_cwd=base_cwd)
        if inferred is not None:
            return inferred, cwd_ws
        return base_cwd, cwd_ws
    return base_cwd, None


def parse_repo_bindings(
    project_root: Path,
    cli_repos: list[str],
    workspace_file: Path | None,
    problems: Problems,
) -> dict[str, Path]:
    """Resolve repository ID -> local filesystem root without polluting source manifests."""
    bindings: dict[str, Path] = {"proof": project_root.resolve()}
    if workspace_file is None:
        for candidate_ws in (
            project_root.resolve().parent / "faf-workspace.toml",
            project_root.resolve() / ".git" / "faf-workspace.toml",
        ):
            if candidate_ws.is_file():
                workspace_file = candidate_ws
                break
    if workspace_file is not None:
        ws_path = workspace_file.resolve()
        doc = load_toml(ws_path, problems, f"workspace {ws_path}")
        unknown(doc, {"schema_version", "repositories"}, "workspace", problems)
        if doc:
            check_schema(doc, "workspace", problems)
            entries = doc.get("repositories", [])
            if not isinstance(entries, list):
                problems.error("workspace.repositories must be an array")
                entries = []
            for idx, entry in enumerate(entries, 1):
                label = f"workspace.repositories[{idx}]"
                if not isinstance(entry, dict):
                    problems.error(f"{label} must be a table")
                    continue
                unknown(entry, {"id", "path"}, label, problems)
                ident = text(entry, "id", label, problems)
                raw_path = text(entry, "path", label, problems)
                if ident and not LOWER_ID.fullmatch(ident):
                    problems.error(f"{label}.id is invalid: {ident}")
                if ident and raw_path:
                    resolved = (ws_path.parent / raw_path).resolve()
                    if ident == "proof" and resolved != project_root.resolve():
                        problems.error("workspace proof binding must match --project-root")
                    bindings[ident] = resolved
    for item in cli_repos:
        if "=" not in item:
            problems.error(f"invalid --repo binding (expected id=path): {item}")
            continue
        ident, raw_path = item.split("=", 1)
        ident = ident.strip()
        raw_path = raw_path.strip()
        if not LOWER_ID.fullmatch(ident) or not raw_path:
            problems.error(f"invalid --repo binding: {item}")
            continue
        resolved = Path(raw_path).resolve()
        if ident == "proof" and resolved != project_root.resolve():
            problems.error("--repo proof=... must match --project-root")
            continue
        bindings[ident] = resolved
    return bindings


def inspect_repositories(
    declared_slots: dict[str, dict[str, str | None]],
    bindings: dict[str, Path],
    problems: Problems,
    *,
    require_clean: bool,
    require_all_bound: bool = True,
) -> dict[str, RepositoryState]:
    states: dict[str, RepositoryState] = {}
    extra = sorted(set(bindings) - set(declared_slots))
    if extra:
        problems.error(f"unknown repository bindings supplied: {extra}")
    for ident, slot in sorted(declared_slots.items()):
        if ident not in bindings:
            if require_all_bound:
                problems.error(
                    f"repository '{ident}' ({slot['role']}) has no local path binding "
                    f"(pass --repo {ident}=/path/to/repo or --workspace)"
                )
            continue
        root = bindings[ident]
        label = f"repository {ident}"
        if not root.is_dir():
            problems.error(f"{label} directory does not exist: {root}")
            continue
        if not require_clean and not (root / ".git").exists():
            # Allow uncommitted / non-git scratch directories in non-release checks if needed,
            # unless a revision is pinned or require_clean is requested.
            pinned = slot.get("revision")
            if pinned:
                problems.error(f"{label} declares revision {pinned} but is not a Git root: {root}")
                continue
            states[ident] = RepositoryState(
                id=ident,
                role=str(slot["role"]),
                root=root.resolve(),
                commit="",
                tree="",
                clean=False,
            )
            continue
        try:
            top = Path(git(root, "rev-parse", "--show-toplevel")).resolve()
            if top != root.resolve():
                problems.error(f"{label} path is not a Git repository root: {root}")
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
            is_clean = not bool(status)
            if require_clean and not is_clean:
                problems.error(f"{label} must have a clean working tree for release")
            pinned = slot.get("revision")
            if pinned and commit != pinned:
                if require_clean:
                    problems.error(f"{label} HEAD ({commit}) does not match pinned revision ({pinned})")
                else:
                    problems.warning(f"{label} HEAD ({commit}) differs from pinned revision ({pinned})")
            index = git(root, "ls-files", "--stage")
            if any(line.startswith("160000 ") for line in index.splitlines()):
                problems.error(
                    f"{label} contains Git submodules; bind each assurance-relevant repository explicitly"
                )
            states[ident] = RepositoryState(
                id=ident,
                role=str(slot["role"]),
                root=root.resolve(),
                commit=commit,
                tree=tree,
                clean=is_clean,
            )
        except AssuranceError as exc:
            problems.error(str(exc))
    return states


def _safe_path(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "." in path.parts:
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


def materialize_repository_streaming(
    state: RepositoryState,
    destination: Path,
) -> None:
    """Stream exact Git blobs directly to disk in O(1) memory, bypassing .gitattributes."""
    destination.mkdir(parents=True, exist_ok=False)
    ls_proc = subprocess.run(
        ["git", "-C", str(state.root), "ls-tree", "-r", "-z", "--full-tree", state.commit],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C.UTF-8"},
    )
    if ls_proc.returncode != 0:
        raise AssuranceError(
            f"git ls-tree failed for {state.id}: {ls_proc.stderr.decode(errors='replace').strip()}"
        )
    entries: list[tuple[str, str, PurePosixPath]] = []
    for raw in ls_proc.stdout.split(b"\0"):
        if not raw:
            continue
        try:
            header, raw_name = raw.split(b"\t", 1)
            mode, kind, object_id = header.decode("ascii").split(" ", 2)
            name = raw_name.decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise AssuranceError(f"unsupported path or entry in Git tree {state.id}") from exc
        rel = _safe_path(name)
        if kind != "blob" or mode not in {"100644", "100755", "120000"}:
            raise AssuranceError(f"unsupported Git tree entry in {state.id}: {mode} {kind} {name}")
        entries.append((mode, object_id, rel))

    cat_proc = subprocess.Popen(
        ["git", "-C", str(state.root), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C.UTF-8"},
    )
    assert cat_proc.stdin is not None and cat_proc.stdout is not None
    try:
        for mode, object_id, rel in entries:
            cat_proc.stdin.write(object_id.encode("ascii") + b"\n")
            cat_proc.stdin.flush()
            header_line = cat_proc.stdout.readline().decode("ascii", errors="strict").strip()
            parts = header_line.split(" ")
            if len(parts) != 3 or parts[0] != object_id or parts[1] != "blob":
                raise AssuranceError(f"unexpected git cat-file response for {state.id}: {header_line}")
            remaining = int(parts[2])
            out_path = destination.joinpath(*rel.parts)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            if mode == "120000":
                data = cat_proc.stdout.read(remaining)
                if len(data) != remaining or cat_proc.stdout.read(1) != b"\n":
                    raise AssuranceError(f"truncated symlink blob in {state.id}: {object_id}")
                try:
                    target = data.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise AssuranceError(f"non-UTF-8 symlink target in {state.id}: {rel}") from exc
                _safe_symlink(rel, target)
                out_path.symlink_to(target)
            else:
                with out_path.open("wb") as handle:
                    while remaining > 0:
                        chunk = cat_proc.stdout.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise AssuranceError(f"truncated blob in {state.id}: {object_id}")
                        handle.write(chunk)
                        remaining -= len(chunk)
                if cat_proc.stdout.read(1) != b"\n":
                    raise AssuranceError(f"malformed cat-file delimiter in {state.id}: {object_id}")
                out_path.chmod(0o755 if mode == "100755" else 0o644)
        cat_proc.stdin.close()
        stderr = cat_proc.stderr.read().decode("utf-8", errors="replace") if cat_proc.stderr else ""
        if cat_proc.wait() != 0:
            raise AssuranceError(f"git cat-file failed for {state.id}: {stderr.strip()}")
    except Exception:
        cat_proc.kill()
        cat_proc.wait()
        raise
    finally:
        for stream in (cat_proc.stdin, cat_proc.stdout, cat_proc.stderr):
            if stream is not None and not stream.closed:
                stream.close()


def materialize_needed_repositories(
    states: dict[str, RepositoryState],
    needed_ids: set[str],
    destination: Path,
) -> dict[str, Path]:
    destination.mkdir(parents=True, exist_ok=False)
    roots: dict[str, Path] = {}
    for ident in sorted(needed_ids):
        state = states[ident]
        target = destination / ident
        materialize_repository_streaming(state, target)
        roots[ident] = target
    return roots
