"""Resolve a source project into an immutable validation contract."""

from __future__ import annotations

from typing import Any

from . import VERSION
from .canonical import canonical_sha256, file_sha256
from .errors import Problems
from .package import trusted_core_files, verify_trusted_core
from .repository import RepositoryState


def framework_identity() -> dict[str, Any]:
    trusted_files = {
        path.name: file_sha256(path)
        for path in trusted_core_files()
    }
    return {
        "release": VERSION,
        "schema_version": 1,
        "trusted_core_sha256": canonical_sha256(trusted_files),
    }


def freeze(
    project: object,
    states: dict[str, RepositoryState],
    trust_policies: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], Problems]:
    problems = Problems()
    problems.extend(getattr(project, "problems"))
    for error in verify_trusted_core():
        problems.error(f"framework trusted-core integrity: {error}")
    for job_id in project.active_jobs():
        job = project.jobs.get(job_id, {})
        adapter = job.get("adapter")
        if adapter not in trust_policies:
            problems.error(f"active job {job_id} has no external trust policy for {adapter}")
    inputs: dict[str, str] = {}
    for path in sorted(project.input_paths):
        if path.is_file():
            inputs[project.ref_for_path(path)] = file_sha256(path)
    jobs = []
    for job_id in project.active_jobs():
        job = project.jobs[job_id]
        adapter = str(job.get("adapter", ""))
        jobs.append(
            {
                "id": job_id,
                "adapter": adapter,
                "session_root": job.get("session_root"),
                "session": job.get("session"),
                "timeout_seconds": job.get("timeout_seconds"),
                "memory_mb": job.get("memory_mb"),
                "anchors": project.anchors_for_job(job_id),
                "trust": {
                    key: value
                    for key, value in trust_policies.get(adapter, {}).items()
                    if key != "toolchain_root"
                },
            }
        )
    governed = project.governed_projection()
    governed["content_sha256"] = canonical_sha256(governed)
    requirements_model = project.contract_requirements()
    modules = []
    for ident in sorted(project.modules):
        source = project.modules[ident]
        modules.append(
            {
                "id": ident,
                "theories": [
                    {
                        "name": name,
                        "ref": project.theories[name]["ref"],
                        "sha256": file_sha256(project.theories[name]["path"]),
                        "imports": project.theories[name]["imports"],
                    }
                    for name in sorted(project.theories)
                    if project.theories[name]["module"] == ident
                ],
                "public": sorted(source.get("public", [])),
                "dependencies": sorted(source.get("dependencies", [])),
            }
        )
    contract: dict[str, Any] = {
        "schema_version": 1,
        "framework": framework_identity(),
        "baseline_id": project.baseline.get("id"),
        "profile": project.baseline.get("profile"),
        "repositories": [states[ident].as_contract() for ident in sorted(states)],
        "inputs": inputs,
        "governed_boundary": governed,
        "requirements": requirements_model,
        "modules": modules,
        "claims": project.contract_claims(),
        "jobs": jobs,
        "change": project.baseline.get("change"),
        "isolation": {
            "runner": "process.v1",
            "network": "external-runtime",
            "filesystem": "external-runtime",
            "source_mode": "git-tree-blobs-rechecked",
            "environment": "adapter-constructed",
            "cache": "ephemeral",
        },
    }
    contract["content_sha256"] = canonical_sha256(contract)
    return contract, problems
