"""End-to-end real CBMC 6.6.0 integration and negative-gate tests."""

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
        self._out_tmp = tempfile.TemporaryDirectory(prefix="faf8-cbmc-out-")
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

    def test_full_run_audit_release_verify_and_parent_governance_gate(self) -> None:
        # 1. Working-tree 'faf run'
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
        self.assertEqual(len(run_json["results"]), 1)
        self.assertEqual(run_json["results"][0]["evidence"]["mutations"][0]["killed"], True)

        # 2. Measure CBMC policy and run 'faf release'
        policy_path = self.out_dir / "cbmc.toml"
        m_rc = faf_main(
            [
                "measure-cbmc",
                "--id",
                "test-cbmc",
                "--runtime-id",
                "test-linux-arm64",
                "--output",
                str(policy_path),
            ]
        )
        self.assertEqual(m_rc, 0)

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

        # 3. Verify bundle + artifacts offline, and detect artifact tampering
        ver_res = self._run_cli(
            "verify",
            "--bundle",
            str(bundle1),
            "--artifacts",
            str(artifacts),
        )
        self.assertEqual(ver_res.returncode, 0, ver_res.stderr)

        # 4. Modify governed harness, commit, and check parent transition gate requires governance-note
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        harness.write_text(
            harness.read_text(encoding="utf-8") + "\n/* updated governed harness */\n",
            encoding="utf-8",
        )
        self.ws.commit_proof("touch governed harness")

        audit_res = self._run_cli(
            "audit",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--against",
            str(bundle1),
            "--json",
        )
        self.assertEqual(audit_res.returncode, 0, audit_res.stderr)
        audit_data = json.loads(audit_res.stdout)
        self.assertTrue(audit_data["governed_diff"]["changed"])
        self.assertIn(
            "proof:harnesses/counter_lock_harness.c",
            audit_data["governed_diff"]["modified_governed_files"],
        )

        # Release with --parent but WITHOUT --governance-note must fail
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
            str(bundle1),
        )
        self.assertNotEqual(rel2_bad.returncode, 0)
        self.assertIn("governance_note", rel2_bad.stderr)

        # Release WITH --governance-note succeeds
        bundle2_ok = self.out_dir / "release2_ok.json"
        artifacts2 = self.out_dir / "artifacts2"
        rel2_ok = self._run_cli(
            "release",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--trust",
            str(policy_path),
            "--artifacts",
            str(artifacts2),
            "--bundle",
            str(bundle2_ok),
            "--parent",
            str(bundle1),
            "--governance-note",
            "Reviewed harness clarification.",
        )
        self.assertEqual(rel2_ok.returncode, 0, rel2_ok.stderr)

        # Tampering with bundle payload is rejected
        tampered = load_json(bundle2_ok)
        tampered["payload"]["governance_note"] = "forged"
        tampered_path = self.out_dir / "tampered.json"
        tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
        ver_tampered = self._run_cli("verify", "--bundle", str(tampered_path), "--parent", str(bundle1))
        self.assertNotEqual(ver_tampered.returncode, 0)

    def test_vacuous_assumption_is_rejected_by_cover_gate(self) -> None:
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        harness.write_text(
            harness.read_text(encoding="utf-8").replace(
                "__CPROVER_assume(g_current_vcpu >= 1);",
                "__CPROVER_assume(g_current_vcpu >= 1 && g_current_vcpu == 0);",
            ),
            encoding="utf-8",
        )
        res = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("non-vacuity check failed", res.stderr)

    def test_missing_external_body_and_undeclared_stub_are_rejected(self) -> None:
        # 1. Undeclared stub: remove 'platform_spin_release' from declared stubs in obligations.toml
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        orig_obl = obl_path.read_text(encoding="utf-8")
        obl_path.write_text(orig_obl.replace('  "platform_spin_release",\n', ""), encoding="utf-8")
        res1 = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
        )
        self.assertNotEqual(res1.returncode, 0)
        self.assertIn("not declared in 'stubs'", res1.stderr)

        # 2. Missing body: also remove platform_spin_release body from harness
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        harness.write_text(
            harness.read_text(encoding="utf-8").replace(
                "void platform_spin_release(void) {\n    assert(g_spin_held == 1);\n    g_spin_held = 0;\n}",
                "",
            ),
            encoding="utf-8",
        )
        res2 = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
        )
        self.assertNotEqual(res2.returncode, 0)
        self.assertIn("calls unstubbed external functions without bodies", res2.stderr)

    def test_assume_in_implementation_source_is_rejected(self) -> None:
        impl_c = self.ws.impl / "src" / "counter_lock.c"
        impl_c.write_text(
            "void __CPROVER_assume(_Bool c);\n"
            + impl_c.read_text(encoding="utf-8").replace(
                "platform_spin_acquire();",
                "__CPROVER_assume(lk->depth < 10);\n    platform_spin_acquire();",
            ),
            encoding="utf-8",
        )
        res = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("contains __CPROVER_assume", res.stderr)

    def test_surviving_mutation_is_rejected_and_empty_mutations_are_flagged_in_audit(self) -> None:
        # Weakening harness so it never checks UINT32_MAX overflow branch allows mutation to survive
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        harness.write_text(
            harness.read_text(encoding="utf-8").replace(
                "__CPROVER_assume(g_current_vcpu >= 1);",
                "__CPROVER_assume(g_current_vcpu >= 1 && lk.depth < 5);",
            ).replace(
                "    } else if (old_owner == g_current_vcpu && old_depth == UINT32_MAX) {\n"
                "        assert(acq_rc == -2 && lk.owner == old_owner && lk.depth == old_depth);\n",
                "",
            ),
            encoding="utf-8",
        )
        res = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("SURVIVED", res.stderr)

        # Removing mutations makes 'audit' flag fault_sensitivity_unprobed=True
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        obl_text = obl_path.read_text(encoding="utf-8")
        obl_path.write_text(
            obl_text[: obl_text.index("[[obligations.cbmc.mutations]]")].rstrip() + "\n",
            encoding="utf-8",
        )
        audit_res = self._run_cli(
            "audit",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--json",
        )
        self.assertEqual(audit_res.returncode, 0)
        audit_json = json.loads(audit_res.stdout)
        self.assertTrue(audit_json["cbmc_obligations"][0]["fault_sensitivity_unprobed"])

    def test_runner_timeout_and_concurrent_runs_do_not_interfere(self) -> None:
        with tempfile.TemporaryDirectory(prefix="faf8-runner-") as tmp:
            runner = ProcessRunner(Path(tmp) / "home")
            timed_out = runner.run(
                [sys.executable, "-c", "import time; time.sleep(5)"],
                cwd=Path(tmp),
                timeout_seconds=1,
            )
            self.assertEqual(timed_out.status, "timeout")
            self.assertIsNone(timed_out.returncode)
            with self.assertRaises(AssuranceError):
                runner.run(["/nonexistent/faf-binary"], cwd=Path(tmp), timeout_seconds=2)

        # Concurrent 'faf run' invocations on the same workspace use isolated temp dirs safely
        def invoke(_: int) -> int:
            proc = self._run_cli(
                "run",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--json",
            )
            return proc.returncode

        with ThreadPoolExecutor(max_workers=3) as pool:
            codes = list(pool.map(invoke, range(3)))
        self.assertEqual(codes, [0, 0, 0])

    def test_pure_spec_inductive_mode_disable_checks_and_attestation_status(self) -> None:
        contracts_dir = self.ws.proof / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        (contracts_dir / "epoch_spec.h").write_text(
            "#ifndef EPOCH_SPEC_H\n"
            "#define EPOCH_SPEC_H\n"
            "#include <stdint.h>\n"
            "typedef struct { uint32_t epoch; uint32_t active; } proto_state_t;\n"
            "static inline int proto_inv(proto_state_t s) { return s.active <= 1U; }\n"
            "static inline proto_state_t proto_step(proto_state_t s, uint32_t acquire) {\n"
            "    if (acquire && s.active == 0U) { s.active = 1U; s.epoch = s.epoch + 1U; }\n"
            "    else if (!acquire && s.active == 1U) { s.active = 0U; }\n"
            "    return s;\n"
            "}\n"
            "#endif\n",
            encoding="utf-8",
        )
        (self.ws.proof / "harnesses" / "proto_harness.c").write_text(
            '#include "epoch_spec.h"\n'
            "#include <assert.h>\n"
            "uint32_t nondet_u32(void);\n"
            "void verify_proto_inductive(void) {\n"
            "    proto_state_t s = { nondet_u32(), nondet_u32() };\n"
            "    int pre_ok = proto_inv(s);\n"
            "    __CPROVER_assume(pre_ok);\n"
            "    proto_state_t next = proto_step(s, nondet_u32() & 1U);\n"
            "    int post_ok = proto_inv(next);\n"
            "    assert(post_ok);\n"
            "}\n",
            encoding="utf-8",
        )
        (self.ws.proof / "assurance" / "modules.toml").write_text(
            'schema_version = 1\n\n[[modules]]\nid = "lock"\ncontracts = ["proof:contracts/epoch_spec.h"]\n',
            encoding="utf-8",
        )
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        obl_path.write_text(
            obl_path.read_text(encoding="utf-8")
            + '\n[[obligations]]\n'
            'id = "OBL-PROTO-INDUCTIVE"\n'
            'intents = ["INTENT-LOCK-SAFETY"]\n'
            'module = "lock"\n'
            'tier = "bounded-c"\n'
            'status = "verified"\n'
            'adapter = "cbmc.v1"\n'
            'summary = "Single-step inductive invariant over epoch_spec.h with intentional u32 wrap."\n\n'
            '[obligations.cbmc]\n'
            'harness = "proof:harnesses/proto_harness.c"\n'
            'entry = "verify_proto_inductive"\n'
            'sources = []\n'
            'includes = ["proof:contracts"]\n'
            'unwind = 2\n'
            'disable_checks = ["unsigned-overflow"]\n',
            encoding="utf-8",
        )
        self.ws.commit_proof("add pure C spec inductive obligation")

        # Audit without bundle must report UNATTESTED
        aud_unatt = self._run_cli(
            "audit", "--project-root", str(self.ws.proof), "--repo", f"impl={self.ws.impl}", "--json"
        )
        self.assertEqual(aud_unatt.returncode, 0, aud_unatt.stderr)
        aud_unatt_json = json.loads(aud_unatt.stdout)
        self.assertEqual(aud_unatt_json["attestation_counts"].get("unattested"), 2)

        # Release and re-audit WITH --bundle must report ATTESTED, then STALE on edit
        pol = self.out_dir / "pol.toml"
        self.assertEqual(
            faf_main(["measure-cbmc", "--id", "c1", "--runtime-id", "r1", "--output", str(pol)]),
            0,
        )
        bun = self.out_dir / "rel_proto.json"
        arts = self.out_dir / "arts_proto"
        rel = self._run_cli(
            "release",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--trust",
            str(pol),
            "--artifacts",
            str(arts),
            "--bundle",
            str(bun),
        )
        self.assertEqual(rel.returncode, 0, rel.stderr)

        aud_att = self._run_cli(
            "audit",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--bundle",
            str(bun),
            "--json",
        )
        self.assertEqual(aud_att.returncode, 0, aud_att.stderr)
        aud_att_json = json.loads(aud_att.stdout)
        self.assertEqual(aud_att_json["attestation_counts"].get("attested"), 2)
        proto_item = [
            x for x in aud_att_json["cbmc_obligations"] if x["id"] == "OBL-PROTO-INDUCTIVE"
        ][0]
        self.assertEqual(proto_item["mode"], "spec-invariant")
        self.assertEqual(proto_item["disabled_checks"], ["unsigned-overflow"])
        self.assertFalse(proto_item["fault_sensitivity_unprobed"])

        # Modify impl source -> OBL-LOCK-BOUNDED-C becomes STALE while OBL-PROTO-INDUCTIVE stays ATTESTED!
        impl_c = self.ws.impl / "src" / "counter_lock.c"
        impl_c.write_text(impl_c.read_text(encoding="utf-8") + "\n/* touch */\n", encoding="utf-8")
        aud_stale = json.loads(
            self._run_cli(
                "audit",
                "--project-root",
                str(self.ws.proof),
                "--repo",
                f"impl={self.ws.impl}",
                "--bundle",
                str(bun),
                "--json",
            ).stdout
        )
        self.assertEqual(aud_stale["attestation_counts"].get("attested"), 1)
        self.assertEqual(aud_stale["attestation_counts"].get("stale"), 1)

    def test_faf_equiv_catches_dropped_special_case_and_accepts_clean_refactor(self) -> None:
        eq_harness = self.out_dir / "equiv_lock.c"
        eq_harness.write_text(
            '#include "counter_lock.h"\n'
            "#include <assert.h>\n"
            "uint32_t nondet_u32(void);\n"
            "static uint32_t g_vcpu;\n"
            "static int g_spin;\n"
            "uint32_t platform_current_vcpu(void) { return g_vcpu; }\n"
            "void platform_spin_acquire(void) { g_spin++; }\n"
            "void platform_spin_release(void) { g_spin--; }\n"
            "int faf_old_counter_lock_try_acquire(struct counter_lock *lk);\n"
            "int faf_old_counter_lock_release(struct counter_lock *lk);\n"
            "void check_lock_equiv(void) {\n"
            "    g_vcpu = nondet_u32();\n"
            "    __CPROVER_assume(g_vcpu >= 1U);\n"
            "    struct counter_lock a = { nondet_u32(), nondet_u32() };\n"
            "    __CPROVER_assume((a.depth == 0U) == (a.owner == 0U));\n"
            "    struct counter_lock b = a;\n"
            "    int rc_old = faf_old_counter_lock_try_acquire(&a);\n"
            "    int rc_new = counter_lock_try_acquire(&b);\n"
            "    assert(rc_old == rc_new && a.owner == b.owner && a.depth == b.depth);\n"
            "}\n",
            encoding="utf-8",
        )
        # 1. Equivalent refactor (extract helper static function) must pass
        impl_c = self.ws.impl / "src" / "counter_lock.c"
        orig_c = impl_c.read_text(encoding="utf-8")
        impl_c.write_text(
            '#include "counter_lock.h"\n'
            "static int do_acq_core(struct counter_lock *lk, uint32_t cur) {\n"
            "    if (lk->depth == 0U) { lk->owner = cur; lk->depth = 1U; return 0; }\n"
            "    if (lk->owner != cur) { return -1; }\n"
            "    if (lk->depth == UINT32_MAX) { return -2; }\n"
            "    lk->depth += 1U;\n"
            "    return 0;\n"
            "}\n"
            "int counter_lock_try_acquire(struct counter_lock *lk) {\n"
            "    uint32_t cur = platform_current_vcpu();\n"
            "    if (!lk || cur == 0U) { return -1; }\n"
            "    platform_spin_acquire();\n"
            "    int rc = do_acq_core(lk, cur);\n"
            "    platform_spin_release();\n"
            "    return rc;\n"
            "}\n"
            "int counter_lock_release(struct counter_lock *lk) {\n"
            "    uint32_t cur = platform_current_vcpu();\n"
            "    int rc = -1;\n"
            "    platform_spin_acquire();\n"
            "    if (lk->depth > 0U && lk->owner == cur) {\n"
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

        # 2. Dropping a special-case branch (e.g. returning -1 instead of -2 at UINT32_MAX) must fail!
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
        impl_c.write_text(orig_c, encoding="utf-8")

    def test_overridden_source_symbol_and_dead_helper_assertion_are_rejected(self) -> None:
        harness = self.ws.proof / "harnesses" / "counter_lock_harness.c"
        orig_h = harness.read_text(encoding="utf-8")

        # 1. Redefining an implementation function in harness.c must be rejected (no silent CBMC override)
        harness.write_text(
            orig_h + "\nint counter_lock_release(struct counter_lock *lk) { (void)lk; return 0; }\n",
            encoding="utf-8",
        )
        dup_res = self._run_cli(
            "run", "--project-root", str(self.ws.proof), "--repo", f"impl={self.ws.impl}"
        )
        self.assertNotEqual(dup_res.returncode, 0)
        self.assertIn("redefine implementation symbols", dup_res.stderr)

        # 2. Unreachable assertion inside a non-stub helper function must be rejected by --cover assertion
        harness.write_text(
            "static void check_helper_branch(int flag) {\n"
            "    if (flag == 77) { assert(flag == 77); }\n"
            "}\n"
            + orig_h.replace(
                "assert(g_spin_held == 0);",
                "check_helper_branch(0);\n    assert(g_spin_held == 0);",
            ),
            encoding="utf-8",
        )
        dead_res = self._run_cli(
            "run", "--project-root", str(self.ws.proof), "--repo", f"impl={self.ws.impl}"
        )
        self.assertNotEqual(dead_res.returncode, 0)
        self.assertIn("unreachable assertions", dead_res.stderr)
        harness.write_text(orig_h, encoding="utf-8")

    def test_contract_stub_composition_and_equiv_with_globals_and_struct_field_collisions(self) -> None:
        # Part A: Cross-module contract_stubs vs adhoc_stubs provenance
        contracts_dir = self.ws.proof / "contracts"
        contracts_dir.mkdir(parents=True, exist_ok=True)
        (contracts_dir / "lock_stub.h").write_text(
            "#ifndef LOCK_STUB_H\n"
            "#define LOCK_STUB_H\n"
            '#include "counter_lock.h"\n'
            "int counter_lock_try_acquire(struct counter_lock *lk) {\n"
            "    if (!lk) return -1;\n"
            "    lk->owner = 1U; lk->depth = 1U;\n"
            "    return 0;\n"
            "}\n"
            "int counter_lock_release(struct counter_lock *lk) {\n"
            "    if (!lk || lk->depth == 0U) return -1;\n"
            "    lk->depth = 0U; lk->owner = 0U;\n"
            "    return 0;\n"
            "}\n"
            "#endif\n",
            encoding="utf-8",
        )
        (self.ws.impl / "include" / "tx_mgr.h").write_text(
            "#ifndef TX_MGR_H\n#define TX_MGR_H\n"
            '#include "counter_lock.h"\n'
            "struct tx_box { int reset; struct counter_lock lk; };\n"
            "extern int g_tx_epoch;\n"
            "int reset(struct tx_box *b, int (*work_cb)(int));\n"
            "void audit_hook(int v);\n"
            "#endif\n",
            encoding="utf-8",
        )
        tx_c = self.ws.impl / "src" / "tx_mgr.c"
        tx_c.write_text(
            '#include "tx_mgr.h"\n'
            "int g_tx_epoch = 10;\n"
            "int reset(struct tx_box *b, int (*work_cb)(int)) {\n"
            "    if (!b) return -1;\n"
            "    if (counter_lock_try_acquire(&b->lk) != 0) return -2;\n"
            "    b->reset += 1;\n"
            "    int w = work_cb ? work_cb(g_tx_epoch) : 0;\n"
            "    audit_hook(b->reset);\n"
            "    counter_lock_release(&b->lk);\n"
            "    return w;\n"
            "}\n",
            encoding="utf-8",
        )
        self.ws.commit_impl("add tx_mgr.c with global g_tx_epoch and field/function collision 'reset'")

        (self.ws.proof / "harnesses" / "tx_mgr_harness.c").write_text(
            "#include <assert.h>\n"
            '#include "tx_mgr.h"\n'
            '#include "lock_stub.h"\n'
            "static int s_hook_val;\n"
            "void audit_hook(int v) { s_hook_val = v; }\n"
            "static int dummy_work(int ep) { return ep + 5; }\n"
            "void verify_tx_mgr(void) {\n"
            "    struct tx_box box = { .reset = 2, .lk = {0U, 0U} };\n"
            "    int rc = reset(&box, dummy_work);\n"
            "    assert(rc == 15 && box.reset == 3 && box.lk.depth == 0U && s_hook_val == 3);\n"
            "}\n",
            encoding="utf-8",
        )
        mod_path = self.ws.proof / "assurance" / "modules.toml"
        mod_path.write_text(
            mod_path.read_text(encoding="utf-8").replace(
                'contracts = ["proof:formal/Lock_Contract.thy"]',
                'contracts = ["proof:contracts/lock_stub.h", "proof:formal/Lock_Contract.thy"]',
            ),
            encoding="utf-8",
        )
        obl_path = self.ws.proof / "assurance" / "obligations.toml"
        obl_path.write_text(
            obl_path.read_text(encoding="utf-8")
            + '\n[[obligations]]\n'
            'id = "OBL-TX-MGR-C"\n'
            'intents = ["INTENT-LOCK-SAFETY"]\n'
            'module = "tx"\n'
            'tier = "bounded-c"\n'
            'status = "verified"\n'
            'adapter = "cbmc.v1"\n'
            'summary = "Verify tx_mgr.c consuming lock_stub.h across module boundary."\n\n'
            '[obligations.cbmc]\n'
            'harness = "proof:harnesses/tx_mgr_harness.c"\n'
            'entry = "verify_tx_mgr"\n'
            'sources = ["impl:src/tx_mgr.c"]\n'
            'includes = ["proof:contracts", "impl:include"]\n'
            'unwind = 2\n'
            'stubs = ["audit_hook", "counter_lock_release", "counter_lock_try_acquire"]\n',
            encoding="utf-8",
        )
        run_res = self._run_cli(
            "run",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--obligation",
            "OBL-TX-MGR-C",
            "--json",
        )
        self.assertEqual(run_res.returncode, 0, run_res.stderr + run_res.stdout)
        ev = json.loads(run_res.stdout)["results"][0]["evidence"]
        self.assertEqual(
            ev["contract_stubs"],
            [
                {"stub": "counter_lock_release", "contract": "proof:contracts/lock_stub.h"},
                {"stub": "counter_lock_try_acquire", "contract": "proof:contracts/lock_stub.h"},
            ],
        )
        self.assertEqual(ev["adhoc_stubs"], ["audit_hook"])

        # Part B: faf equiv with global variable g_tx_epoch AND struct field 'reset' == function 'reset'
        eq_tx = self.out_dir / "eq_tx.c"
        eq_tx.write_text(
            "#include <assert.h>\n"
            '#include "tx_mgr.h"\n'
            '#include "lock_stub.h"\n'
            "extern int faf_old_g_tx_epoch;\n"
            "int faf_old_reset(struct tx_box *b, int (*work_cb)(int));\n"
            "void audit_hook(int v) { (void)v; }\n"
            "static int id_work(int ep) { return ep; }\n"
            "void check_tx_equiv(void) {\n"
            "    struct tx_box b1 = { .reset = 1, .lk = {0U, 0U} };\n"
            "    struct tx_box b2 = b1;\n"
            "    int r_old = faf_old_reset(&b1, id_work);\n"
            "    int r_new = reset(&b2, id_work);\n"
            "    assert(r_old == r_new && b1.reset == b2.reset && faf_old_g_tx_epoch == g_tx_epoch);\n"
            "}\n",
            encoding="utf-8",
        )
        # Refactoring tx_mgr.c without changing global init or behavior must pass
        tx_c.write_text(
            '#include "tx_mgr.h"\n'
            "int g_tx_epoch = 10;\n"
            "static int invoke_cb(int (*cb)(int), int ep) { return cb ? cb(ep) : 0; }\n"
            "int reset(struct tx_box *b, int (*work_cb)(int)) {\n"
            "    if (!b) return -1;\n"
            "    if (counter_lock_try_acquire(&b->lk) != 0) return -2;\n"
            "    b->reset = b->reset + 1;\n"
            "    int w = invoke_cb(work_cb, g_tx_epoch);\n"
            "    audit_hook(b->reset);\n"
            "    counter_lock_release(&b->lk);\n"
            "    return w;\n"
            "}\n",
            encoding="utf-8",
        )
        eq_ok = self._run_cli(
            "equiv",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--from-obligation",
            "OBL-TX-MGR-C",
            "--harness",
            str(eq_tx),
            "--entry",
            "check_tx_equiv",
        )
        self.assertEqual(eq_ok.returncode, 0, eq_ok.stderr + eq_ok.stdout)

        # Changing non-static global initializer (10 -> 99) MUST be caught (proving globals are not merged)
        tx_c.write_text(
            tx_c.read_text(encoding="utf-8").replace("int g_tx_epoch = 10;", "int g_tx_epoch = 99;"),
            encoding="utf-8",
        )
        eq_bad = self._run_cli(
            "equiv",
            "--project-root",
            str(self.ws.proof),
            "--repo",
            f"impl={self.ws.impl}",
            "--from-obligation",
            "OBL-TX-MGR-C",
            "--harness",
            str(eq_tx),
            "--entry",
            "check_tx_equiv",
        )
        self.assertNotEqual(eq_bad.returncode, 0)
        self.assertIn("behavioral divergence detected", eq_bad.stderr)


if __name__ == "__main__":
    unittest.main()
