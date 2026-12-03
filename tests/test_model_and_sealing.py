"""Tests for FAF domain model, single-source C/Isabelle2025-2 sealing, C<->Isabelle bridges, and tightened governed digest."""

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
        self.assertEqual(
            set(proj.obligations),
            {"OBL-LOCK-BOUNDED-C", "OBL-LOCK-INDUCTIVE", "OBL-TX-MGR-C", "OBL-TX-FORMAL"},
        )

    def test_dual_c_and_isabelle_module_requires_bridge_note_and_valid_grounding(self) -> None:
        mod_file = self.ws.proof / "assurance" / "modules.toml"
        orig_mod = mod_file.read_text(encoding="utf-8")
        mod_file.write_text(
            "\n".join(
                ln for ln in orig_mod.splitlines() if not ln.startswith("bridge_note =")
            )
            + "\n",
            encoding="utf-8",
        )
        obl_file = self.ws.proof / "assurance" / "obligations.toml"
        obl_file.write_text(
            obl_file.read_text(encoding="utf-8").replace(
                'grounding = ["OBL-LOCK-BOUNDED-C", "OBL-TX-MGR-C"]',
                'grounding = ["OBL-TX-FORMAL", "OBL-NONEXISTENT"]',
            ),
            encoding="utf-8",
        )
        proj = self._load()
        self.assertFalse(proj.problems.ok)
        joined = "\n".join(proj.problems.errors)
        self.assertIn("without a 'bridge_note'", joined)
        self.assertIn("unknown obligation 'OBL-NONEXISTENT'", joined)
        self.assertIn("must be a 'bounded-c' obligation", joined)

    def test_isabelle2025_2_hol_library_word_and_trusted_sessions_gating(self) -> None:
        lock_thy = self.ws.proof / "formal" / "Lock_Contract.thy"
        orig_thy = lock_thy.read_text(encoding="utf-8")

        # 1. Standard Isabelle2025-2 HOL-Library.Word is allowed by default
        lock_thy.write_text(
            orig_thy.replace("imports Main", 'imports Main "HOL-Library.Word"'),
            encoding="utf-8",
        )
        proj_ok = self._load()
        self.assertTrue(proj_ok.problems.ok, proj_ok.problems.errors)

        # 2. External AFP session (e.g. AutoCorres2) is rejected unless declared in project.toml trusted_sessions
        lock_thy.write_text(
            orig_thy.replace("imports Main", 'imports Main "AutoCorres2.AutoCorres"'),
            encoding="utf-8",
        )
        proj_bad = self._load()
        self.assertFalse(proj_bad.problems.ok)
        self.assertIn("AutoCorres2.AutoCorres", "\n".join(proj_bad.problems.errors))

        # 3. Declaring trusted_sessions = ["AutoCorres2"] in project.toml allows it and locks it in governed_sha256
        proj_toml = self.ws.proof / "assurance" / "project.toml"
        proj_toml.write_text(
            'trusted_sessions = ["AutoCorres2"]\n' + proj_toml.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        proj_afp = self._load()
        self.assertTrue(proj_afp.problems.ok, proj_afp.problems.errors)
        self.assertEqual(proj_afp.governed_projection().get("trusted_sessions"), ["AutoCorres2"])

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
            'theory Lock_Helper\n  imports Main\nbegin\ndefinition h :: bool where "h = True"\nend\n',
            encoding="utf-8",
        )
        mod_path = self.ws.proof / "assurance" / "modules.toml"
        mod_path.write_text(
            mod_path.read_text(encoding="utf-8").replace(
                "private = []", 'private = ["proof:formal/Lock_Helper.thy"]'
            ),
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

    def test_unanchored_isabelle_or_cbmc_obligation_locks_private_proof_or_harness(self) -> None:
        obl_file = self.ws.proof / "assurance" / "obligations.toml"
        obl_file.write_text(
            obl_file.read_text(encoding="utf-8")
            .replace('contract_predicate = "Tx_Contract.tx_preserves_clean_release_spec"\n', "")
            .replace('contract_header = "proof:contracts/lock_contract.h"\n', ""),
            encoding="utf-8",
        )
        proj = self._load()
        self.assertTrue(proj.problems.ok, proj.problems.errors)
        gov = proj.governed_projection()
        self.assertIn("proof:formal/Tx_Proof.thy", gov["files"])
        self.assertIn("proof:harnesses/counter_lock_harness.c", gov["files"])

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

    def test_tightened_governed_digest_ignores_derived_churn_but_locks_contracts_and_assumptions(
        self,
    ) -> None:
        before = canonical_sha256(self._load().governed_projection())

        # 1. Refactoring private Isabelle proof theory must NOT change governed_sha256
        tx_proof = self.ws.proof / "formal" / "Tx_Proof.thy"
        tx_proof.write_text(
            tx_proof.read_text(encoding="utf-8") + '\nlemma private_helper: "True" by simp\n',
            encoding="utf-8",
        )
        self.assertEqual(before, canonical_sha256(self._load().governed_projection()))

        # 2. Adjusting CBMC loop unwind bound or adding helper comments/locals in an anchored harness must NOT change governed_sha256!
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        obl_path.write_text(
            obl_path.read_text(encoding="utf-8").replace("unwind = 2", "unwind = 6"),
            encoding="utf-8",
        )
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        harness.write_text(
            "/* mechanical refactor comment */\n" + harness.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        self.assertEqual(before, canonical_sha256(self._load().governed_projection()))

        # 3. Adding or modifying a precondition assumption in harness.c MUST change governed_sha256!
        harness.write_text(
            harness.read_text(encoding="utf-8").replace(
                "FAF_ASSUME(g_current_vcpu >= 1U);",
                "FAF_ASSUME(g_current_vcpu >= 2U);",
            ),
            encoding="utf-8",
        )
        after_assume = canonical_sha256(self._load().governed_projection())
        self.assertNotEqual(before, after_assume)

        # 4. Editing a governed C contract header MUST change governed_sha256!
        c_contract = self.ws.proof / "contracts" / "lock_contract.h"
        c_contract.write_text(
            c_contract.read_text(encoding="utf-8") + "\n/* contract edit */\n",
            encoding="utf-8",
        )
        after_contract = canonical_sha256(self._load().governed_projection())
        self.assertNotEqual(after_assume, after_contract)

    def test_single_source_c_contract_purity_stub_guard_and_nested_assert_call_guard(self) -> None:
        contracts_dir = self.ws.proof / "contracts"
        (contracts_dir / "lock_priv.h").write_text("#define PRIV_MAGIC 1\n", encoding="utf-8")
        # Assume in #else branch of #ifdef FAF_STUB_LOCK must STILL be rejected as pure-section assume!
        (contracts_dir / "bad_spec.h").write_text(
            '#include "lock_priv.h"\n'
            "#ifdef FAF_STUB_BAD\n"
            "int ok_stub(void) { FAF_ASSUME(1); return 0; }\n"
            "#else\n"
            "static inline int step(int x) {\n"
            "    FAF_ASSUME(x > 0);\n"
            "    for (int i = 0; i < x; i++) {}\n"
            "    return x;\n"
            "}\n"
            "#endif\n",
            encoding="utf-8",
        )
        mod_path = self.ws.proof / "assurance" / "modules.toml"
        mod_path.write_text(
            mod_path.read_text(encoding="utf-8")
            .replace(
                '"proof:contracts/lock_contract.h",',
                '"proof:contracts/lock_contract.h", "proof:contracts/bad_spec.h",',
            )
            .replace("private = []", 'private = ["proof:contracts/lock_priv.h"]'),
            encoding="utf-8",
        )
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        harness.write_text(
            harness.read_text(encoding="utf-8").replace(
                'FAF_CHECK("spin_balanced_after_acquire", g_spin_held == 0);',
                'FAF_CHECK("bad_nested_call", platform_current_vcpu() >= 1U);',
            ),
            encoding="utf-8",
        )
        proj = self._load()
        self.assertFalse(proj.problems.ok)
        joined = "\n".join(proj.problems.errors)
        self.assertIn("outside '#ifdef FAF_STUB_<MODULE>'", joined)
        self.assertIn("contains 'for'", joined)
        self.assertIn("must not #include private header", joined)
        self.assertIn("calls function 'platform_current_vcpu(...)' directly inside assert", joined)

    def test_unowned_local_header_is_rejected_while_c_shims_pass(self) -> None:
        shims_dir = self.ws.proof / "c_shims"
        shims_dir.mkdir(parents=True, exist_ok=True)
        (shims_dir / "arch_irq.h").write_text("#define SHIM_IRQ 1\n", encoding="utf-8")

        rogue_hdr = self.ws.proof / "harnesses" / "rogue_helper.h"
        rogue_hdr.write_text("#define ROGUE 1\n", encoding="utf-8")

        proj = self._load()
        self.assertFalse(proj.problems.ok)
        joined = "\n".join(proj.problems.errors)
        self.assertIn(
            "unowned local C header 'proof:harnesses/rogue_helper.h' is not declared in modules.toml",
            joined,
        )
        self.assertNotIn("c_shims/arch_irq.h", joined)

    def test_cross_module_grounding_requires_bridge_note(self) -> None:
        mod_path = self.ws.proof / "assurance" / "modules.toml"
        orig_mod = mod_path.read_text(encoding="utf-8")
        # Remove bridge_note from tx while keeping lock purely C and tx purely Isabelle:
        # First make lock C-only so only cross-module grounding triggers the bridge_note requirement.
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        tx_thy = self.ws.proof / "formal" / "Tx_Contract.thy"
        tx_proof = self.ws.proof / "formal" / "Tx_Proof.thy"
        tx_thy.write_text(
            "theory Tx_Contract imports Main begin\n"
            'definition tx_ok :: bool where "tx_ok \\<longleftrightarrow> True"\n'
            "end\n",
            encoding="utf-8",
        )
        tx_proof.write_text(
            "theory Tx_Proof imports Tx_Contract begin\n"
            'theorem tx_preserves_clean_release: "tx_ok" unfolding tx_ok_def by simp\n'
            "end\n",
            encoding="utf-8",
        )
        (self.ws.proof / "formal" / "Lock_Contract.thy").unlink()
        mod_path.write_text(
            'schema_version = 1\n\n'
            '[[modules]]\n'
            'id = "lock"\n'
            'contracts = ["proof:contracts/lock_contract.h"]\n'
            'exports = []\n'
            'private = []\n'
            'dependencies = []\n\n'
            '[[modules]]\n'
            'id = "tx-mgr"\n'
            'contracts = ["proof:contracts/tx_contract.h"]\n'
            'exports = []\n'
            'private = []\n'
            'dependencies = ["lock"]\n\n'
            '[[modules]]\n'
            'id = "tx-formal"\n'
            'contracts = ["proof:formal/Tx_Contract.thy"]\n'
            'exports = []\n'
            'private = ["proof:formal/Tx_Proof.thy"]\n'
            'dependencies = []\n',
            encoding="utf-8",
        )
        obl_path.write_text(
            obl_path.read_text(encoding="utf-8").replace(
                "Tx_Contract.tx_preserves_clean_release_spec", "Tx_Contract.tx_ok"
            ),
            encoding="utf-8",
        )
        proj = self._load()
        self.assertFalse(proj.problems.ok)
        self.assertIn("bridge_note", "\n".join(proj.problems.errors))


if __name__ == "__main__":
    unittest.main()
