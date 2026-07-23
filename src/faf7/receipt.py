"""Pure verification of structured adapter receipts."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .canonical import canonical_sha256
from .errors import Problems
from .schema import SHA256


RECEIPT_FIELDS = {
    "schema_version",
    "kind",
    "job",
    "contract_sha256",
    "adapter",
    "toolchain",
    "runner",
    "execution",
    "sources",
    "anchors",
    "artifacts",
    "content_sha256",
}

ANCHOR_FIELDS = {
    "id",
    "claim",
    "role",
    "expected_theory",
    "actual_theory",
    "theorem",
    "qualified_theorem",
    "proposition",
    "proposition_sha256",
    "derivation_sha256",
    "skip_proof",
    "oracles",
    "dependencies",
}


def verify_receipt(receipt: Any, contract: dict[str, Any]) -> Problems:
    problems = Problems()
    if not isinstance(receipt, dict):
        problems.error("receipt must be a JSON object")
        return problems
    if set(receipt) != RECEIPT_FIELDS:
        problems.error("receipt fields do not match schema")
    if receipt.get("schema_version") != 1:
        problems.error("receipt.schema_version must be 1")
    body = {key: value for key, value in receipt.items() if key != "content_sha256"}
    try:
        if receipt.get("content_sha256") != canonical_sha256(body):
            problems.error("receipt content hash is invalid")
    except (TypeError, ValueError):
        problems.error("receipt contains a value outside canonical JSON")
    if receipt.get("contract_sha256") != contract.get("content_sha256"):
        problems.error("receipt is bound to another contract")
    if receipt.get("kind") != "isabelle-proof.v1":
        problems.error("receipt kind is not accepted")
    jobs = {
        item.get("id"): item
        for item in contract.get("jobs", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    receipt_job = receipt.get("job")
    job = jobs.get(receipt_job) if isinstance(receipt_job, str) else None
    if not job:
        problems.error("receipt job is not present in contract")
        return problems
    if receipt.get("adapter") != "isabelle.v1" or job.get("adapter") != "isabelle.v1":
        problems.error("receipt adapter does not match job")
    if receipt.get("toolchain") != job.get("trust"):
        problems.error("receipt toolchain does not match contract trust policy")
    runner = receipt.get("runner")
    trust = job.get("trust") if isinstance(job.get("trust"), dict) else {}
    if (
        not isinstance(runner, dict)
        or set(runner) != {"kind", "version", "sha256"}
        or runner.get("kind") != "bubblewrap.v1"
        or not isinstance(runner.get("version"), str)
        or not runner["version"].strip()
        or not isinstance(runner.get("sha256"), str)
        or not SHA256.fullmatch(runner["sha256"])
        or runner.get("version") != trust.get("runner_version")
        or runner.get("sha256") != trust.get("runner_sha256")
    ):
        problems.error("receipt runner identity is invalid")
    execution = receipt.get("execution")
    if (
        not isinstance(execution, dict)
        or set(execution) != {"status", "build_duration_ms", "audit_duration_ms"}
        or execution.get("status") != "completed"
        or type(execution.get("build_duration_ms")) is not int
        or execution["build_duration_ms"] < 0
        or type(execution.get("audit_duration_ms")) is not int
        or execution["audit_duration_ms"] < 0
    ):
        problems.error("receipt execution did not complete successfully")
    expected_anchors = {
        item.get("id"): item
        for item in job.get("anchors", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    actual_anchors = receipt.get("anchors")
    if not isinstance(actual_anchors, list):
        problems.error("receipt.anchors must be an array")
        actual_anchors = []
    actual_anchor_ids = [
        item.get("id")
        for item in actual_anchors
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    ]
    if (
        len(actual_anchor_ids) != len(actual_anchors)
        or set(actual_anchor_ids) != set(expected_anchors)
        or len(actual_anchor_ids) != len(set(actual_anchor_ids))
    ):
        problems.error("receipt anchors do not exactly cover contract anchors")
    for anchor in actual_anchors:
        if not isinstance(anchor, dict) or set(anchor) != ANCHOR_FIELDS:
            problems.error("receipt anchor fields do not match schema")
            continue
        anchor_id = anchor.get("id")
        expected = expected_anchors.get(anchor_id, {}) if isinstance(anchor_id, str) else {}
        if anchor.get("claim") != expected.get("claim"):
            problems.error(f"receipt anchor claim mismatch: {anchor.get('id')}")
        if anchor.get("role") != expected.get("role"):
            problems.error(f"receipt anchor role mismatch: {anchor.get('id')}")
        if anchor.get("expected_theory") != expected.get("theory"):
            problems.error(f"receipt anchor theory mismatch: {anchor.get('id')}")
        if anchor.get("theorem") != expected.get("theorem"):
            problems.error(f"receipt anchor theorem mismatch: {anchor.get('id')}")
        if anchor.get("qualified_theorem") != (
            f"{expected.get('theory')}.{expected.get('theorem')}"
        ):
            problems.error(f"receipt qualified theorem mismatch: {anchor.get('id')}")
        actual_theory = anchor.get("actual_theory")
        theory = expected.get("theory")
        if not isinstance(actual_theory, str) or not (
            actual_theory == theory or actual_theory.endswith("." + str(theory))
        ):
            problems.error(
                f"receipt anchor was produced by unexpected theory: {anchor.get('id')} "
                f"({actual_theory!r} vs {theory!r})"
            )
        if anchor.get("skip_proof") is not False:
            problems.error(f"receipt anchor depends on skip_proof: {anchor.get('id')}")
        proposition = anchor.get("proposition")
        if not isinstance(proposition, str) or not proposition:
            problems.error(f"receipt anchor has no kernel proposition: {anchor.get('id')}")
        elif anchor.get("proposition_sha256") != hashlib.sha256(
            proposition.encode("utf-8")
        ).hexdigest():
            problems.error(f"receipt proposition hash mismatch: {anchor.get('id')}")
        derivation = anchor.get("derivation_sha256")
        if not isinstance(derivation, str) or not SHA256.fullmatch(derivation):
            problems.error(f"receipt derivation hash is malformed: {anchor.get('id')}")
        oracles = anchor.get("oracles")
        if not isinstance(oracles, list) or any(not isinstance(value, str) for value in oracles):
            problems.error(f"receipt oracle list is malformed: {anchor.get('id')}")
        elif oracles:
            problems.error(f"receipt anchor depends on Isabelle oracles: {anchor.get('id')}")
        dependencies = anchor.get("dependencies")
        if not isinstance(dependencies, list) or any(
            not isinstance(value, str) for value in dependencies
        ):
            problems.error(f"receipt dependency list is malformed: {anchor.get('id')}")
    declared_theories = {
        theory.get("ref"): theory.get("sha256")
        for module in contract.get("modules", [])
        if isinstance(module, dict)
        for theory in module.get("theories", [])
        if isinstance(theory, dict) and isinstance(theory.get("ref"), str)
    }
    declared_theory_refs = set(declared_theories)
    repository_ids = {
        item.get("id")
        for item in contract.get("repositories", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    sources = receipt.get("sources")
    if not isinstance(sources, list):
        problems.error("receipt.sources must be an array")
        sources = []
    source_refs: list[str] = []
    for source in sources:
        if (
            not isinstance(source, dict)
            or set(source) != {"ref", "sha256"}
            or not isinstance(source.get("ref"), str)
            or source["ref"].count(":") != 1
            or source["ref"].split(":", 1)[0] not in repository_ids
            or "\\" in source["ref"]
            or not source["ref"].split(":", 1)[1]
            or Path(source["ref"].split(":", 1)[1]).is_absolute()
            or "." in Path(source["ref"].split(":", 1)[1]).parts
            or ".." in Path(source["ref"].split(":", 1)[1]).parts
            or not isinstance(source.get("sha256"), str)
            or not SHA256.fullmatch(source["sha256"])
        ):
            problems.error("receipt source entry is invalid")
            continue
        source_refs.append(source["ref"])
    if len(source_refs) != len(set(source_refs)):
        problems.error("receipt source closure contains duplicates")
    actual_theory_refs = {ref for ref in source_refs if ref.endswith(".thy")}
    undeclared = actual_theory_refs - declared_theory_refs
    if undeclared:
        problems.error(f"receipt used undeclared local theories: {sorted(undeclared)}")
    source_digests = {
        item.get("ref"): item.get("sha256")
        for item in sources
        if isinstance(item, dict) and isinstance(item.get("ref"), str)
    }
    changed_sources = {
        ref
        for ref in actual_theory_refs & declared_theory_refs
        if source_digests.get(ref) != declared_theories.get(ref)
    }
    if changed_sources:
        problems.error(f"receipt theory hashes differ from contract: {sorted(changed_sources)}")
    theory_refs_by_name = {
        theory.get("name"): theory.get("ref")
        for module in contract.get("modules", [])
        if isinstance(module, dict)
        for theory in module.get("theories", [])
        if isinstance(theory, dict)
    }
    imports_by_name = {
        theory.get("name"): theory.get("imports", [])
        for module in contract.get("modules", [])
        if isinstance(module, dict)
        for theory in module.get("theories", [])
        if isinstance(theory, dict) and isinstance(theory.get("name"), str)
    }
    required_names = {
        anchor.get("theory")
        for anchor in expected_anchors.values()
        if isinstance(anchor.get("theory"), str)
    }
    pending = list(required_names)
    while pending:
        name = pending.pop()
        imports = imports_by_name.get(name, [])
        if not isinstance(imports, list):
            continue
        for imported in imports:
            if isinstance(imported, str) and imported in theory_refs_by_name and imported not in required_names:
                required_names.add(imported)
                pending.append(imported)
    required_refs = {
        theory_refs_by_name[name]
        for name in required_names
        if isinstance(theory_refs_by_name.get(name), str)
    }
    missing_anchor_sources = required_refs - actual_theory_refs
    if missing_anchor_sources:
        problems.error(
            "receipt source closure omits anchor/import theories: "
            f"{sorted(missing_anchor_sources)}"
        )
    artifacts = receipt.get("artifacts")
    if not isinstance(artifacts, list):
        problems.error("receipt.artifacts must be an array")
        artifacts = []
    artifact_paths: list[str] = []
    for artifact in artifacts:
        if (
            not isinstance(artifact, dict)
            or set(artifact) != {"path", "sha256"}
            or not isinstance(artifact.get("path"), str)
            or not artifact["path"]
            or Path(artifact["path"]).is_absolute()
            or "." in Path(artifact["path"]).parts
            or ".." in Path(artifact["path"]).parts
            or not isinstance(artifact.get("sha256"), str)
            or not SHA256.fullmatch(artifact["sha256"])
        ):
            problems.error("receipt artifact entry is invalid")
            continue
        artifact_paths.append(artifact["path"])
    if len(artifact_paths) != len(set(artifact_paths)):
        problems.error("receipt artifacts contain duplicate paths")
    if set(artifact_paths) != {"build.log", "sources.log", "audit.log", "audit.tsv"}:
        problems.error("receipt artifacts do not exactly match the Isabelle adapter outputs")
    return problems
