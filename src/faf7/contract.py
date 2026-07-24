"""Pure validation of immutable contract objects."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .canonical import canonical_sha256
from .errors import Problems
from .schema import GIT_REVISION, ID, ISABELLE_NAME, MODULE_ID, SHA256


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _valid_ref(value: Any, repositories: set[str]) -> bool:
    if not isinstance(value, str) or value.count(":") != 1 or "\\" in value:
        return False
    repository, relative = value.split(":", 1)
    path = Path(relative)
    return (
        repository in repositories
        and bool(relative)
        and not path.is_absolute()
        and "." not in path.parts
        and ".." not in path.parts
    )


def _valid_import(value: Any) -> bool:
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or value.startswith("/")
        or "//" in value
    ):
        return False
    parts = value.split("/")
    return all(part not in {".", ".."} and ISABELLE_NAME.fullmatch(part) for part in parts)


def _local_import_candidates(imported: str, names: set[str]) -> list[str]:
    if imported in names:
        return [imported]
    if "/" not in imported:
        return []
    leaf = imported.rsplit("/", 1)[-1]
    return sorted(
        name
        for name in names
        if name == leaf
    )


def _expected_anchors(claims: dict[str, dict[str, Any]]) -> dict[str, list[dict[str, str]]]:
    result: dict[str, list[dict[str, str]]] = {}
    for claim_id in sorted(claims):
        claim = claims[claim_id]
        evidence = claim.get("evidence")
        if isinstance(evidence, str):
            field = "proof" if claim.get("outcome") == "proved" else "refutation"
            anchor = claim.get(field)
            if isinstance(anchor, dict):
                result.setdefault(evidence, []).append(
                    {
                        "id": f"{claim_id}:{field}",
                        "claim": claim_id,
                        "role": field,
                        "theory": str(anchor.get("theory", "")),
                        "theorem": str(anchor.get("theorem", "")),
                    }
                )
        supporting = claim.get("supporting_evidence")
        established = claim.get("established", [])
        if isinstance(supporting, str) and isinstance(established, list):
            for number, anchor in enumerate(established, 1):
                if isinstance(anchor, dict):
                    result.setdefault(supporting, []).append(
                        {
                            "id": f"{claim_id}:established:{number}",
                            "claim": claim_id,
                            "role": "established",
                            "theory": str(anchor.get("theory", "")),
                            "theorem": str(anchor.get("theorem", "")),
                        }
                    )
    return result


def verify_contract(
    contract: Any, expected_framework: dict[str, Any] | None = None
) -> Problems:
    """Pure post-load validation for a serialized contract."""

    problems = Problems()
    if not isinstance(contract, dict):
        problems.error("contract must be a JSON object")
        return problems
    required = {
        "schema_version",
        "framework",
        "baseline_id",
        "profile",
        "repositories",
        "inputs",
        "governed_boundary",
        "requirements",
        "modules",
        "claims",
        "jobs",
        "change",
        "isolation",
        "content_sha256",
    }
    if set(contract) != required:
        problems.error("contract fields do not match schema")
    if contract.get("schema_version") != 1:
        problems.error("contract.schema_version must be 1")
    content = {key: value for key, value in contract.items() if key != "content_sha256"}
    try:
        if contract.get("content_sha256") != canonical_sha256(content):
            problems.error("contract content hash is invalid")
    except (TypeError, ValueError):
        problems.error("contract contains a value outside canonical JSON")
        return problems
    framework = contract.get("framework")
    if (
        not isinstance(framework, dict)
        or set(framework) != {"release", "schema_version", "trusted_core_sha256"}
        or framework.get("schema_version") != 1
        or not _nonempty(framework.get("release"))
        or not isinstance(framework.get("trusted_core_sha256"), str)
        or not SHA256.fullmatch(framework["trusted_core_sha256"])
    ):
        problems.error("contract framework identity is invalid")
    elif expected_framework is not None and framework != expected_framework:
        problems.error("contract was produced by another trusted core")
    if not isinstance(contract.get("baseline_id"), str) or not ID.fullmatch(contract["baseline_id"]):
        problems.error("contract baseline_id is invalid")
    if not isinstance(contract.get("profile"), str) or not ID.fullmatch(contract["profile"]):
        problems.error("contract profile is invalid")
    repositories = contract.get("repositories")
    repository_ids: set[str] = set()
    repository_roles: dict[str, str] = {}
    proof_repositories = 0
    if not isinstance(repositories, list):
        problems.error("contract.repositories must be an array")
        repositories = []
    for repository in repositories:
        if not isinstance(repository, dict) or set(repository) != {"id", "role", "commit", "tree"}:
            problems.error("contract repository fields do not match schema")
            continue
        ident = repository.get("id")
        if not isinstance(ident, str) or not MODULE_ID.fullmatch(ident) or ident in repository_ids:
            problems.error(f"contract repository id is invalid or duplicate: {ident}")
        repository_ids.add(str(ident))
        role = repository.get("role")
        if not isinstance(role, str) or role not in {"proof", "implementation", "support"}:
            problems.error(f"contract repository role is invalid: {ident}")
        elif isinstance(ident, str):
            repository_roles[ident] = role
        proof_repositories += role == "proof"
        for key in ("commit", "tree"):
            value = repository.get(key)
            if not isinstance(value, str) or not GIT_REVISION.fullmatch(value):
                problems.error(f"contract repository {ident}.{key} is invalid")
    if proof_repositories != 1:
        problems.error("contract must contain exactly one proof repository")
    inputs = contract.get("inputs")
    if not isinstance(inputs, dict):
        problems.error("contract.inputs must be a table")
        inputs = {}
    for ref, digest in inputs.items():
        if (
            not _valid_ref(ref, repository_ids)
            or not isinstance(digest, str)
            or not SHA256.fullmatch(digest)
        ):
            problems.error(f"contract input is invalid: {ref}")
    governed = contract.get("governed_boundary")
    if not isinstance(governed, dict) or "content_sha256" not in governed:
        problems.error("contract governed boundary is invalid")
    else:
        governed_body = {key: value for key, value in governed.items() if key != "content_sha256"}
        if governed.get("content_sha256") != canonical_sha256(governed_body):
            problems.error("contract governed boundary hash is invalid")
    model = contract.get("requirements")
    if not isinstance(model, dict) or set(model) != {"profiles", "subjects", "requirements"}:
        problems.error("contract requirements model is invalid")
        model = {"profiles": [], "subjects": [], "requirements": []}
    profile_values = model.get("profiles", [])
    subject_values = model.get("subjects", [])
    requirement_values = model.get("requirements", [])
    if not isinstance(profile_values, list):
        problems.error("contract requirements.profiles must be an array")
        profile_values = []
    if not isinstance(subject_values, list):
        problems.error("contract requirements.subjects must be an array")
        subject_values = []
    if not isinstance(requirement_values, list):
        problems.error("contract requirements.requirements must be an array")
        requirement_values = []
    profiles = {
        item["id"]: item
        for item in profile_values
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    subjects = {
        item["id"]: item
        for item in subject_values
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    requirements = {
        item["id"]: item
        for item in requirement_values
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    if (
        len(profiles) != len(profile_values)
        or len(subjects) != len(subject_values)
        or len(requirements) != len(requirement_values)
    ):
        problems.error("contract requirements model has duplicate or malformed entries")
    for ident, profile in profiles.items():
        if (
            not isinstance(ident, str)
            or not ID.fullmatch(ident)
            or set(profile) != {"id", "source"}
            or not _valid_ref(profile.get("source"), repository_ids)
            or profile.get("source") not in inputs
        ):
            problems.error(f"contract profile is invalid: {ident}")
    for ident, subject in subjects.items():
        bound_repositories = subject.get("repositories")
        if (
            not isinstance(ident, str)
            or not ID.fullmatch(ident)
            or set(subject) != {"id", "source", "repositories"}
            or not _valid_ref(subject.get("source"), repository_ids)
            or subject.get("source") not in inputs
            or not isinstance(bound_repositories, list)
            or any(not isinstance(value, str) for value in bound_repositories)
            or len(bound_repositories) != len(set(bound_repositories))
            or any(repository_roles.get(value) != "implementation" for value in bound_repositories)
        ):
            problems.error(f"contract subject is invalid: {ident}")
    for ident, requirement in requirements.items():
        level = requirement.get("level")
        expected_fields = {
            "original": {"id", "level", "source"},
            "project": {"id", "level", "source", "parents", "profile", "subject"},
            "formal": {
                "id", "level", "source", "parents", "profile", "subject", "target"
            },
        }.get(level) if isinstance(level, str) else None
        if (
            not isinstance(ident, str)
            or not ID.fullmatch(ident)
            or expected_fields is None
            or set(requirement) != expected_fields
            or not _valid_ref(requirement.get("source"), repository_ids)
            or requirement.get("source") not in inputs
        ):
            problems.error(f"contract requirement is invalid: {ident}")
            continue
        if level == "project":
            parent_ids = requirement.get("parents")
            string_parents = _strings(parent_ids)
            profile_id = requirement.get("profile")
            subject_id = requirement.get("subject")
            if (
                not isinstance(parent_ids, list)
                or not parent_ids
                or len(string_parents) != len(parent_ids)
                or any(
                    requirements.get(parent_id, {}).get("level") != "original"
                    for parent_id in string_parents
                )
                or len(string_parents) != len(set(string_parents))
            ):
                problems.error(f"contract project requirement {ident} has invalid parents")
            if (
                not isinstance(profile_id, str)
                or profile_id not in profiles
                or not isinstance(subject_id, str)
                or subject_id not in subjects
            ):
                problems.error(f"contract project requirement {ident} has invalid scope")
        elif level == "formal":
            parent_ids = requirement.get("parents")
            string_parents = _strings(parent_ids)
            parents = [requirements.get(parent_id, {}) for parent_id in string_parents]
            if (
                not isinstance(parent_ids, list)
                or not parent_ids
                or len(string_parents) != len(parent_ids)
                or any(
                    requirements.get(parent_id, {}).get("level") != "project"
                    for parent_id in string_parents
                )
                or len(string_parents) != len(set(string_parents))
            ):
                problems.error(f"contract formal requirement {ident} has invalid parents")
            for key in ("profile", "subject"):
                if any(requirement.get(key) != parent.get(key) for parent in parents):
                    problems.error(f"contract formal requirement {ident} has {key} mismatch")
            target = requirement.get("target")
            if not isinstance(target, str) or target not in {"formal", "c"}:
                problems.error(f"contract formal requirement {ident} has invalid target")
            if (
                target == "c"
                and not subjects.get(str(requirement.get("subject")), {}).get("repositories")
            ):
                problems.error(f"contract C requirement {ident} has no implementation repository")
    active_profile = contract.get("profile")
    if not isinstance(active_profile, str) or active_profile not in profiles:
        problems.error("contract active profile does not exist")
    if set(profiles) != ({active_profile} if isinstance(active_profile, str) else set()):
        problems.error("contract requirements must contain only the active profile")
    formal_ids = {
        ident
        for ident, requirement in requirements.items()
        if requirement.get("level") == "formal"
    }
    project_ids = {
        str(parent)
        for ident in formal_ids
        for parent in _strings(requirements[ident].get("parents"))
    }
    original_ids = {
        str(parent)
        for ident in project_ids
        if ident in requirements
        for parent in _strings(requirements[ident].get("parents"))
    }
    if set(requirements) != formal_ids | project_ids | original_ids:
        problems.error("contract requirements are not the exact active lineage closure")
    expected_subject_ids = {
        str(requirements[ident].get("subject"))
        for ident in formal_ids
        if isinstance(requirements[ident].get("subject"), str)
    }
    if set(subjects) != expected_subject_ids:
        problems.error("contract subjects are not the exact active subject closure")
    modules_value = contract.get("modules")
    modules: dict[str, dict[str, Any]] = {}
    theories: dict[str, tuple[str, dict[str, Any]]] = {}
    if not isinstance(modules_value, list):
        problems.error("contract.modules must be an array")
        modules_value = []
    for module in modules_value:
        if not isinstance(module, dict) or set(module) != {"id", "theories", "public", "dependencies"}:
            problems.error("contract module fields do not match schema")
            continue
        ident = module.get("id")
        if not isinstance(ident, str) or not MODULE_ID.fullmatch(ident) or ident in modules:
            problems.error(f"contract module id is invalid or duplicate: {ident}")
            continue
        modules[ident] = module
        theory_values = module.get("theories")
        if not isinstance(theory_values, list) or not theory_values:
            problems.error(f"contract module {ident} has no theories")
            continue
        for theory in theory_values:
            if not isinstance(theory, dict) or set(theory) != {"name", "ref", "sha256", "imports"}:
                problems.error(f"contract module {ident} theory fields do not match schema")
                continue
            name = theory.get("name")
            ref = theory.get("ref")
            imports = theory.get("imports")
            if (
                not isinstance(name, str)
                or not ISABELLE_NAME.fullmatch(name)
                or name in theories
            ):
                problems.error(f"contract theory is invalid or multiply owned: {name}")
            else:
                theories[name] = (ident, theory)
            if (
                not _valid_ref(ref, repository_ids)
                or not isinstance(theory.get("sha256"), str)
                or not SHA256.fullmatch(theory["sha256"])
                or inputs.get(ref) != theory.get("sha256")
            ):
                problems.error(f"contract theory is not bound to an input: {name}")
            if (
                not isinstance(imports, list)
                or any(not _valid_import(value) for value in imports)
                or len(imports) != len(set(imports))
            ):
                problems.error(f"contract theory imports are invalid: {name}")
        public = module.get("public")
        owned_names = {
            item.get("name")
            for item in theory_values
            if isinstance(item, dict) and isinstance(item.get("name"), str)
        }
        if (
            not isinstance(public, list)
            or any(not isinstance(value, str) for value in public)
            or len(public) != len(set(public))
            or not set(public).issubset(owned_names)
        ):
            problems.error(f"contract module {ident} public theories are invalid")
    for ident, module in modules.items():
        dependencies = module.get("dependencies")
        if (
            not isinstance(dependencies, list)
            or any(not isinstance(value, str) or value not in modules or value == ident for value in dependencies)
            or len(dependencies) != len(set(dependencies))
        ):
            problems.error(f"contract module {ident} dependencies are invalid")
        dependency_values = dependencies if isinstance(dependencies, list) else []
        theory_values = module.get("theories", [])
        if not isinstance(theory_values, list):
            theory_values = []
        for theory in theory_values:
            imports = theory.get("imports", []) if isinstance(theory, dict) else []
            if not isinstance(imports, list):
                continue
            for imported in imports:
                if not isinstance(imported, str):
                    continue
                candidates = _local_import_candidates(imported, set(theories))
                if len(candidates) > 1:
                    problems.error(
                        f"contract theory {theory.get('name')} has ambiguous local import"
                    )
                    continue
                if not candidates:
                    continue
                imported_name = candidates[0]
                provider = theories[imported_name][0]
                if provider != ident and provider not in dependency_values:
                    problems.error(f"contract theory {theory.get('name')} has undeclared module dependency")
                provider_public = modules[provider].get("public", [])
                if not isinstance(provider_public, list):
                    provider_public = []
                if provider != ident and imported_name not in provider_public:
                    problems.error(f"contract theory {theory.get('name')} imports a private theory")
    visiting: set[str] = set()
    visited: set[str] = set()
    def visit(module_id: str) -> None:
        if module_id in visiting:
            problems.error("contract module graph contains a cycle")
            return
        if module_id in visited:
            return
        visiting.add(module_id)
        dependencies = modules[module_id].get("dependencies", [])
        if not isinstance(dependencies, list):
            dependencies = []
        for dependency in dependencies:
            if isinstance(dependency, str) and dependency in modules:
                visit(dependency)
        visiting.remove(module_id)
        visited.add(module_id)
    for module_id in modules:
        visit(module_id)
    jobs_value = contract.get("jobs")
    jobs: dict[str, dict[str, Any]] = {}
    if not isinstance(jobs_value, list):
        problems.error("contract.jobs must be an array")
        jobs_value = []
    for job in jobs_value:
        if not isinstance(job, dict) or set(job) != {
            "id", "adapter", "session_root", "session", "timeout_seconds", "memory_mb", "anchors", "trust"
        }:
            problems.error("contract job fields do not match schema")
            continue
        ident = job.get("id")
        if not isinstance(ident, str) or not ID.fullmatch(ident) or ident in jobs:
            problems.error(f"contract job id is invalid or duplicate: {ident}")
            continue
        jobs[ident] = job
        if job.get("adapter") != "isabelle.v1":
            problems.error("contract contains an adapter without a built-in evidence implementation")
        if not _valid_ref(job.get("session_root"), repository_ids):
            problems.error(f"contract job {ident} session_root is invalid")
        if (
            not isinstance(job.get("session"), str)
            or not ISABELLE_NAME.fullmatch(job["session"])
        ):
            problems.error(f"contract job {ident} session is invalid")
        timeout = job.get("timeout_seconds")
        memory = job.get("memory_mb")
        if type(timeout) is not int or not 1 <= timeout <= 86400:
            problems.error(f"contract job {ident} timeout is invalid")
        if type(memory) is not int or not 512 <= memory <= 131072:
            problems.error(f"contract job {ident} memory envelope is invalid")
        anchors = job.get("anchors")
        if not isinstance(anchors, list):
            problems.error(f"contract job {ident} anchors must be an array")
        trust = job.get("trust")
        trust_fields = {
            "schema_version", "id", "adapter", "toolchain_version", "toolchain_sha256",
            "runtime_id", "runner_version", "runner_sha256", "policy_sha256"
        }
        if (
            not isinstance(trust, dict)
            or set(trust) != trust_fields
            or trust.get("schema_version") != 1
            or trust.get("adapter") != job.get("adapter")
            or not _nonempty(trust.get("id"))
            or not _nonempty(trust.get("toolchain_version"))
            or not _nonempty(trust.get("runtime_id"))
            or not _nonempty(trust.get("runner_version"))
            or not isinstance(trust.get("toolchain_sha256"), str)
            or not SHA256.fullmatch(trust["toolchain_sha256"])
            or not isinstance(trust.get("runner_sha256"), str)
            or not SHA256.fullmatch(trust["runner_sha256"])
        ):
            problems.error(f"contract job {ident} trust policy is invalid")
        elif trust.get("policy_sha256") != canonical_sha256(
            {
                key: trust.get(key)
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
        ):
            problems.error(f"contract job {ident} trust policy hash is invalid")
    claims_value = contract.get("claims")
    claims: dict[str, dict[str, Any]] = {}
    if not isinstance(claims_value, list):
        problems.error("contract.claims must be an array")
        claims_value = []
    def anchor_valid(anchor: Any) -> bool:
        expected = {"theory", "theorem"}
        if not isinstance(anchor, dict) or set(anchor) != expected:
            return False
        theory = anchor.get("theory")
        theorem = anchor.get("theorem")
        if (
            not isinstance(theory, str)
            or theory not in theories
            or not isinstance(theorem, str)
            or not ISABELLE_NAME.fullmatch(theorem)
        ):
            return False
        return True

    common_claim_fields = {
        "id", "module", "requirement", "profile", "subject", "target", "outcome", "summary"
    }
    for claim in claims_value:
        if not isinstance(claim, dict):
            problems.error("contract claim must be a table")
            continue
        ident = claim.get("id")
        if not isinstance(ident, str) or not ID.fullmatch(ident) or ident in claims:
            problems.error(f"contract claim id is invalid or duplicate: {ident}")
            continue
        claims[ident] = claim
        if not _nonempty(claim.get("summary")):
            problems.error(f"contract claim {ident} has no summary")
        requirement_id = claim.get("requirement")
        requirement = (
            requirements.get(requirement_id, {})
            if isinstance(requirement_id, str)
            else {}
        )
        if requirement.get("level") != "formal":
            problems.error(f"contract claim {ident} does not reference a formal requirement")
        for key in ("profile", "subject", "target"):
            if claim.get(key) != requirement.get(key):
                problems.error(f"contract claim {ident}.{key} mismatches requirement")
        module = claim.get("module")
        if not isinstance(module, str) or module not in modules:
            problems.error(f"contract claim {ident} has unknown module")
        outcome = claim.get("outcome")
        if outcome == "proved":
            if set(claim) != common_claim_fields | {"evidence", "proof"}:
                problems.error(f"contract proved claim {ident} fields do not match schema")
            evidence = claim.get("evidence")
            if not isinstance(evidence, str) or evidence not in jobs:
                problems.error(f"contract claim {ident} has no evidence job")
            elif jobs[evidence].get("adapter") != "isabelle.v1":
                problems.error(f"contract claim {ident} has an invalid evidence adapter")
            proof = claim.get("proof")
            if not anchor_valid(proof):
                problems.error(f"contract claim {ident} proof anchor is invalid")
            elif theories[proof["theory"]][0] != module:
                problems.error(f"contract claim {ident} proof belongs to another module")
            if claim.get("target") == "c":
                problems.error(f"contract C claim {ident} cannot be proved without a C adapter")
        elif outcome == "refuted":
            if set(claim) != common_claim_fields | {"evidence", "refutation", "reason"}:
                problems.error(f"contract refuted claim {ident} fields do not match schema")
            evidence = claim.get("evidence")
            if not isinstance(evidence, str) or evidence not in jobs:
                problems.error(f"contract claim {ident} has no evidence job")
            elif jobs[evidence].get("adapter") != "isabelle.v1":
                problems.error(f"contract claim {ident} has an invalid evidence adapter")
            refutation = claim.get("refutation")
            if not anchor_valid(refutation):
                problems.error(f"contract claim {ident} refutation anchor is invalid")
            elif theories[refutation["theory"]][0] != module:
                problems.error(f"contract claim {ident} refutation belongs to another module")
            if not _nonempty(claim.get("reason")):
                problems.error(f"contract refuted claim {ident} has no reason")
            if claim.get("target") == "c":
                problems.error(f"contract C claim {ident} cannot be refuted without a C adapter")
        elif outcome == "blocked":
            allowed = common_claim_fields | {
                "reason",
                "blocker",
                "established",
                "supporting_evidence",
            }
            required = common_claim_fields | {"reason", "blocker"}
            if not required <= set(claim) or not set(claim) <= allowed:
                problems.error(f"contract blocked claim {ident} fields do not match schema")
            if not _nonempty(claim.get("reason")):
                problems.error(f"contract blocked claim {ident} has no reason")
            blocker = claim.get("blocker")
            if not isinstance(blocker, str) or blocker not in {
                "authority", "model", "implementation", "adapter", "tool", "resources"
            }:
                problems.error(f"contract blocked claim {ident} has invalid blocker")
            established = claim.get("established", [])
            if not isinstance(established, list) or any(not anchor_valid(value) for value in established):
                problems.error(f"contract blocked claim {ident} established anchors are invalid")
                established = []
            elif any(theories[value["theory"]][0] != module for value in established):
                problems.error(f"contract blocked claim {ident} established fact belongs to another module")
            supporting = claim.get("supporting_evidence")
            if established:
                if (
                    not isinstance(supporting, str)
                    or supporting not in jobs
                    or jobs[supporting].get("adapter") != "isabelle.v1"
                ):
                    problems.error(f"contract blocked claim {ident} lacks supporting Isabelle job")
            elif supporting is not None:
                problems.error(f"contract blocked claim {ident} has supporting job without anchors")
        else:
            problems.error(f"contract claim {ident} has invalid outcome")
    for ident, requirement in requirements.items():
        if requirement.get("level") == "formal":
            count = sum(claim.get("requirement") == ident for claim in claims.values())
            if count != 1:
                problems.error(f"contract active requirement {ident} does not have one claim")
    expected_jobs = {
        value
        for claim in claims.values()
        for value in (claim.get("evidence"), claim.get("supporting_evidence"))
        if isinstance(value, str)
    }
    if set(jobs) != expected_jobs:
        problems.error("contract jobs do not exactly match claim evidence")
    anchors_by_job = _expected_anchors(claims)
    for job_id, job in jobs.items():
        actual = job.get("anchors")
        if not isinstance(actual, list):
            continue
        if (
            any(
                not isinstance(anchor, dict)
                or set(anchor) != {"id", "claim", "role", "theory", "theorem"}
                for anchor in actual
            )
            or sorted(actual, key=lambda item: str(item.get("id", "")))
            != sorted(anchors_by_job.get(job_id, []), key=lambda item: item["id"])
        ):
            problems.error(f"contract job {job_id} anchors are not derived from claims")
    change = contract.get("change")
    if not isinstance(change, dict) or set(change) != {
        "summary", "parent", "requirements", "implementations"
    }:
        problems.error("contract change fields do not match schema")
        change = {"requirements": [], "implementations": []}
    if not _nonempty(change.get("summary")):
        problems.error("contract change summary is invalid")
    parent = change.get("parent")
    if parent != "initial" and (
        not isinstance(parent, str) or not SHA256.fullmatch(parent)
    ):
        problems.error("contract change parent is invalid")
    decisions = change.get("requirements")
    if not isinstance(decisions, list):
        problems.error("contract change requirements must be an array")
        decisions = []
    decision_ids: set[str] = set()
    for decision in decisions:
        if not isinstance(decision, dict) or set(decision) != {"id", "decision", "reason"}:
            problems.error("contract requirement decision fields do not match schema")
            continue
        ident = decision.get("id")
        ref = decision.get("decision")
        if not isinstance(ident, str) or not ID.fullmatch(ident) or ident in decision_ids:
            problems.error(f"contract requirement decision id is invalid or duplicate: {ident}")
        decision_ids.add(str(ident))
        if not _valid_ref(ref, repository_ids) or ref not in inputs:
            problems.error(f"contract requirement decision artifact is invalid: {ident}")
        if not _nonempty(decision.get("reason")):
            problems.error(f"contract requirement decision reason is invalid: {ident}")
    implementation_changes = change.get("implementations")
    if not isinstance(implementation_changes, list):
        problems.error("contract change implementations must be an array")
        implementation_changes = []
    implementation_ids: set[str] = set()
    for implementation in implementation_changes:
        if (
            not isinstance(implementation, dict)
            or not {"repository", "reason"} <= set(implementation)
            or not set(implementation) <= {"repository", "reason", "diagnostic"}
        ):
            problems.error("contract implementation change fields do not match schema")
            continue
        repository = implementation.get("repository")
        if (
            not isinstance(repository, str)
            or repository_roles.get(repository) != "implementation"
            or repository in implementation_ids
        ):
            problems.error(
                f"contract implementation change repository is invalid or duplicate: {repository}"
            )
        implementation_ids.add(str(repository))
        if not _nonempty(implementation.get("reason")):
            problems.error(f"contract implementation change reason is invalid: {repository}")
        diagnostic = implementation.get("diagnostic")
        if diagnostic is not None and (
            not isinstance(diagnostic, str) or not SHA256.fullmatch(diagnostic)
        ):
            problems.error(f"contract implementation diagnostic is invalid: {repository}")
    if parent == "initial" and (decisions or implementation_changes):
        problems.error("contract initial change must not contain transition records")
    expected_governed_files: dict[str, str] = {}
    protected_refs = [item.get("source") for item in profiles.values()] + [
        item.get("source") for item in subjects.values()
    ] + [
        item.get("source")
        for item in requirements.values()
        if item.get("level") == "original"
    ]
    for ref in protected_refs:
        if isinstance(ref, str) and isinstance(inputs.get(ref), str):
            expected_governed_files[ref] = inputs[ref]
    obligation_keys: set[tuple[str, str, str, str]] = set()
    for ident in formal_ids:
        formal = requirements[ident]
        for project_id in _strings(formal.get("parents")):
            project = requirements.get(str(project_id), {})
            for original_id in _strings(project.get("parents")):
                original = requirements.get(str(original_id), {})
                if isinstance(original.get("id"), str):
                    obligation_keys.add(
                        (
                            original["id"],
                            str(formal.get("profile")),
                            str(formal.get("subject")),
                            str(formal.get("target")),
                        )
                    )
    expected_governed = {
        "schema_version": 1,
        "profile": contract.get("profile"),
        "subjects": [
            {
                "id": ident,
                "repositories": sorted(
                    value
                    for value in subjects[ident].get("repositories", [])
                    if isinstance(value, str)
                ),
            }
            for ident in sorted(subjects, key=str)
            if isinstance(subjects[ident].get("repositories"), list)
        ],
        "obligations": [
            {
                "original": original,
                "profile": profile,
                "subject": subject,
                "target": target,
            }
            for original, profile, subject, target in sorted(obligation_keys)
        ],
        "files": expected_governed_files,
    }
    expected_governed["content_sha256"] = canonical_sha256(expected_governed)
    if governed != expected_governed:
        problems.error("contract governed boundary is not derived from the active governed scope")
    isolation = contract.get("isolation")
    if isolation != {
        "runner": "bubblewrap.v1",
        "network": False,
        "source_mode": "git-tree-blobs-read-only",
        "environment": "adapter-constructed",
        "cache": "ephemeral",
    }:
        problems.error("contract isolation policy is invalid")
    return problems
