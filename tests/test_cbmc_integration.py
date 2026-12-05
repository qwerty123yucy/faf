"""End-to-end real CBMC + GCC integration and negative boundary gate tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from faf.cli import main as faf_main
from faf.errors import AssuranceError
from faf.runner import ProcessRunner
from faf.schema_json import load_json

from support import GoldenWorkspace, REPO_ROOT


class CbmcIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = GoldenWorkspace(cbmc_only=True)
        self._out_tmp = tempfile.TemporaryDirectory(prefix="faf-cbmc-out-")
        self.out_dir = Path(self._out_tmp.name)

    def tearDown(self) -> None:
        self._out_tmp.cleanup()
        self.ws.close()

    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "tools" / "faf.py"), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            check=False,
        )

    def test_faf_priv_blocks_cross_module_field_invasion_in_gcc(self) -> None:
        tx_c = self.ws.impl / "src" / "tx_mgr.c"
        orig = tx_c.read_text(encoding="utf-8")
        tx_c.write_text(
            orig.replace("if (!ctx) {", "if (!ctx) {\n        ctx->lock.owner = 99U;"),
            encoding="utf-8",
        )
        cc_res = subprocess.run(
            [
                "gcc",
                "-fsyntax-only",
                f"-I{self.ws.impl / 'include'}",
                str(tx_c),
            ],
            text=True,
            capture_output=True,
        )
        self.assertNotEqual(cc_res.returncode, 0)
        self.assertIn("owner", cc_res.stderr)
        tx_c.write_text(orig, encoding="utf-8")

    def test_full_run_audit_release_verify_derived_refactor_and_governance_gate(self) -> None:
        # 1. Working-tree 'faf run' across all 3 golden CBMC obligations
        run_res = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--json",
        )
        self.assertEqual(run_res.returncode, 0, run_res.stderr + run_res.stdout)
        run_json = json.loads(run_res.stdout)
        self.assertTrue(run_json["ok"])
        self.assertEqual(len(run_json["results"]), 3)

        # 2. Measure CBMC policy and run 'faf release'
        policy_path = self.out_dir / "cbmc.toml"
        self.assertEqual(
            faf_main(
                [
                    "measure-cbmc",
                    "--id",
                    "test-cbmc",
                    "--runtime-id",
                    "test-linux-arm64",
                    "--output",
                    str(policy_path),
                ]
            ),
            0,
        )

        bundle1 = self.out_dir / "release1.json"
        artifacts = self.out_dir / "artifacts"
        rel_res = self._run_cli(
            "release",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--trust",
            str(policy_path),
            "--artifacts",
            str(artifacts),
            "--bundle",
            str(bundle1),
        )
        self.assertEqual(rel_res.returncode, 0, rel_res.stderr)

        # 3. Verify bundle + artifacts offline, and confirm ATTESTED audit state
        ver_res = self._run_cli(
            "verify",
            "--bundle",
            str(bundle1),
            "--artifacts",
            str(artifacts),
        )
        self.assertEqual(ver_res.returncode, 0, ver_res.stderr)

        aud_att = json.loads(
            self._run_cli(
                "audit",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--bundle",
                str(bundle1),
                "--json",
            ).stdout
        )
        self.assertEqual(aud_att["attestation_counts"], {"attested": 3})

        # 4. Derived change (bumping unwind + adding comment in anchored harness) requires NO governance_note!
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        obl_path.write_text(
            obl_path.read_text(encoding="utf-8").replace("unwind = 2", "unwind = 3", 1),
            encoding="utf-8",
        )
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        harness.write_text(
            harness.read_text(encoding="utf-8") + "\n/* derived harness note */\n",
            encoding="utf-8",
        )
        self.ws.commit_proof("derived unwind and harness comment")

        bundle_derived = self.out_dir / "release_derived.json"
        rel_derived = self._run_cli(
            "release",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--trust",
            str(policy_path),
            "--artifacts",
            str(self.out_dir / "artifacts_derived"),
            "--bundle",
            str(bundle_derived),
            "--parent",
            str(bundle1),
        )
        self.assertEqual(rel_derived.returncode, 0, rel_derived.stderr)

        # 5. Modifying governed contract header MUST require --governance-note
        c_contract = self.ws.proof / "contracts" / "lock_contract.h"
        c_contract.write_text(
            c_contract.read_text(encoding="utf-8") + "\n/* governed contract update */\n",
            encoding="utf-8",
        )
        self.ws.commit_proof("touch governed contract")

        bundle2_bad = self.out_dir / "release2_bad.json"
        rel2_bad = self._run_cli(
            "release",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--trust",
            str(policy_path),
            "--artifacts",
            str(artifacts),
            "--bundle",
            str(bundle2_bad),
            "--parent",
            str(bundle_derived),
        )
        self.assertNotEqual(rel2_bad.returncode, 0)
        self.assertIn("governance_note", rel2_bad.stderr)

        bundle2_ok = self.out_dir / "release2_ok.json"
        rel2_ok = self._run_cli(
            "release",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--trust",
            str(policy_path),
            "--artifacts",
            str(self.out_dir / "artifacts2"),
            "--bundle",
            str(bundle2_ok),
            "--parent",
            str(bundle_derived),
            "--governance-note",
            "Reviewed contract comment clarification.",
        )
        self.assertEqual(rel2_ok.returncode, 0, rel2_ok.stderr)

        # Auditing against a 3rd-generation child bundle works without needing ancestors
        aud_gen3 = json.loads(
            self._run_cli(
                "audit",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--bundle",
                str(bundle2_ok),
                "--json",
            ).stdout
        )
        self.assertEqual(aud_gen3["attestation_counts"], {"attested": 3})

        # Tampering with bundle payload is rejected
        tampered = load_json(bundle2_ok)
        tampered["payload"]["governance_note"] = "forged"
        tampered_path = self.out_dir / "tampered.json"
        tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
        ver_tampered = self._run_cli(
            "verify", "--bundle", str(tampered_path), "--parent", str(bundle_derived)
        )
        self.assertNotEqual(ver_tampered.returncode, 0)

    def test_assume_guarantee_dual_stub_catches_missing_caller_error_handling(self) -> None:
        # If tx_mgr.c ignores counter_lock_try_acquire failure (e.g. contention -1 or saturation -2),
        # the over-approximating FAF_STUB_LOCK stub catches the unlocked critical section & release!
        tx_c = self.ws.impl / "src" / "tx_mgr.c"
        orig = tx_c.read_text(encoding="utf-8")
        tx_c.write_text(
            orig.replace("if (acq_rc != 0) {\n        return acq_rc;\n    }", "(void)acq_rc;"),
            encoding="utf-8",
        )
        res = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--obligation",
            "OBL-TX-MGR-C",
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("CBMC verification failed for OBL-TX-MGR-C", res.stderr)
        tx_c.write_text(orig, encoding="utf-8")

    def test_partitioned_witness_gate_catches_harness_precondition_overconstraint_and_dropped_call(
        self,
    ) -> None:
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        orig_h = harness.read_text(encoding="utf-8")

        # 1. Over-constraining harness so UINT32_MAX saturation is never reached fails 'saturated' witness!
        harness.write_text(
            orig_h.replace(
                "FAF_ASSUME(g_current_vcpu >= 1U);",
                "FAF_ASSUME(g_current_vcpu >= 1U && pre.depth < 5U);",
            ),
            encoding="utf-8",
        )
        res_wit = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--obligation",
            "OBL-LOCK-BOUNDED-C",
        )
        self.assertNotEqual(res_wit.returncode, 0)
        self.assertIn("saturated", res_wit.stderr)

        # 2. Omitting calls to contract_header assertions in harness is rejected!
        harness.write_text(
            "#include <assert.h>\n"
            "#define FAF_PRIV_COUNTER_LOCK 1\n"
            '#include "lock_contract.h"\n'
            "uint32_t platform_current_vcpu(void) { return 1U; }\n"
            "void platform_spin_acquire(void) {}\n"
            "void platform_spin_release(void) {}\n"
            "void verify_counter_lock(void) {\n"
            "    struct counter_lock lk = {0U, 0U};\n"
            "    int rc = counter_lock_try_acquire(&lk);\n"
            "    assert(rc == 0);\n"
            "}\n",
            encoding="utf-8",
        )
        res_bypass = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--obligation",
            "OBL-LOCK-BOUNDED-C",
        )
        self.assertNotEqual(res_bypass.returncode, 0)
        self.assertIn("contract_header", res_bypass.stderr)
        harness.write_text(orig_h, encoding="utf-8")

    def test_macro_hidden_loop_and_self_stubbing_are_blocked_by_preprocessor_gate(self) -> None:
        # 1. Hiding a loop behind a macro in a private header or shim and expanding it in a contract header
        shims_dir = self.ws.proof / "c_shims"
        shims_dir.mkdir(parents=True, exist_ok=True)
        (shims_dir / "sneaky_macro.h").write_text(
            "#define SNEAKY_SPIN(x) while ((x) > 0U) { (x)--; }\n",
            encoding="utf-8",
        )
        c_hdr = self.ws.proof / "contracts" / "lock_contract.h"
        orig_c = c_hdr.read_text(encoding="utf-8")
        c_hdr.write_text(
            '#include "sneaky_macro.h"\n'
            + orig_c.replace(
                "return (s.depth == 0U) == (s.owner == 0U);",
                "uint32_t tmp = 0U; SNEAKY_SPIN(tmp); return (s.depth == 0U) == (s.owner == 0U);",
            ),
            encoding="utf-8",
        )
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        orig_obl = obl_path.read_text(encoding="utf-8")
        obl_path.write_text(
            orig_obl.replace(
                'includes = ["proof:contracts", "impl:include"]',
                'includes = ["proof:c_shims", "proof:contracts", "impl:include"]',
                1,
            ),
            encoding="utf-8",
        )
        res_loop = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--obligation",
            "OBL-LOCK-BOUNDED-C",
        )
        self.assertNotEqual(res_loop.returncode, 0)
        self.assertIn("preprocessed C contract header", res_loop.stderr)
        c_hdr.write_text(orig_c, encoding="utf-8")
        shutil_sneaky = shims_dir / "sneaky_macro.h"
        shutil_sneaky.unlink()

        # 2. Module attempting to enable its own FAF_STUB_LOCK during self-verification is rejected!
        obl_path.write_text(
            orig_obl.replace("defines = []", 'defines = ["FAF_STUB_LOCK=1"]', 2),
            encoding="utf-8",
        )
        res_self_stub = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--obligation",
            "OBL-LOCK-INDUCTIVE",
        )
        self.assertNotEqual(res_self_stub.returncode, 0)
        self.assertIn("pure/self-verification mode", res_self_stub.stderr)
        obl_path.write_text(orig_obl, encoding="utf-8")

    def test_missing_external_body_undeclared_stub_and_impl_assume_are_rejected(self) -> None:
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        orig_obl = obl_path.read_text(encoding="utf-8")
        obl_path.write_text(orig_obl.replace('  "platform_spin_release",\n', ""), encoding="utf-8")
        res1 = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--obligation",
            "OBL-LOCK-BOUNDED-C",
        )
        self.assertNotEqual(res1.returncode, 0)
        self.assertIn("not declared in 'stubs'", res1.stderr)
        obl_path.write_text(orig_obl, encoding="utf-8")

        impl_c = self.ws.impl / "src" / "counter_lock.c"
        orig_impl = impl_c.read_text(encoding="utf-8")
        impl_c.write_text(
            "void __CPROVER_assume(_Bool c);\n"
            + orig_impl.replace(
                "platform_spin_acquire();",
                "__CPROVER_assume(lk->depth < 10U);\n    platform_spin_acquire();",
                1,
            ),
            encoding="utf-8",
        )
        res2 = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--obligation",
            "OBL-LOCK-BOUNDED-C",
        )
        self.assertNotEqual(res2.returncode, 0)
        self.assertIn("contains __CPROVER_assume", res2.stderr)
        impl_c.write_text(orig_impl, encoding="utf-8")

    def test_faf_equiv_catches_dropped_quirk_global_mutation_and_supports_intended_diff(self) -> None:
        eq_harness = self.out_dir / "equiv_lock.c"
        eq_harness.write_text(
            "#define FAF_PRIV_COUNTER_LOCK 1\n"
            '#include "faf_contract.h"\n'
            '#include "counter_lock.h"\n'
            "static uint32_t g_vcpu;\n"
            "static int g_spin;\n"
            "uint32_t platform_current_vcpu(void) { return g_vcpu; }\n"
            "void platform_spin_acquire(void) { g_spin++; }\n"
            "void platform_spin_release(void) { g_spin--; }\n"
            "int faf_old_counter_lock_try_acquire(struct counter_lock *lk);\n"
            "void check_lock_equiv(void) {\n"
            "    g_vcpu = nondet_faf_u32();\n"
            "    FAF_ASSUME(g_vcpu >= 1U);\n"
            "    struct counter_lock a = {nondet_faf_u32(), nondet_faf_u32()};\n"
            "    FAF_ASSUME((a.depth == 0U) == (a.owner == 0U));\n"
            "    struct counter_lock b = a;\n"
            "    int rc_old = faf_old_counter_lock_try_acquire(&a);\n"
            "    int rc_new = counter_lock_try_acquire(&b);\n"
            '    FAF_CHECK("equiv_out", rc_old == rc_new && a.owner == b.owner && a.depth == b.depth);\n'
            "}\n",
            encoding="utf-8",
        )

        impl_c = self.ws.impl / "src" / "counter_lock.c"
        orig_c = impl_c.read_text(encoding="utf-8")
        # 1. Pure structural refactoring (extracting pure lock-interior decision) passes faf equiv
        impl_c.write_text(
            "#define FAF_PRIV_COUNTER_LOCK 1\n"
            '#include "counter_lock.h"\n'
            "static int decide_acquire(struct counter_lock *lk, uint32_t self) {\n"
            "    if (lk->depth == 0U) { lk->owner = self; lk->depth = 1U; return 0; }\n"
            "    if (lk->owner != self) { return -1; }\n"
            "    if (lk->depth == UINT32_MAX) { return -2; }\n"
            "    lk->depth += 1U;\n"
            "    return 0;\n"
            "}\n"
            "int counter_lock_try_acquire(struct counter_lock *lk) {\n"
            "    uint32_t self = platform_current_vcpu();\n"
            "    if (!lk || self == 0U) { return -1; }\n"
            "    platform_spin_acquire();\n"
            "    int rc = decide_acquire(lk, self);\n"
            "    platform_spin_release();\n"
            "    return rc;\n"
            "}\n"
            "int counter_lock_release(struct counter_lock *lk) {\n"
            "    uint32_t self = platform_current_vcpu();\n"
            "    int rc = -1;\n"
            "    if (!lk || self == 0U) { return -1; }\n"
            "    platform_spin_acquire();\n"
            "    if (lk->depth > 0U && lk->owner == self) {\n"
            "        lk->depth -= 1U;\n"
            "        if (lk->depth == 0U) lk->owner = 0U;\n"
            "        rc = 0;\n"
            "    }\n"
            "    platform_spin_release();\n"
            "    return rc;\n"
            "}\n",
            encoding="utf-8",
        )
        ok_eq = self._run_cli(
            "equiv",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--from-obligation",
            "OBL-LOCK-BOUNDED-C",
            "--harness",
            str(eq_harness),
            "--entry",
            "check_lock_equiv",
        )
        self.assertEqual(ok_eq.returncode, 0, ok_eq.stderr + ok_eq.stdout)

        # 2. Dropping a special-case branch (-2 -> -1 at UINT32_MAX) fails faf equiv
        impl_c.write_text(
            impl_c.read_text(encoding="utf-8").replace("return -2;", "return -1;"),
            encoding="utf-8",
        )
        bad_eq = self._run_cli(
            "equiv",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--from-obligation",
            "OBL-LOCK-BOUNDED-C",
            "--harness",
            str(eq_harness),
            "--entry",
            "check_lock_equiv",
        )
        self.assertNotEqual(bad_eq.returncode, 0)
        self.assertIn("behavioral divergence detected", bad_eq.stderr)

        # 3. Guarding an intentional change behind explicit intended_diff(...) with witnesses passes!
        eq_diff = self.out_dir / "equiv_diff.c"
        eq_diff.write_text(
            "#define FAF_PRIV_COUNTER_LOCK 1\n"
            '#include "faf_contract.h"\n'
            '#include "counter_lock.h"\n'
            "static uint32_t g_vcpu;\n"
            "uint32_t platform_current_vcpu(void) { return g_vcpu; }\n"
            "void platform_spin_acquire(void) {}\n"
            "void platform_spin_release(void) {}\n"
            "int faf_old_counter_lock_try_acquire(struct counter_lock *lk);\n"
            "static inline _Bool intended_diff(struct counter_lock pre, uint32_t self) {\n"
            "    return pre.owner == self && pre.depth == UINT32_MAX;\n"
            "}\n"
            "void check_lock_diff(void) {\n"
            "    g_vcpu = nondet_faf_u32();\n"
            "    FAF_ASSUME(g_vcpu >= 1U);\n"
            "    struct counter_lock pre = {nondet_faf_u32(), nondet_faf_u32()};\n"
            "    FAF_ASSUME((pre.depth == 0U) == (pre.owner == 0U));\n"
            "    struct counter_lock a = pre;\n"
            "    struct counter_lock b = pre;\n"
            "    int rc_old = faf_old_counter_lock_try_acquire(&a);\n"
            "    int rc_new = counter_lock_try_acquire(&b);\n"
            "    _Bool is_diff = intended_diff(pre, g_vcpu);\n"
            "    if (is_diff) {\n"
            '        FAF_CHECK("diff_domain", rc_old == -2 && rc_new == -1 && b.depth == UINT32_MAX);\n'
            "    } else {\n"
            '        FAF_CHECK("preserved_domain", rc_old == rc_new && a.owner == b.owner && a.depth == b.depth);\n'
            "    }\n"
            '    FAF_WITNESS("hit_intended_diff", is_diff);\n'
            '    FAF_WITNESS("hit_preserved", !is_diff);\n'
            "}\n",
            encoding="utf-8",
        )
        ok_diff = self._run_cli(
            "equiv",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--from-obligation",
            "OBL-LOCK-BOUNDED-C",
            "--harness",
            str(eq_diff),
            "--entry",
            "check_lock_diff",
        )
        self.assertEqual(ok_diff.returncode, 0, ok_diff.stderr + ok_diff.stdout)
        impl_c.write_text(orig_c, encoding="utf-8")

    def test_runner_timeout_and_concurrent_runs_do_not_interfere(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faf-runner-") as tmp:
            runner = ProcessRunner(Path(tmp) / "home")
            timed_out = runner.run(
                [sys.executable, "-c", "import time; time.sleep(5)"],
                cwd=Path(tmp),
                timeout_seconds=1,
            )
            self.assertEqual(timed_out.status, "timeout")

        def invoke(_: int) -> int:
            return self._run_cli(
                "run",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--obligation",
                "OBL-LOCK-INDUCTIVE",
                "--json",
            ).returncode

        with ThreadPoolExecutor(max_workers=3) as pool:
            codes = list(pool.map(invoke, range(3)))
        self.assertEqual(codes, [0, 0, 0])

    def test_dual_stub_caller_view_typecheck_and_uncommitted_faf_priv_equiv(self) -> None:
        # 1. Breaking `#ifdef FAF_STUB_LOCK` (e.g. bypassing FAF_PRIV and touching lk->owner directly)
        #    is caught during leaf OBL-LOCK-BOUNDED-C verification before any caller consumes it!
        c_hdr = self.ws.proof / "contracts" / "lock_contract.h"
        orig_c = c_hdr.read_text(encoding="utf-8")
        c_hdr.write_text(
            orig_c.replace(
                "uint32_t self = pre.owner;",
                "uint32_t self = lk->owner;",
            ),
            encoding="utf-8",
        )
        bad_stub = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--obligation",
            "OBL-LOCK-BOUNDED-C",
        )
        self.assertNotEqual(bad_stub.returncode, 0)
        self.assertIn("dual caller stub '#ifdef FAF_STUB_LOCK'", bad_stub.stderr)
        c_hdr.write_text(orig_c, encoding="utf-8")

        # 2. Introducing a new FAF_PRIV_<MOD> guard in a header + .c file in a single uncommitted
        #    working-tree step (where HEAD lacked `#define FAF_PRIV_<MOD> 1`) passes `faf equiv --base HEAD`,
        #    whereas passing a single-version contract harness (never calling `faf_old_*`) is rejected!
        vacuous_single_ver = self._run_cli(
            "equiv",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--from-obligation",
            "OBL-LOCK-BOUNDED-C",
            "--harness",
            str(self.ws.proof / "harnesses" / "counter_lock_harness.c"),
            "--entry",
            "verify_counter_lock",
        )
        self.assertNotEqual(vacuous_single_ver.returncode, 0)
        self.assertIn("does not call any baseline 'faf_old_*' function", vacuous_single_ver.stderr)
        hdr_p = self.ws.impl / "include" / "counter_lock.h"
        src_p = self.ws.impl / "src" / "counter_lock.c"
        orig_hdr = hdr_p.read_text(encoding="utf-8")
        orig_src = src_p.read_text(encoding="utf-8")
        hdr_p.write_text(
            orig_hdr.replace("FAF_PRIV_COUNTER_LOCK", "FAF_PRIV_RENAMED_LOCK"),
            encoding="utf-8",
        )
        src_p.write_text(
            orig_src.replace("FAF_PRIV_COUNTER_LOCK", "FAF_PRIV_RENAMED_LOCK"),
            encoding="utf-8",
        )
        eq_har = self.out_dir / "equiv_priv.c"
        eq_har.write_text(
            "#define FAF_PRIV_RENAMED_LOCK 1\n"
            '#include "faf_contract.h"\n'
            '#include "counter_lock.h"\n'
            "static uint32_t g_vcpu;\n"
            "uint32_t platform_current_vcpu(void) { return g_vcpu; }\n"
            "void platform_spin_acquire(void) {}\n"
            "void platform_spin_release(void) {}\n"
            "int faf_old_counter_lock_try_acquire(struct counter_lock *lk);\n"
            "void check_priv_equiv(void) {\n"
            "    g_vcpu = nondet_faf_u32();\n"
            "    FAF_ASSUME(g_vcpu >= 1U);\n"
            "    struct counter_lock pre = {nondet_faf_u32(), nondet_faf_u32()};\n"
            "    FAF_ASSUME((pre.depth == 0U) == (pre.owner == 0U));\n"
            "    struct counter_lock a = pre;\n"
            "    struct counter_lock b = pre;\n"
            "    int rc_old = faf_old_counter_lock_try_acquire(&a);\n"
            "    int rc_new = counter_lock_try_acquire(&b);\n"
            '    FAF_CHECK("same_behavior", rc_old == rc_new && a.owner == b.owner && a.depth == b.depth);\n'
            '    FAF_WITNESS("acquired", rc_new == 0);\n'
            "}\n",
            encoding="utf-8",
        )
        ok_eq = self._run_cli(
            "equiv",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--from-obligation",
            "OBL-LOCK-BOUNDED-C",
            "--harness",
            str(eq_har),
            "--entry",
            "check_priv_equiv",
        )
        self.assertEqual(ok_eq.returncode, 0, ok_eq.stderr + ok_eq.stdout)

        # 3. Repeatable --entry slices per-function equivalence checks cleanly in one command
        eq_multi = self.out_dir / "equiv_multi.c"
        eq_multi.write_text(
            "#define FAF_PRIV_RENAMED_LOCK 1\n"
            '#include "faf_contract.h"\n'
            '#include "counter_lock.h"\n'
            "static uint32_t g_vcpu;\n"
            "uint32_t platform_current_vcpu(void) { return g_vcpu; }\n"
            "void platform_spin_acquire(void) {}\n"
            "void platform_spin_release(void) {}\n"
            "int faf_old_counter_lock_try_acquire(struct counter_lock *lk);\n"
            "int faf_old_counter_lock_release(struct counter_lock *lk);\n"
            "void equiv_acquire_slice(void) {\n"
            "    g_vcpu = nondet_faf_u32();\n"
            "    FAF_ASSUME(g_vcpu >= 1U);\n"
            "    struct counter_lock pre = {nondet_faf_u32(), nondet_faf_u32()};\n"
            "    FAF_ASSUME((pre.depth == 0U) == (pre.owner == 0U));\n"
            "    struct counter_lock a = pre, b = pre;\n"
            "    int r1 = faf_old_counter_lock_try_acquire(&a);\n"
            "    int r2 = counter_lock_try_acquire(&b);\n"
            '    FAF_CHECK("acq_eq", r1 == r2 && a.owner == b.owner && a.depth == b.depth);\n'
            "}\n"
            "void equiv_release_slice(void) {\n"
            "    g_vcpu = nondet_faf_u32();\n"
            "    FAF_ASSUME(g_vcpu >= 1U);\n"
            "    struct counter_lock pre = {nondet_faf_u32(), nondet_faf_u32()};\n"
            "    FAF_ASSUME((pre.depth == 0U) == (pre.owner == 0U));\n"
            "    struct counter_lock a = pre, b = pre;\n"
            "    int r1 = faf_old_counter_lock_release(&a);\n"
            "    int r2 = counter_lock_release(&b);\n"
            '    FAF_CHECK("rel_eq", r1 == r2 && a.owner == b.owner && a.depth == b.depth);\n'
            "}\n",
            encoding="utf-8",
        )
        ok_multi = self._run_cli(
            "equiv",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--from-obligation",
            "OBL-LOCK-BOUNDED-C",
            "--harness",
            str(eq_multi),
            "--entry",
            "equiv_acquire_slice",
            "--entry",
            "equiv_release_slice",
        )
        self.assertEqual(ok_multi.returncode, 0, ok_multi.stderr + ok_multi.stdout)
        self.assertIn("equiv_acquire_slice,equiv_release_slice", ok_multi.stdout)

        hdr_p.write_text(orig_hdr, encoding="utf-8")
        src_p.write_text(orig_src, encoding="utf-8")

    def test_targeted_run_executes_open_obligation_without_including_in_batch(self) -> None:
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        orig_obl = obl_path.read_text(encoding="utf-8")
        try:
            obl_path.write_text(
                orig_obl.replace(
                    'id = "OBL-TX-MGR-C"\nintents = ["INTENT-LOCK-SAFETY"]\nmodule = "tx"\ntier = "bounded-c"\nstatus = "verified"',
                    'id = "OBL-TX-MGR-C"\nintents = ["INTENT-LOCK-SAFETY"]\nmodule = "tx"\ntier = "bounded-c"\nstatus = "open"\nblocker = "implementation"\nreason = "Candidate obligation under development"',
                ),
                encoding="utf-8",
            )
            # 1. Explicit --obligation OBL-TX-MGR-C executes the governed CBMC adapter even while status='open'
            targeted = self._run_cli(
                "run",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--obligation",
                "OBL-TX-MGR-C",
            )
            self.assertEqual(targeted.returncode, 0, targeted.stderr + targeted.stdout)
            self.assertIn("OBL-TX-MGR-C [impl-c:open]: ok", targeted.stdout)
            self.assertIn("promote to status='verified'", targeted.stdout)

            # 2. Batch `faf run --adapter cbmc.v1` only runs active verified/refuted obligations (OBL-LOCK-BOUNDED-C)
            batch = self._run_cli(
                "run",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--adapter",
                "cbmc.v1",
            )
            self.assertEqual(batch.returncode, 0, batch.stderr + batch.stdout)
            self.assertIn("OBL-LOCK-BOUNDED-C", batch.stdout)
            self.assertNotIn("OBL-TX-MGR-C", batch.stdout)
        finally:
            obl_path.write_text(orig_obl, encoding="utf-8")

    def test_multi_entry_cbmc_slices_preserve_governed_digest_and_aggregate_witnesses(self) -> None:
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        har_path = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        orig_obl = obl_path.read_text(encoding="utf-8")
        orig_har = har_path.read_text(encoding="utf-8")
        try:
            har_path.write_text(
                "#define FAF_PRIV_COUNTER_LOCK 1\n"
                "#include <assert.h>\n"
                "#include <stdint.h>\n"
                '#include "lock_contract.h"\n'
                "static uint32_t g_current_vcpu;\n"
                "static int g_spin_held;\n"
                "uint32_t platform_current_vcpu(void) { return g_current_vcpu; }\n"
                "void platform_spin_acquire(void) { assert(g_spin_held == 0); g_spin_held = 1; }\n"
                "void platform_spin_release(void) { assert(g_spin_held == 1); g_spin_held = 0; }\n"
                "static void scen_acquire(void) {\n"
                "    struct counter_lock lk = {nondet_faf_u32(), nondet_faf_u32()};\n"
                "    g_current_vcpu = nondet_faf_u32();\n"
                "    g_spin_held = 0;\n"
                "    lock_spec_state_t pre = lock_spec_read(&lk);\n"
                "    FAF_ASSUME(lock_spec_inv(pre));\n"
                "    FAF_ASSUME(g_current_vcpu >= 1U);\n"
                "    int rc = counter_lock_try_acquire(&lk);\n"
                '    FAF_CHECK("spin_balanced_acq", g_spin_held == 0);\n'
                "    lock_spec_state_t post = lock_spec_read(&lk);\n"
                "    lock_contract_check_try_acquire(pre, g_current_vcpu, post, rc);\n"
                "}\n"
                "static void scen_release(void) {\n"
                "    struct counter_lock lk = {nondet_faf_u32(), nondet_faf_u32()};\n"
                "    g_current_vcpu = nondet_faf_u32();\n"
                "    g_spin_held = 0;\n"
                "    lock_spec_state_t pre = lock_spec_read(&lk);\n"
                "    FAF_ASSUME(lock_spec_inv(pre));\n"
                "    FAF_ASSUME(g_current_vcpu >= 1U);\n"
                "    int rc = counter_lock_release(&lk);\n"
                '    FAF_CHECK("spin_balanced_rel", g_spin_held == 0);\n'
                "    lock_spec_state_t post = lock_spec_read(&lk);\n"
                "    lock_contract_check_release(pre, g_current_vcpu, post, rc);\n"
                "}\n"
                "void verify_counter_lock(void) { scen_acquire(); scen_release(); }\n",
                encoding="utf-8",
            )
            chk_before = self._run_cli(
                "check",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--json",
            )
            self.assertEqual(chk_before.returncode, 0, chk_before.stderr + chk_before.stdout)
            gov_before = json.loads(chk_before.stdout)["governed_sha256"]

            obl_path.write_text(
                orig_obl.replace(
                    'entry = "verify_counter_lock"',
                    'entries = ["scen_acquire", "scen_release"]',
                ),
                encoding="utf-8",
            )
            chk_after = self._run_cli(
                "check",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--json",
            )
            self.assertEqual(chk_after.returncode, 0, chk_after.stderr + chk_after.stdout)
            gov_after = json.loads(chk_after.stdout)["governed_sha256"]
            self.assertEqual(gov_before, gov_after)

            run_ok = self._run_cli(
                "run",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--obligation",
                "OBL-LOCK-BOUNDED-C",
            )
            self.assertEqual(run_ok.returncode, 0, run_ok.stderr + run_ok.stdout)
            self.assertIn("witnesses 7 satisfied", run_ok.stdout)

            # Single-slice `--entry scen_acquire` succeeds during incremental development even if `scen_release` is not yet written!
            obl_path.write_text(
                orig_obl.replace(
                    'entry = "verify_counter_lock"',
                    'entries = ["scen_acquire", "scen_unwritten_yet"]',
                ),
                encoding="utf-8",
            )
            run_slice = self._run_cli(
                "run",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--obligation",
                "OBL-LOCK-BOUNDED-C",
                "--entry",
                "scen_acquire",
            )
            self.assertEqual(run_slice.returncode, 0, run_slice.stderr + run_slice.stdout)
            self.assertIn("entry-slice run (1/2 entries", run_slice.stdout)

            # Omitting scen_release in full obligation run leaves release witnesses unsatisfied and must fail!
            obl_path.write_text(
                orig_obl.replace(
                    'entry = "verify_counter_lock"',
                    'entries = ["scen_acquire"]',
                ),
                encoding="utf-8",
            )
            run_missing = self._run_cli(
                "run",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--obligation",
                "OBL-LOCK-BOUNDED-C",
            )
            self.assertNotEqual(run_missing.returncode, 0)
            self.assertIn("release_final", run_missing.stderr)
        finally:
            obl_path.write_text(orig_obl, encoding="utf-8")
            har_path.write_text(orig_har, encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
