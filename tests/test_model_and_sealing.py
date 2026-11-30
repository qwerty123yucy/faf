"""Tests for FAF 8 domain model, contract sealing, prohibited Isabelle constructs, and governed digest."""

from __future__ import annotations

import unittest

from faf.model import AssuranceProject
from faf.schema_json import canonical_sha256

from support import GoldenWorkspace


class ModelAndSealingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = GoldenWorkspace()

    def tearDown(self) -> None:
        self.ws.close()

    def _load(self) -> AssuranceProject:
        return AssuranceProject(self.ws.proof, {"proof": self.ws.proof, "impl": self.ws.impl})

    def test_golden_fixture_is_valid(self) -> None:
        proj = self._load()
        self.assertTrue(proj.problems.ok, proj.problems.errors)
        self.assertEqual(set(proj.modules), {"lock", "tx"})
        self.assertEqual(set(proj.obligations), {"OBL-LOCK-BOUNDED-C", "OBL-TX-FORMAL"})

    def test_contract_sealing_rejects_unfolding_provider_def(self) -> None:
        tx_proof = self.ws.proof / "formal" / "Tx_Proof.thy"
        tx_proof.write_text(
            """theory Tx_Proof
  imports Tx_Contract
begin

theorem tx_preserves_clean_release:
  "tx_preserves_clean_release_spec"
  unfolding tx_preserves_clean_release_spec_def run_tx_def lock_acquire_def lock_release_def
  by auto

end
""",
            encoding="utf-8",
        )
        proj = self._load()
        self.assertFalse(proj.problems.ok)
        joined = "\n".join(proj.problems.errors)
        self.assertIn("contract sealing violation", joined)
        self.assertIn("Lock_Contract.lock_acquire_def", joined)

    def test_contract_cannot_import_private_theory(self) -> None:
        (self.ws.proof / "formal" / "Lock_Helper.thy").write_text(
            "theory Lock_Helper\n  imports Main\nbegin\ndefinition h :: bool where \"h = True\"\nend\n",
            encoding="utf-8",
        )
        (self.ws.proof / "assurance" / "modules.toml").write_text(
            """schema_version = 1

[[modules]]
id = "lock"
contracts = ["proof:formal/Lock_Contract.thy"]
exports = ["Lock_Contract.acquire_establishes_owner", "Lock_Contract.final_release_clears_owner"]
private = ["proof:formal/Lock_Helper.thy"]
dependencies = []

[[modules]]
id = "tx"
contracts = ["proof:formal/Tx_Contract.thy"]
exports = ["Tx_Contract.tx_preserves_clean_release_spec"]
private = ["proof:formal/Tx_Proof.thy"]
dependencies = ["lock"]
""",
            encoding="utf-8",
        )
        lock_contract = self.ws.proof / "formal" / "Lock_Contract.thy"
        lock_contract.write_text(
            lock_contract.read_text(encoding="utf-8").replace(
                "imports Main", "imports Main Lock_Helper"
            ),
            encoding="utf-8",
        )
        proj = self._load()
        self.assertFalse(proj.problems.ok)
        self.assertTrue(
            any("must not import private theory" in err for err in proj.problems.errors),
            proj.problems.errors,
        )

    def test_private_anchor_without_contract_predicate_locks_anchor_theory_in_governed_boundary(self) -> None:
        obl_file = self.ws.proof / "assurance" / "obligations.toml"
        obl_file.write_text(
            obl_file.read_text(encoding="utf-8").replace(
                'contract_predicate = "Tx_Contract.tx_preserves_clean_release_spec"\n', ""
            ),
            encoding="utf-8",
        )
        proj = self._load()
        self.assertTrue(proj.problems.ok, proj.problems.errors)
        gov = proj.governed_projection()
        self.assertIn("proof:formal/Tx_Proof.thy", gov["files"])

    def test_axiomatization_and_sorry_and_bad_root_are_rejected(self) -> None:
        tx_proof = self.ws.proof / "formal" / "Tx_Proof.thy"
        tx_proof.write_text(
            """theory Tx_Proof
  imports Tx_Contract
begin

(* nested (* comment *) with sorry and ML *)
definition str_lit :: string where "str_lit = ''(* sorry ML axiomatization''"

axiomatization where bad_ax: "tx_preserves_clean_release_spec"

theorem tx_preserves_clean_release:
  "tx_preserves_clean_release_spec"
  sorry

end
""",
            encoding="utf-8",
        )
        root_file = self.ws.proof / "formal" / "ROOT"
        root_file.write_text(
            "session Golden_Tx = HOL +\n  options [quick_and_dirty = true]\n  theories Lock_Contract Tx_Contract Tx_Proof\n",
            encoding="utf-8",
        )
        proj = self._load()
        self.assertFalse(proj.problems.ok)
        joined = "\n".join(proj.problems.errors)
        self.assertIn("sorry", joined)
        self.assertIn("axiomatization", joined)
        self.assertIn("quick_and_dirty", joined)

    def test_string_literal_with_comment_opener_does_not_corrupt_scanner(self) -> None:
        tx_proof = self.ws.proof / "formal" / "Tx_Proof.thy"
        orig = tx_proof.read_text(encoding="utf-8")
        tx_proof.write_text(
            orig.replace(
                "begin\n",
                'begin\n\ndefinition benign :: "char list" where "benign = \'\'(* sorry\'\'"\n',
            ),
            encoding="utf-8",
        )
        proj = self._load()
        self.assertTrue(proj.problems.ok, proj.problems.errors)

    def test_governed_digest_ignores_private_proof_refactor_but_tracks_contracts_and_harnesses(self) -> None:
        before = canonical_sha256(self._load().governed_projection())

        # Refactoring private proof theory must NOT change governed_sha256
        tx_proof = self.ws.proof / "formal" / "Tx_Proof.thy"
        tx_proof.write_text(
            tx_proof.read_text(encoding="utf-8") + "\nlemma private_helper: \"True\" by simp\n",
            encoding="utf-8",
        )
        after_private = canonical_sha256(self._load().governed_projection())
        self.assertEqual(before, after_private)

        # Editing governed contract MUST change governed_sha256
        tx_contract = self.ws.proof / "formal" / "Tx_Contract.thy"
        tx_contract.write_text(
            tx_contract.read_text(encoding="utf-8") + "\n(* contract note *)\n",
            encoding="utf-8",
        )
        after_contract = canonical_sha256(self._load().governed_projection())
        self.assertNotEqual(before, after_contract)

        # Editing CBMC harness MUST change governed_sha256
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        harness.write_text(
            harness.read_text(encoding="utf-8") + "\n/* harness comment */\n",
            encoding="utf-8",
        )
        after_harness = canonical_sha256(self._load().governed_projection())
        self.assertNotEqual(after_contract, after_harness)

    def test_c_contract_header_purity_sealing_and_entry_assert_call_guard(self) -> None:
        contracts_dir = self.ws.proof / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        (contracts_dir / "lock_priv.h").write_text("#define PRIV_MAGIC 1\n", encoding="utf-8")
        (contracts_dir / "bad_spec.h").write_text(
            '#include "lock_priv.h"\n'
            "static inline int step(int x) {\n"
            "    __CPROVER_assume(x > 0);\n"
            "    while (x > 10) { x--; }\n"
            "    return x;\n"
            "}\n",
            encoding="utf-8",
        )
        (self.ws.proof / "assurance" / "modules.toml").write_text(
            """schema_version = 1

[[modules]]
id = "lock"
contracts = ["proof:contracts/bad_spec.h", "proof:formal/Lock_Contract.thy"]
exports = ["Lock_Contract.acquire_establishes_owner", "Lock_Contract.final_release_clears_owner"]
private = ["proof:contracts/lock_priv.h"]
dependencies = []

[[modules]]
id = "tx"
contracts = ["proof:formal/Tx_Contract.thy"]
exports = ["Tx_Contract.tx_preserves_clean_release_spec"]
private = ["proof:formal/Tx_Proof.thy"]
dependencies = ["lock"]
""",
            encoding="utf-8",
        )
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        harness.write_text(
            harness.read_text(encoding="utf-8").replace(
                "assert(g_spin_held == 0);",
                "assert(platform_current_vcpu() >= 0);",
            ),
            encoding="utf-8",
        )
        proj = self._load()
        self.assertFalse(proj.problems.ok)
        joined = "\n".join(proj.problems.errors)
        self.assertIn("__CPROVER_assume", joined)
        self.assertIn("contains 'while'", joined)
        self.assertIn("must not #include private header", joined)
        self.assertIn("calls function 'platform_current_vcpu(...)' directly inside assert", joined)

    def test_unowned_local_header_and_helper_assert_call_are_rejected(self) -> None:
        shims_dir = self.ws.proof / "c_shims"
        shims_dir.mkdir(parents=True, exist_ok=True)
        (shims_dir / "arch_irq.h").write_text("#define SHIM_IRQ 1\n", encoding="utf-8")

        # Unowned header outside proof:c_shims/ must fail local closure check
        rogue_hdr = self.ws.proof / "harnesses" / "rogue_helper.h"
        rogue_hdr.write_text("#define ROGUE 1\n", encoding="utf-8")

        # Nested call inside assert(...) in a non-entry static helper must also be caught
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        harness.write_text(
            "static void helper_check(void) { assert(platform_current_vcpu() > 0U); }\n"
            + harness.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        proj = self._load()
        self.assertFalse(proj.problems.ok)
        joined = "\n".join(proj.problems.errors)
        self.assertIn(
            "unowned local C header 'proof:harnesses/rogue_helper.h' is not declared in modules.toml",
            joined,
        )
        self.assertNotIn("c_shims/arch_irq.h", joined)
        self.assertIn("function 'helper_check' calls function 'platform_current_vcpu(...)'", joined)


if __name__ == "__main__":
    unittest.main()
