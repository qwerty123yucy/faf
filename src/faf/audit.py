"""Single-page transparency audit, contract-stub provenance, Isabelle2025-2 C-grounding status, and governed diffing."""

from __future__ import annotations

from typing import Any

from .c_syntax import active_stub_guards, contract_defines_stub
from .model import AssuranceProject
from .schema_json import canonical_sha256, file_sha256


def _classify_stubs_statically(
    project: AssuranceProject,
    stubs: list[str],
    contract_refs: list[str],
    defines: tuple[str, ...],
) -> tuple[list[str], list[str]]:
    """Classify declared stubs into contract-backed ('fn@ref') vs ad-hoc harness stubs."""
    enabled = active_stub_guards(defines)
    defined_in_contract: dict[str, str] = {}
    for cref in contract_refs:
        cpath = project.resolve_ref(cref, "contract header", must_exist=False, track=False)
        if cpath is None or not cpath.is_file():
            continue
        try:
            for sname in stubs:
                if sname not in defined_in_contract and contract_defines_stub(
                    cpath, sname, enabled
                ):
                    defined_in_contract[sname] = cref
        except OSError:
            continue
    c_backed = [f"{s}@{defined_in_contract[s]}" for s in stubs if s in defined_in_contract]
    adhoc = [s for s in stubs if s not in defined_in_contract]
    return c_backed, adhoc


def _compute_attestation_map(
    project: AssuranceProject,
    governed: dict[str, Any],
    attested_bundle: dict[str, Any] | None,
) -> dict[str, str]:
    """Classify each obligation as 'open', 'attested', 'stale', or 'unattested'."""
    result: dict[str, str] = {}
    if attested_bundle is None:
        for oid, obl in project.obligations.items():
            result[oid] = "open" if obl.status == "open" else "unattested"
        return result

    bundle_payload = attested_bundle.get("payload", {})
    bundle_contract = bundle_payload.get("contract", {}).get("payload", {})
    bundle_gov_obligations = {
        item["id"]: item
        for item in bundle_contract.get("governed_boundary", {}).get("obligations", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    cur_gov_obligations = {
        item["id"]: item
        for item in governed.get("obligations", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    receipt_by_id: dict[str, dict[str, Any]] = {}
    for r_env in bundle_payload.get("receipts", []):
        if isinstance(r_env, dict) and isinstance(r_env.get("payload"), dict):
            rp = r_env["payload"]
            if isinstance(rp.get("obligation_id"), str):
                receipt_by_id[rp["obligation_id"]] = rp

    for oid, obl in project.obligations.items():
        if obl.status == "open":
            result[oid] = "open"
            continue
        rp = receipt_by_id.get(oid)
        if rp is None:
            result[oid] = "unattested"
            continue
        if (
            rp.get("status") != obl.status
            or rp.get("adapter") != obl.adapter
            or bundle_gov_obligations.get(oid) != cur_gov_obligations.get(oid)
        ):
            result[oid] = "stale"
            continue
        sources_fresh = True
        for src in rp.get("sources", []):
            ref = src.get("ref", "")
            expected_sha = src.get("sha256", "")
            p = project.resolve_ref(ref, "receipt source", must_exist=False, track=False)
            if p is None or not p.is_file() or file_sha256(p) != expected_sha:
                sources_fresh = False
                break
        result[oid] = "attested" if sources_fresh else "stale"
    return result


def _compute_grounding_status(
    grounding_ids: list[str], attestation_by_id: dict[str, str]
) -> str:
    if not grounding_ids:
        return "abstract"
    states = [attestation_by_id.get(gid, "unknown") for gid in grounding_ids]
    if all(s == "attested" for s in states):
        return "attested"
    if any(s == "open" for s in states):
        return "incomplete"
    if any(s == "stale" for s in states):
        return "stale"
    return "unattested"


def build_audit_report(
    project: AssuranceProject,
    previous_governed: dict[str, Any] | None = None,
    attested_bundle: dict[str, Any] | None = None,
) -> dict[str, Any]:
    governed = project.governed_projection()
    governed_sha256 = canonical_sha256(governed)
    attestation_by_id = _compute_attestation_map(project, governed, attested_bundle)

    counts_by_tier_status: dict[str, int] = {}
    attestation_counts: dict[str, int] = {}
    cbmc_transparency: list[dict[str, Any]] = []
    formal_anchors: list[dict[str, Any]] = []
    open_gaps: list[dict[str, Any]] = []

    for oid in sorted(project.obligations):
        obl = project.obligations[oid]
        att = attestation_by_id[oid]
        bucket = f"{obl.tier}:{obl.status}"
        counts_by_tier_status[bucket] = counts_by_tier_status.get(bucket, 0) + 1
        attestation_counts[att] = attestation_counts.get(att, 0) + 1

        if obl.status == "open":
            open_gaps.append(
                {
                    "id": obl.id,
                    "module": obl.module,
                    "tier": obl.tier,
                    "blocker": obl.blocker,
                    "reason": obl.reason,
                }
            )

        if obl.cbmc is not None:
            fp = project.collect_cbmc_static_footprint(obl)
            c_stubs, adhoc_stubs = _classify_stubs_statically(
                project, list(obl.cbmc.stubs), fp["contract_headers"], obl.cbmc.defines
            )
            is_impl = len(obl.cbmc.sources) > 0
            cbmc_transparency.append(
                {
                    "id": obl.id,
                    "module": obl.module,
                    "mode": "impl-c" if is_impl else "spec-invariant",
                    "status": obl.status,
                    "attestation": att,
                    "harness": obl.cbmc.harness,
                    "entry": (
                        ",".join(obl.cbmc.entries)
                        if len(obl.cbmc.entries) > 1
                        else obl.cbmc.entry
                    ),
                    "contract_header": obl.cbmc.contract_header,
                    "sources": list(obl.cbmc.sources),
                    "unwind": obl.cbmc.unwind,
                    "unwindset": list(obl.cbmc.unwindset),
                    "disabled_checks": list(obl.cbmc.disable_checks),
                    "stubs": list(obl.cbmc.stubs),
                    "contract_stubs": c_stubs,
                    "adhoc_stubs": adhoc_stubs,
                    "contract_headers": fp["contract_headers"],
                    "shim_headers": fp["shim_headers"],
                    "assumptions": fp["assumptions"],
                    "witnesses": list(obl.cbmc.witnesses),
                    "outcome_partitions_unwitnessed": is_impl
                    and obl.status == "verified"
                    and len(obl.cbmc.witnesses) == 0,
                }
            )

        if obl.isabelle is not None:
            g_ids = list(obl.isabelle.grounding)
            formal_anchors.append(
                {
                    "id": obl.id,
                    "module": obl.module,
                    "status": obl.status,
                    "attestation": att,
                    "session": obl.isabelle.session,
                    "theory": obl.isabelle.theory,
                    "theorem": obl.isabelle.theorem,
                    "contract_predicate": obl.isabelle.contract_predicate,
                    "grounding": g_ids,
                    "grounding_details": {gid: attestation_by_id.get(gid, "unknown") for gid in g_ids},
                    "grounding_status": _compute_grounding_status(g_ids, attestation_by_id),
                }
            )

    diff: dict[str, Any] | None = None
    if previous_governed is not None:
        prev_sha = canonical_sha256(previous_governed)
        cur_files = governed.get("files", {})
        prev_files = (
            previous_governed.get("files", {})
            if isinstance(previous_governed.get("files"), dict)
            else {}
        )
        added = sorted(set(cur_files) - set(prev_files))
        removed = sorted(set(prev_files) - set(cur_files))
        modified = sorted(
            k for k in set(cur_files) & set(prev_files) if cur_files[k] != prev_files[k]
        )
        diff = {
            "previous_governed_sha256": prev_sha,
            "changed": prev_sha != governed_sha256,
            "added_governed_files": added,
            "removed_governed_files": removed,
            "modified_governed_files": modified,
            "contracts_changed": governed.get("contracts") != previous_governed.get("contracts"),
            "obligations_changed": governed.get("obligations")
            != previous_governed.get("obligations"),
        }

    return {
        "project_id": project.project_id,
        "profile": governed["profile"],
        "trusted_sessions": list(project.trusted_sessions),
        "governed_sha256": governed_sha256,
        "bundle_supplied": attested_bundle is not None,
        "summary_counts": counts_by_tier_status,
        "attestation_counts": attestation_counts,
        "sealed_modules": governed["contracts"],
        "cbmc_obligations": cbmc_transparency,
        "formal_obligations": formal_anchors,
        "open_obligations": open_gaps,
        "governed_diff": diff,
    }


def format_audit_markdown(report: dict[str, Any]) -> str:
    att_summary = (
        ", ".join(f"`{k}`={v}" for k, v in sorted(report["attestation_counts"].items()))
        or "none"
    )
    lines = [
        f"# FAF Audit: {report['project_id']} ({report['profile']['id']} / {report['profile']['arch']})",
        f"- Governed boundary SHA-256: `{report['governed_sha256']}`",
        "- Declared goals: "
        + (
            ", ".join(f"`{k}`={v}" for k, v in sorted(report["summary_counts"].items()))
            or "none"
        ),
        f"- Evidence attestation: {att_summary}"
        + (
            ""
            if report["bundle_supplied"]
            else " _(working tree; supply `--bundle` after `faf release` to attest)_"
        ),
    ]
    if report.get("trusted_sessions"):
        lines.append(
            f"- Trusted Isabelle2025-2 external sessions: {', '.join(report['trusted_sessions'])}"
        )

    diff = report.get("governed_diff")
    if isinstance(diff, dict):
        status = "CHANGED" if diff["changed"] else "UNCHANGED"
        lines.append(
            f"- Diff vs `{diff['previous_governed_sha256'][:16]}...`: **{status}**"
        )
        if diff["changed"]:
            for key in (
                "added_governed_files",
                "removed_governed_files",
                "modified_governed_files",
            ):
                if diff[key]:
                    lines.append(f"  - {key}: {', '.join(diff[key])}")

    lines.append("\n## Sealed Module Contracts")
    for mod in report["sealed_modules"]:
        contracts = ", ".join(mod["contracts"]) or "(C-only leaf)"
        deps = ", ".join(mod["dependencies"]) or "none"
        lines.append(
            f"- `{mod['module']}` (deps: {deps}) -> contracts: {contracts} | Isabelle exports: {len(mod['exports'])}"
        )
        if mod.get("bridge_note"):
            lines.append(f"  - C <-> Isabelle2025-2 bridge: {mod['bridge_note']}")

    if report["cbmc_obligations"]:
        lines.append("\n## CBMC Obligations (Contract Simulation & Spec Invariants)")
        for item in report["cbmc_obligations"]:
            att_tag = item["attestation"].upper()
            target_desc = (
                ", ".join(item["sources"])
                if item["sources"]
                else f"pure spec ({', '.join(item['contract_headers']) or item['harness']})"
            )
            anchor_note = (
                f" [anchored: `{item['contract_header']}`]"
                if item.get("contract_header")
                else " [unanchored: harness governed]"
            )
            lines.append(
                f"- `{item['id']}` [goal={item['status']} | {att_tag} | {item['mode']}] `{item['entry']}` on {target_desc}{anchor_note}"
            )
            uset_note = (
                f" (unwindset={','.join(item['unwindset'])})"
                if item.get("unwindset")
                else ""
            )
            chk_note = (
                f" | DISABLED CHECKS: {', '.join(item['disabled_checks'])}"
                if item["disabled_checks"]
                else ""
            )
            lines.append(
                f"  - unwind={item['unwind']}{uset_note}{chk_note} | contract_stubs({len(item['contract_stubs'])}): {', '.join(item['contract_stubs']) or 'none'} | adhoc_stubs({len(item['adhoc_stubs'])}): {', '.join(item['adhoc_stubs']) or 'none'}"
            )
            if item["mode"] == "impl-c":
                wit_note = (
                    ", ".join(item["witnesses"])
                    if item["witnesses"]
                    else "NONE [notice: outcome partitions unwitnessed]"
                )
                lines.append(
                    f"  - contracts: {', '.join(item['contract_headers']) or 'none'} | shims: {', '.join(item['shim_headers']) or 'none'} | witnesses: {wit_note}"
                )
            else:
                lines.append(
                    f"  - contracts: {', '.join(item['contract_headers']) or 'none'} | shims: {', '.join(item['shim_headers']) or 'none'}"
                )
            for assume in item["assumptions"]:
                guard_tag = f" ({assume['stub_guard']})" if assume.get("stub_guard") else ""
                lines.append(
                    f"  - assume `{assume['file']}:{assume['line']}`{guard_tag}: `{assume['expression']}`"
                )

    if report["formal_obligations"]:
        lines.append("\n## Formal Proof Anchors (Isabelle2025-2)")
        for item in report["formal_obligations"]:
            att_tag = item["attestation"].upper()
            pred = (
                f" (locked to `{item['contract_predicate']}`)"
                if item["contract_predicate"]
                else " (in governed contract)"
            )
            if item["grounding"]:
                g_pairs = ", ".join(
                    f"{gid}={st.upper()}" for gid, st in sorted(item["grounding_details"].items())
                )
                g_note = f" | C-grounding={item['grounding_status'].upper()} [{g_pairs}]"
            else:
                g_note = " | C-grounding=ABSTRACT"
            lines.append(
                f"- `{item['id']}` [goal={item['status']} | {att_tag}{g_note}] `{item['session']}.{item['theory']}.{item['theorem']}`{pred}"
            )

    if report["open_obligations"]:
        lines.append("\n## Open / Unverified Gaps")
        for gap in report["open_obligations"]:
            lines.append(
                f"- `{gap['id']}` ({gap['tier']}, blocker={gap['blocker']}): {gap['reason']}"
            )

    return "\n".join(lines) + "\n"
