"""Capture, materialize, and parse one immutable assurance candidate."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .errors import AssuranceError, Problems
from .project import Project
from .repository import (
    RepositoryState,
    capture_repositories,
    materialize_all,
    validate_snapshot_binding,
    validate_snapshot_inputs,
)


@dataclass(frozen=True)
class Candidate:
    project: Project
    states: dict[str, RepositoryState]
    repositories: dict[str, Path]


def prepare_candidate(project_root: Path, destination: Path) -> tuple[Candidate | None, Problems]:
    """Resolve every authoring input from the same captured Git object set."""

    problems = Problems()
    states = capture_repositories(project_root, problems)
    proof_ids = [ident for ident, state in states.items() if state.role == "proof"]
    if len(proof_ids) != 1:
        problems.error("captured candidate must contain exactly one proof repository")
    if not problems.ok:
        return None, problems
    try:
        repositories = materialize_all(states, destination)
    except (AssuranceError, OSError) as exc:
        problems.error(f"cannot materialize candidate snapshot: {exc}")
        return None, problems
    project = Project(repositories[proof_ids[0]], repository_roots=repositories)
    problems.extend(project.problems)
    problems.extend(validate_snapshot_binding(project, states))
    problems.extend(validate_snapshot_inputs(project, states))
    return Candidate(project, states, repositories), problems
