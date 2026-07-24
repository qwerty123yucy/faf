"""Non-evidence validation of an uncommitted working tree."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .canonical import file_sha256
from .errors import AssuranceError, Problems
from .isabelle_adapter import run_isabelle_validation
from .project import Project


NOTICE = "development validation only; no contract, receipt, or release evidence"


def _source_closure_problems(
    project: Project,
    job: dict[str, Any],
    sources: Any,
) -> Problems:
    problems = Problems()
    if not isinstance(sources, list):
        problems.error("development source closure is not an array")
        return problems
    declared = {
        str(theory["ref"]): file_sha256(theory["path"])
        for theory in project.theories.values()
    }
    source_digests = {
        source.get("ref"): source.get("sha256")
        for source in sources
        if isinstance(source, dict)
        and isinstance(source.get("ref"), str)
        and isinstance(source.get("sha256"), str)
    }
    actual_theories = {
        ref
        for ref in source_digests
        if isinstance(ref, str) and ref.endswith(".thy")
    }
    undeclared = actual_theories - set(declared)
    if undeclared:
        problems.error(
            f"development build used undeclared local theories: {sorted(undeclared)}"
        )
    changed = {
        ref
        for ref in actual_theories & set(declared)
        if source_digests.get(ref) != declared.get(ref)
    }
    if changed:
        problems.error(
            "working theories changed during development validation: "
            f"{sorted(changed)}"
        )

    refs_by_name = {
        name: str(theory["ref"])
        for name, theory in project.theories.items()
    }
    required_names = {
        str(anchor["theory"])
        for anchor in job.get("anchors", [])
        if isinstance(anchor, dict) and isinstance(anchor.get("theory"), str)
    }
    pending = list(required_names)
    while pending:
        name = pending.pop()
        theory = project.theories.get(name, {})
        for imported in theory.get("imports", []):
            if imported in refs_by_name and imported not in required_names:
                required_names.add(imported)
                pending.append(imported)
    required_refs = {refs_by_name[name] for name in required_names if name in refs_by_name}
    missing = required_refs - actual_theories
    if missing:
        problems.error(
            "development source closure omits anchor/import theories: "
            f"{sorted(missing)}"
        )
    return problems


def validate_working_tree(
    project_root: Path,
    trust_policies: dict[str, dict[str, Any]],
    work_root: Path,
) -> tuple[list[dict[str, Any]], Problems]:
    """Run source and Isabelle checks without creating an evidence object."""

    project = Project(project_root)
    problems = Problems()
    problems.extend(project.problems)
    for job_id in project.active_jobs():
        adapter = project.jobs.get(job_id, {}).get("adapter")
        if adapter not in trust_policies:
            problems.error(
                f"active job {job_id} has no development trust policy for {adapter}"
            )
    if not problems.ok:
        return [], problems

    summaries: list[dict[str, Any]] = []
    for job_id in project.active_jobs():
        source_job = project.jobs[job_id]
        adapter = str(source_job.get("adapter", ""))
        job = {
            **source_job,
            "anchors": project.anchors_for_job(job_id),
        }
        if adapter != "isabelle.v1":
            problems.error(f"development adapter is unsupported: {adapter}")
            continue
        try:
            validation = run_isabelle_validation(
                job,
                trust_policies[adapter],
                project.repository_roots,
                work_root / job_id,
                verify_toolchain=False,
            )
        except (AssuranceError, OSError) as exc:
            problems.error(f"development job {job_id}: {exc}")
            continue
        source_problems = _source_closure_problems(
            project,
            job,
            validation.get("sources"),
        )
        problems.extend(source_problems)
        if not source_problems.ok:
            continue
        summaries.append(
            {
                "job": job_id,
                "adapter": adapter,
                "execution": validation.get("execution"),
            }
        )
    return summaries, problems
