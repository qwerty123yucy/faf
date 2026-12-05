"""Envelope-based Receipt and Release Bundle verification without nested self-hash mutation."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from . import QUALIFIED_ISABELLE_VERSION, SCHEMA_VERSION
from .errors import Problems
from .schema import GIT_REVISION, ID, LOWER_ID, SHA256
from .schema_json import canonical_sha256, file_sha256, load_json


def verify_contract_payload(payload: Any) -> Problems:
    """Validate a serialized contract payload structurally and recompute governed_sha256."""
    problems = Problems()
    if not isinstance(payload, dict):
        problems.error("contract payload must be a JSON object")
        return problems
    required = {
        "schema_version",
        "framework_version",
        "project_id",
        "profile",
        "repositories",
        "inputs",
        "governed_sha256",
        "governed_boundary",
        "modules",
        "obligations",
        "trust_policies",
    }
    if set(payload) != required:
        problems.error("contract payload fields do not match schema")
        return problems
    if payload.get("schema_version") != SCHEMA_VERSION:
        problems.error(f"contract.schema_version must be {SCHEMA_VERSION}")
    if not isinstance(payload.get("project_id"), str) or not ID.fullmatch(payload["project_id"]):
        problems.error("contract.project_id is invalid")
    governed = payload.get("governed_boundary")
    if not isinstance(governed, dict):
        problems.error("contract.governed_boundary must be an object")
    else:
        try:
            expected_gov = canonical_sha256(governed)
            if payload.get("governed_sha256") != expected_gov:
                problems.error("contract.governed_sha256 does not match governed_boundary")
        except (TypeError, ValueError):
            problems.error("contract.governed_boundary is not canonical JSON")

    repos = payload.get("repositories")
    repo_ids: set[str] = set()
    proof_count = 0
    if not isinstance(repos, list) or not repos:
        problems.error("contract.repositories must be a non-empty array")
        repos = []
    for repo in repos:
        if not isinstance(repo, dict) or set(repo) != {"id", "role", "commit", "tree"}:
            problems.error("contract repository entry is malformed")
            continue
        rid = repo.get("id")
        role = repo.get("role")
        if not isinstance(rid, str) or not LOWER_ID.fullmatch(rid) or rid in repo_ids:
            problems.error(f"contract repository id invalid or duplicate: {rid}")
        else:
            repo_ids.add(rid)
        if role == "proof":
            proof_count += 1
        elif role not in {"implementation", "support"}:
            problems.error(f"contract repository role invalid: {role}")
        for field in ("commit", "tree"):
            val = repo.get(field)
            if not isinstance(val, str) or not GIT_REVISION.fullmatch(val):
                problems.error(f"contract repository {rid}.{field} is not a Git object ID")
    if proof_count != 1:
        problems.error("contract must record exactly one proof repository")

    inputs = payload.get("inputs")
    if not isinstance(inputs, dict):
        problems.error("contract.inputs must be a map")
    else:
        for ref, digest in inputs.items():
            if (
                not isinstance(ref, str)
                or ":" not in ref
                or ref.split(":", 1)[0] not in repo_ids
                or not isinstance(digest, str)
                or not SHA256.fullmatch(digest)
            ):
                problems.error(f"contract input entry is malformed: {ref}")

    obligations = payload.get("obligations")
    if not isinstance(obligations, list) or not obligations:
        problems.error("contract.obligations must be a non-empty array")
    return problems


def wrap_envelope(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": kind,
        "sha256": canonical_sha256(payload),
        "payload": payload,
    }


def verify_envelope(
    envelope: Any, expected_kind: str, label: str, problems: Problems
) -> dict[str, Any] | None:
    if not isinstance(envelope, dict):
        problems.error(f"{label} must be a JSON object")
        return None
    if set(envelope) != {"schema_version", "kind", "sha256", "payload"}:
        problems.error(f"{label} envelope fields do not match schema")
        return None
    if envelope.get("schema_version") != SCHEMA_VERSION or envelope.get("kind") != expected_kind:
        problems.error(f"{label} has unexpected kind or schema_version")
        return None
    payload = envelope.get("payload")
    if not isinstance(payload, dict):
        problems.error(f"{label}.payload must be a JSON object")
        return None
    try:
        actual_sha = canonical_sha256(payload)
    except (TypeError, ValueError):
        problems.error(f"{label}.payload contains non-canonical JSON values")
        return None
    if envelope.get("sha256") != actual_sha:
        problems.error(f"{label} sha256 digest mismatch")
        return None
    return payload


def verify_receipt_envelope(
    receipt_env: Any,
    contract_sha256: str,
    obligation_by_id: dict[str, dict[str, Any]],
    trust_policies: dict[str, Any],
    inputs: dict[str, str],
    artifacts_root: Path | None,
) -> Problems:
    problems = Problems()
    payload = verify_envelope(receipt_env, "faf.receipt", "receipt", problems)
    if payload is None:
        return problems

    required = {
        "obligation_id",
        "contract_sha256",
        "adapter",
        "tier",
        "status",
        "toolchain",
        "execution",
        "sources",
        "evidence",
        "artifacts",
    }
    if set(payload) != required:
        problems.error("receipt payload fields do not match schema")
        return problems
    if payload.get("contract_sha256") != contract_sha256:
        problems.error("receipt is bound to a different contract_sha256")
    oid = payload.get("obligation_id")
    if not isinstance(oid, str) or oid not in obligation_by_id:
        problems.error(f"receipt references unknown obligation: {oid}")
        return problems
    obl = obligation_by_id[oid]
    adapter = payload.get("adapter")
    if adapter != obl.get("adapter") or payload.get("tier") != obl.get("tier"):
        problems.error(f"receipt {oid} adapter/tier mismatches obligation")
    if payload.get("status") != obl.get("status"):
        problems.error(
            f"receipt {oid} status ({payload.get('status')}) mismatches obligation ({obl.get('status')})"
        )
    if payload.get("toolchain") != trust_policies.get(str(adapter)):
        problems.error(f"receipt {oid} toolchain policy mismatches contract trust_policies")

    execution = payload.get("execution")
    if not isinstance(execution, dict) or execution.get("outcome") != "ok":
        problems.error(f"receipt {oid} execution outcome is not ok")

    sources = payload.get("sources")
    if not isinstance(sources, list) or not sources:
        problems.error(f"receipt {oid} sources closure must be a non-empty list")
    else:
        seen_refs: set[str] = set()
        for src in sources:
            if (
                not isinstance(src, dict)
                or set(src) != {"ref", "sha256"}
                or not isinstance(src.get("ref"), str)
                or not isinstance(src.get("sha256"), str)
                or not SHA256.fullmatch(src["sha256"])
            ):
                problems.error(f"receipt {oid} has malformed source entry")
                continue
            ref = src["ref"]
            if ref in seen_refs:
                problems.error(f"receipt {oid} has duplicate source ref: {ref}")
            seen_refs.add(ref)
            if ref in inputs and inputs[ref] != src["sha256"]:
                problems.error(f"receipt {oid} source digest differs from contract input: {ref}")

    evidence = payload.get("evidence")
    if not isinstance(evidence, dict):
        problems.error(f"receipt {oid} evidence must be an object")
    elif adapter == "cbmc.v1":
        _verify_cbmc_evidence(oid, obl, evidence, problems)
    elif adapter == "isabelle.v1":
        _verify_isabelle_evidence(oid, obl, evidence, payload.get("toolchain", {}), problems)
    else:
        problems.error(f"receipt {oid} has unsupported adapter: {adapter}")

    artifacts = payload.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        problems.error(f"receipt {oid} artifacts must be a non-empty list")
    elif artifacts_root is not None:
        for art in artifacts:
            if (
                not isinstance(art, dict)
                or set(art) != {"path", "sha256"}
                or not isinstance(art.get("path"), str)
                or Path(art["path"]).is_absolute()
                or ".." in Path(art["path"]).parts
                or not isinstance(art.get("sha256"), str)
                or not SHA256.fullmatch(art["sha256"])
            ):
                problems.error(f"receipt {oid} has invalid artifact entry")
                continue
            art_file = artifacts_root / "obligations" / oid / art["path"]
            if not art_file.is_file() or file_sha256(art_file) != art["sha256"]:
                problems.error(f"receipt {oid} artifact missing or tampered: {art['path']}")
    return problems


def _verify_cbmc_evidence(
    oid: str, obl: dict[str, Any], evidence: dict[str, Any], problems: Problems
) -> None:
    cbmc_cfg = obl.get("cbmc", {})
    status = obl.get("status")
    if evidence.get("partial_slice"):
        problems.error(f"CBMC receipt {oid} was produced from a partial --entry slice")
    if evidence.get("entry") != cbmc_cfg.get("entry"):
        problems.error(f"CBMC receipt {oid} entry function mismatch")
    if evidence.get("entries") != cbmc_cfg.get("entries"):
        problems.error(f"CBMC receipt {oid} entries list mismatch")
    if evidence.get("unwind") != cbmc_cfg.get("unwind"):
        problems.error(f"CBMC receipt {oid} unwind bound mismatch")
    if evidence.get("unwindset", []) != cbmc_cfg.get("unwindset", []):
        problems.error(f"CBMC receipt {oid} unwindset mismatch")
    expected_chdr = cbmc_cfg.get("contract_header")
    if evidence.get("contract_header") != expected_chdr:
        problems.error(f"CBMC receipt {oid} contract_header mismatch")
    expected_disabled = sorted(cbmc_cfg.get("disable_checks", []))
    if evidence.get("disabled_checks", []) != expected_disabled:
        problems.error(f"CBMC receipt {oid} disabled_checks mismatch")
    if evidence.get("missing_body_functions") != []:
        problems.error(
            f"CBMC receipt {oid} has unresolved missing-body functions: {evidence.get('missing_body_functions')}"
        )
    if evidence.get("undeclared_stubs") != []:
        problems.error(
            f"CBMC receipt {oid} has undeclared stub functions: {evidence.get('undeclared_stubs')}"
        )
    if evidence.get("overridden_source_functions") != []:
        problems.error(
            f"CBMC receipt {oid} overrode target C functions: {evidence.get('overridden_source_functions')}"
        )
    active_stubs = evidence.get("active_stubs", [])
    contract_stubs = evidence.get("contract_stubs", [])
    adhoc_stubs = evidence.get("adhoc_stubs", [])
    if (
        not isinstance(active_stubs, list)
        or not isinstance(contract_stubs, list)
        or not isinstance(adhoc_stubs, list)
    ):
        problems.error(f"CBMC receipt {oid} stub provenance fields must be lists")
    elif contract_stubs or adhoc_stubs:
        c_names = [
            item.get("stub")
            for item in contract_stubs
            if isinstance(item, dict)
            and isinstance(item.get("stub"), str)
            and isinstance(item.get("contract"), str)
        ]
        if len(c_names) != len(contract_stubs) or sorted(c_names + adhoc_stubs) != sorted(
            active_stubs
        ):
            problems.error(
                f"CBMC receipt {oid} contract_stubs + adhoc_stubs do not partition active_stubs"
            )
    if status == "verified":
        if evidence.get("unwinding_assertions") is not True:
            problems.error(f"CBMC receipt {oid} did not enforce --unwinding-assertions")
        if (
            type(evidence.get("entry_assertions_total")) is not int
            or evidence["entry_assertions_total"] < 1
        ):
            problems.error(f"CBMC receipt {oid} has zero postcondition assertions")
        if expected_chdr is not None and (
            type(evidence.get("contract_header_assertions")) is not int
            or evidence["contract_header_assertions"] < 1
        ):
            problems.error(
                f"CBMC receipt {oid} executed zero assertions from contract_header '{expected_chdr}'"
            )
        if evidence.get("properties_failed") != 0:
            problems.error(f"CBMC receipt {oid} has failed properties")
        if evidence.get("unreachable_entry_assertions") != []:
            problems.error(
                f"CBMC receipt {oid} has vacuous/unreachable assertions: {evidence.get('unreachable_entry_assertions')}"
            )
        declared_witnesses = cbmc_cfg.get("witnesses", [])
        sat_witnesses = evidence.get("witnesses_satisfied", [])
        if not isinstance(sat_witnesses, list) or any(
            w not in sat_witnesses for w in declared_witnesses
        ):
            problems.error(
                f"CBMC receipt {oid} did not satisfy declared witnesses {declared_witnesses}"
            )
    elif status == "refuted":
        if type(evidence.get("properties_failed")) is not int or evidence["properties_failed"] < 1:
            problems.error(f"CBMC refutation receipt {oid} did not record a failing property")


def _verify_isabelle_evidence(
    oid: str,
    obl: dict[str, Any],
    evidence: dict[str, Any],
    toolchain: Any,
    problems: Problems,
) -> None:
    isa_cfg = obl.get("isabelle", {})
    tver = str(toolchain.get("toolchain_version", "")) if isinstance(toolchain, dict) else ""
    if tver != QUALIFIED_ISABELLE_VERSION and not tver.startswith(
        f"{QUALIFIED_ISABELLE_VERSION}:"
    ):
        problems.error(
            f"Isabelle receipt {oid} toolchain_version '{tver}' is not '{QUALIFIED_ISABELLE_VERSION}'"
        )
    expected_full_theory = f"{isa_cfg.get('session')}.{isa_cfg.get('theory')}"
    if evidence.get("actual_theory") != expected_full_theory:
        problems.error(
            f"Isabelle receipt {oid} actual_theory '{evidence.get('actual_theory')}' != '{expected_full_theory}'"
        )
    if evidence.get("theorem") != isa_cfg.get("theorem"):
        problems.error(f"Isabelle receipt {oid} theorem mismatch")
    if evidence.get("skip_proof") is not False:
        problems.error(f"Isabelle receipt {oid} depends on skip_proof")
    if evidence.get("oracles") != []:
        problems.error(f"Isabelle receipt {oid} depends on oracles: {evidence.get('oracles')}")
    if evidence.get("candidate_axioms") != []:
        problems.error(
            f"Isabelle receipt {oid} depends on candidate axioms: {evidence.get('candidate_axioms')}"
        )
    if evidence.get("sealing_violations") != []:
        problems.error(
            f"Isabelle receipt {oid} has cross-module sealing violations: {evidence.get('sealing_violations')}"
        )
    if (
        isa_cfg.get("contract_predicate") is not None
        and evidence.get("contract_predicate_matched") is not True
    ):
        problems.error(f"Isabelle receipt {oid} did not match governed contract_predicate")


def build_release_bundle(
    contract_env: dict[str, Any],
    receipt_envs: list[dict[str, Any]],
    parent_sha256: str | None = None,
    governance_note: str | None = None,
) -> dict[str, Any]:
    contract_payload = contract_env["payload"]
    payload: dict[str, Any] = {
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "project_id": contract_payload["project_id"],
        "governed_sha256": contract_payload["governed_sha256"],
        "parent_bundle_sha256": parent_sha256,
        "governance_note": governance_note,
        "contract": contract_env,
        "receipts": sorted(
            receipt_envs,
            key=lambda item: str(item.get("payload", {}).get("obligation_id", "")),
        ),
    }
    return wrap_envelope("faf.release", payload)


def verify_release_bundle(
    bundle_env: Any,
    parent_env: dict[str, Any] | None = None,
    artifacts_root: Path | None = None,
) -> Problems:
    problems = Problems()
    payload = verify_envelope(bundle_env, "faf.release", "bundle", problems)
    if payload is None:
        return problems
    required = {
        "created_at",
        "project_id",
        "governed_sha256",
        "parent_bundle_sha256",
        "governance_note",
        "contract",
        "receipts",
    }
    if set(payload) != required:
        problems.error("bundle payload fields do not match schema")
        return problems
    try:
        created = dt.datetime.fromisoformat(str(payload.get("created_at")))
        if created.tzinfo is None:
            raise ValueError("missing timezone")
    except ValueError:
        problems.error("bundle.created_at must be timezone-aware ISO-8601")

    contract_env = payload.get("contract")
    contract_payload = verify_envelope(contract_env, "faf.contract", "bundle.contract", problems)
    if contract_payload is None:
        return problems
    problems.extend(verify_contract_payload(contract_payload))
    if not problems.ok:
        return problems

    if payload.get("project_id") != contract_payload.get("project_id"):
        problems.error("bundle.project_id mismatches contract")
    if payload.get("governed_sha256") != contract_payload.get("governed_sha256"):
        problems.error("bundle.governed_sha256 mismatches contract")

    obligations = {
        item["id"]: item
        for item in contract_payload.get("obligations", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    expected_active = {
        oid for oid, obl in obligations.items() if obl.get("status") in {"verified", "refuted"}
    }
    receipt_envs = payload.get("receipts")
    if not isinstance(receipt_envs, list):
        problems.error("bundle.receipts must be an array")
        return problems
    actual_ids = [
        r.get("payload", {}).get("obligation_id")
        for r in receipt_envs
        if isinstance(r, dict) and isinstance(r.get("payload"), dict)
    ]
    if (
        len(actual_ids) != len(receipt_envs)
        or len(actual_ids) != len(set(actual_ids))
        or set(actual_ids) != expected_active
    ):
        problems.error("bundle receipts do not exactly cover verified/refuted obligations")

    for r_env in receipt_envs:
        problems.extend(
            verify_receipt_envelope(
                r_env,
                contract_env["sha256"],
                obligations,
                contract_payload.get("trust_policies", {}),
                contract_payload.get("inputs", {}),
                artifacts_root,
            )
        )

    expected_parent = payload.get("parent_bundle_sha256")
    if expected_parent is None:
        if parent_env is not None:
            problems.error("bundle has no parent_bundle_sha256, but --parent was supplied")
    else:
        if not isinstance(expected_parent, str) or not SHA256.fullmatch(expected_parent):
            problems.error("bundle.parent_bundle_sha256 must be SHA-256 or null")
        elif parent_env is not None:
            parent_problems = verify_release_bundle(parent_env)
            for err in parent_problems.errors:
                problems.error(f"invalid parent bundle: {err}")
            if parent_problems.ok:
                if parent_env.get("sha256") != expected_parent:
                    problems.error("supplied parent bundle sha256 does not match parent_bundle_sha256")
                parent_payload = parent_env["payload"]
                if parent_payload.get("project_id") != payload.get("project_id"):
                    problems.error("parent bundle belongs to a different project_id")
                gov_changed = parent_payload.get("governed_sha256") != payload.get("governed_sha256")
                note = payload.get("governance_note")
                if gov_changed and (not isinstance(note, str) or not note.strip()):
                    problems.error(
                        "governed boundary changed relative to parent bundle without a governance_note"
                    )
    return problems


def load_envelope_file(path: Path, expected_kind: str) -> tuple[dict[str, Any] | None, Problems]:
    problems = Problems()
    try:
        raw = load_json(path)
    except (OSError, ValueError) as exc:
        problems.error(f"cannot read {path}: {exc}")
        return None, problems
    payload = verify_envelope(raw, expected_kind, str(path), problems)
    if payload is None:
        return None, problems
    return raw, problems
