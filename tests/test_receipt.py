from __future__ import annotations

import copy
import hashlib
import unittest

from faf7.canonical import canonical_sha256
from faf7.receipt import verify_receipt

from support import GoldenRepository, dummy_trust, malformed_variants


class ReceiptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture = GoldenRepository()
        self.addCleanup(self.fixture.close)
        self.contract, _, problems = self.fixture.frozen(
            {"isabelle.v1": dummy_trust()}
        )
        self.assertTrue(problems.ok, problems.errors)
        job = self.contract["jobs"][0]
        proposition = "Trueprop True"
        anchors = [
            {
                "id": item["id"],
                "claim": item["claim"],
                "role": item["role"],
                "expected_theory": item["theory"],
                "actual_theory": item["theory"],
                "theorem": item["theorem"],
                "qualified_theorem": f"{item['theory']}.{item['theorem']}",
                "proposition": proposition,
                "proposition_sha256": hashlib.sha256(proposition.encode()).hexdigest(),
                "derivation_sha256": "4" * 64,
                "skip_proof": False,
                "oracles": [],
                "dependencies": [],
            }
            for item in job["anchors"]
        ]
        theories = [
            theory
            for module in self.contract["modules"]
            for theory in module["theories"]
        ]
        self.receipt = {
            "schema_version": 1,
            "kind": "isabelle-proof.v1",
            "job": job["id"],
            "contract_sha256": self.contract["content_sha256"],
            "adapter": "isabelle.v1",
            "toolchain": job["trust"],
            "runner": {
                "kind": "bubblewrap.v1",
                "version": job["trust"]["runner_version"],
                "sha256": job["trust"]["runner_sha256"],
            },
            "execution": {
                "status": "completed",
                "build_duration_ms": 1,
                "audit_duration_ms": 1,
            },
            "sources": [
                {"ref": theory["ref"], "sha256": theory["sha256"]}
                for theory in theories
            ],
            "anchors": anchors,
            "artifacts": [
                {"path": path, "sha256": "3" * 64}
                for path in ("build.log", "sources.log", "audit.log", "audit.tsv")
            ],
        }
        self.receipt["content_sha256"] = canonical_sha256(self.receipt)

    def test_structured_receipt_is_valid(self) -> None:
        self.assertTrue(verify_receipt(self.receipt, self.contract).ok)

    def test_rehashed_receipt_with_oracle_is_rejected(self) -> None:
        receipt = copy.deepcopy(self.receipt)
        receipt["anchors"][0]["oracles"] = ["forged"]
        receipt["content_sha256"] = canonical_sha256(
            {key: value for key, value in receipt.items() if key != "content_sha256"}
        )
        problems = verify_receipt(receipt, self.contract)
        self.assertFalse(problems.ok)
        self.assertTrue(any("depends on Isabelle oracles" in error for error in problems.errors))

    def test_rehashed_receipt_with_false_proposition_hash_is_rejected(self) -> None:
        receipt = copy.deepcopy(self.receipt)
        receipt["anchors"][0]["proposition_sha256"] = "4" * 64
        receipt["content_sha256"] = canonical_sha256(
            {key: value for key, value in receipt.items() if key != "content_sha256"}
        )
        problems = verify_receipt(receipt, self.contract)
        self.assertFalse(problems.ok)
        self.assertTrue(any("proposition hash mismatch" in error for error in problems.errors))

    def test_receipt_validator_is_total_over_malformed_json(self) -> None:
        for value in (None, [], 0, ""):
            self.assertFalse(verify_receipt(value, self.contract).ok)
        for malformed in malformed_variants(self.receipt):
            self.assertIsNotNone(verify_receipt(malformed, self.contract))


if __name__ == "__main__":
    unittest.main()
