from __future__ import annotations

import copy
import unittest

from faf7.bundle import build_bundle, verify_bundle, verify_change_against_parent
from faf7.canonical import canonical_sha256
from faf7.contract import verify_contract
from faf7.freezer import framework_identity

from support import GoldenRepository, dummy_trust, malformed_variants


class BundleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = GoldenRepository()
        self.addCleanup(self.fixture.close)
        self.contract, _, problems = self.fixture.frozen(
            {"isabelle.v1": dummy_trust()}
        )
        self.assertTrue(problems.ok, problems.errors)

    def test_bundle_tampering_is_detected(self) -> None:
        bundle = build_bundle(self.contract, [])
        bundle["profile"] = "PROFILE-TAMPERED"
        problems = verify_bundle(bundle, framework_identity())
        self.assertFalse(problems.ok)
        self.assertTrue(any("content hash" in error for error in problems.errors))

    def test_missing_receipt_is_detected(self) -> None:
        bundle = build_bundle(self.contract, [])
        problems = verify_bundle(bundle, framework_identity())
        self.assertFalse(problems.ok)
        self.assertTrue(any("do not exactly cover" in error for error in problems.errors))

    def test_bundle_requires_exact_trusted_core(self) -> None:
        bundle = build_bundle(self.contract, [])
        expected = framework_identity()
        expected["trusted_core_sha256"] = "9" * 64
        problems = verify_bundle(bundle, expected)
        self.assertFalse(problems.ok)
        self.assertTrue(any("another trusted core" in error for error in problems.errors))

    def test_historical_contract_remains_structurally_verifiable(self) -> None:
        historical = copy.deepcopy(self.contract)
        historical["framework"]["release"] = "7.0.0-historical"
        historical["framework"]["trusted_core_sha256"] = "9" * 64
        historical["content_sha256"] = canonical_sha256(
            {key: value for key, value in historical.items() if key != "content_sha256"}
        )
        self.assertTrue(verify_contract(historical, None).ok)
        self.assertFalse(verify_contract(historical, framework_identity()).ok)

    def test_rehashed_contract_cannot_forge_claim_anchors(self) -> None:
        contract = copy.deepcopy(self.contract)
        contract["jobs"][0]["anchors"][0]["theorem"] = "forged_theorem"
        contract["content_sha256"] = canonical_sha256(
            {key: value for key, value in contract.items() if key != "content_sha256"}
        )
        problems = verify_contract(contract)
        self.assertFalse(problems.ok)
        self.assertTrue(any("anchors are not derived" in error for error in problems.errors))

    def test_rehashed_contract_cannot_forge_governed_boundary(self) -> None:
        contract = copy.deepcopy(self.contract)
        contract["governed_boundary"]["unexpected"] = []
        contract["governed_boundary"]["content_sha256"] = canonical_sha256(
            {
                key: value
                for key, value in contract["governed_boundary"].items()
                if key != "content_sha256"
            }
        )
        contract["content_sha256"] = canonical_sha256(
            {key: value for key, value in contract.items() if key != "content_sha256"}
        )
        problems = verify_contract(contract)
        self.assertFalse(problems.ok)
        self.assertTrue(any("not derived" in error for error in problems.errors))

    def test_pure_validator_rejects_malformed_shapes_without_crashing(self) -> None:
        malformed = copy.deepcopy(self.contract)
        malformed["requirements"]["profiles"][0]["id"] = []
        malformed["requirements"]["subjects"][0]["repositories"] = [{}]
        malformed["modules"][0]["dependencies"] = [{}]
        malformed["claims"][0]["requirement"] = []
        malformed["change"]["implementations"] = [
            {"repository": [], "reason": "invalid"}
        ]
        problems = verify_contract(malformed)
        self.assertFalse(problems.ok)

    def test_contract_and_bundle_validators_are_total_over_malformed_json(self) -> None:
        for value in (None, [], 0, ""):
            self.assertFalse(verify_contract(value).ok)
            self.assertFalse(verify_bundle(value, None).ok)
        for malformed in malformed_variants(self.contract):
            self.assertIsNotNone(verify_contract(malformed))
        bundle = build_bundle(self.contract, [])
        for malformed in malformed_variants(bundle):
            self.assertIsNotNone(
                verify_bundle(malformed, None, check_frontier=False)
            )

    def test_duplicate_receipts_are_rejected(self) -> None:
        bundle = build_bundle(self.contract, [])
        bundle["receipts"] = [{"job": self.contract["jobs"][0]["id"]}] * 2
        bundle["content_sha256"] = canonical_sha256(
            {key: value for key, value in bundle.items() if key != "content_sha256"}
        )
        problems = verify_bundle(bundle, None, check_frontier=False)
        self.assertTrue(any("do not exactly cover" in error for error in problems.errors))

    def test_governed_change_requires_decision(self) -> None:
        parent = build_bundle(self.contract, [])
        current = copy.deepcopy(self.contract)
        current["change"] = {
            "summary": "changed",
            "parent": parent["content_sha256"],
            "requirements": [],
            "implementations": [],
        }
        current["governed_boundary"] = copy.deepcopy(current["governed_boundary"])
        current["governed_boundary"]["content_sha256"] = "3" * 64
        problems = verify_change_against_parent(current, parent)
        self.assertFalse(problems.ok)
        self.assertTrue(any("without a requirement decision" in error for error in problems.errors))


if __name__ == "__main__":
    unittest.main()
