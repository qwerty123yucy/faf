"""Tests for Isabelle2025-2 kernel ML generation, Thm_Name sealing, version pinning, and C-grounding audit."""

from __future__ import annotations

import base64
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from faf.cli import main as faf_main
from faf.isabelle_adapter import _audit_theory, _check_proofterm_sealing

from support import GoldenWorkspace, REPO_ROOT


def _make_fake_isabelle2025_2(
    root: Path,
    *,
    version_str: str = "Isabelle2025-2",
    oracles: str = "",
    candidate_axioms: str = "",
    deps: str = "Lock_Contract.acquire_establishes_owner\nLock_Contract.final_release_clears_owner",
    pred_matched: str = "true",
) -> Path:
    bin_dir = root / "bin"
    etc_dir = root / "etc"
    bin_dir.mkdir(parents=True, exist_ok=True)
    etc_dir.mkdir(parents=True, exist_ok=True)
    (etc_dir / "settings").write_text("# Isabelle2025-2 settings\n", encoding="utf-8")

    def b64(s: str) -> str:
        return base64.b64encode(s.encode("utf-8")).decode("ascii")

    row = "\\t".join(
        [
            b64("Golden_Tx.Tx_Proof"),
            b64("tx_preserves_clean_release_spec"),
            b64(oracles),
            b64(candidate_axioms),
            b64(deps),
            b64(pred_matched),
        ]
    )
    script = f"""#!/usr/bin/env python3
import pathlib, re, sys

args = sys.argv[1:]
if args == ["version"]:
    print({version_str!r})
    sys.exit(0)

if args and args[0] == "build":
    if "-l" in args:
        d_idx = args.index("-D")
        sroot = pathlib.Path(args[d_idx + 1]).resolve()
        for p in sorted(sroot.rglob("*.thy")):
            print(str(p))
        sys.exit(0)
    d_idx = args.index("-D")
    target_dir = pathlib.Path(args[d_idx + 1]).resolve()
    audit_thy = target_dir / "FAF_Isabelle_Audit.thy"
    if audit_thy.is_file():
        txt = audit_thy.read_text(encoding="utf-8")
        m = re.search(r'Path\\.explode\\s+"([^"]+)"', txt)
        if m:
            out_p = pathlib.Path(m.group(1))
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text("{row}\\n", encoding="utf-8")
    print("Finished session")
    sys.exit(0)

sys.exit(1)
"""
    exe = bin_dir / "isabelle"
    exe.write_text(script, encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return root


class Isabelle2025AdapterTests(unittest.TestCase):
    def test_generated_ml_uses_verified_isabelle2025_2_apis(self) -> None:
        ml = _audit_theory(
            "Golden_Tx",
            "Tx_Proof",
            "tx_preserves_clean_release",
            "Tx_Contract.tx_preserves_clean_release_spec",
            ["Lock_Contract", "Tx_Contract", "Tx_Proof"],
            Path("/tmp/audit.tsv"),
        )
        # Must use verified Isabelle2025-2 APIs and avoid non-existent ML identifiers
        self.assertIn("Term.aconv", ml)
        self.assertIn("Syntax.read_term", ml)
        self.assertIn("Defs.all_specifications_of", ml)
        self.assertIn("Typedef.type_definition", ml)
        self.assertIn("Logic.dest_arity", ml)
        self.assertIn("Logic.dest_classrel", ml)
        self.assertNotIn("Pattern.aeq", ml)
        self.assertNotIn("read_term_proper", ml)

    def test_proofterm_sealing_catches_indexed_simps_and_unexported_defs(self) -> None:
        modules_model = [
            {
                "id": "lock",
                "contracts": ["proof:formal/Lock_Contract.thy"],
                "exports": ["Lock_Contract.acquire_establishes_owner"],
                "dependencies": [],
                "theories": [
                    {
                        "name": "Lock_Contract",
                        "ref": "proof:formal/Lock_Contract.thy",
                        "visibility": "contract",
                        "definitions": ["lock_acquire", "step_fn"],
                    }
                ],
            },
            {
                "id": "tx",
                "contracts": ["proof:formal/Tx_Contract.thy"],
                "exports": [],
                "dependencies": ["lock"],
                "theories": [
                    {
                        "name": "Tx_Proof",
                        "ref": "proof:formal/Tx_Proof.thy",
                        "visibility": "private",
                        "definitions": [],
                    }
                ],
            },
        ]
        # Valid exported lemma + record infrastructure passes
        ok_violations = _check_proofterm_sealing(
            "tx",
            "Golden_Tx",
            [
                "Golden_Tx.Lock_Contract.acquire_establishes_owner",
                "Golden_Tx.Lock_Contract.lock_state.arity_type_lock_state_ext",
                "Golden_Tx.Lock_Contract.lock_state.defs(1)",
            ],
            modules_model,
        )
        self.assertEqual(ok_violations, [])

        # Unfolding indexed .simps(1) or unexported _def is caught!
        bad_violations = _check_proofterm_sealing(
            "tx",
            "Golden_Tx",
            [
                "Golden_Tx.Lock_Contract.step_fn.simps(1)",
                "Golden_Tx.Lock_Contract.lock_acquire_def",
            ],
            modules_model,
        )
        self.assertEqual(
            bad_violations,
            [
                "unexported-def:Lock_Contract.lock_acquire_def",
                "unexported-def:Lock_Contract.step_fn.simps",
            ],
        )

    def test_isabelle2025_2_version_gate_hybrid_release_and_c_grounding_staleness(self) -> None:
        ws = GoldenWorkspace(cbmc_only=False)
        try:
            with tempfile.TemporaryDirectory(prefix="faf-isa2025-test-") as tmp_str:
                tmp = Path(tmp_str)

                # 1. Wrong Isabelle version (e.g. Isabelle2025-1) must be rejected by measure-isabelle
                bad_isa = _make_fake_isabelle2025_2(tmp / "isa_bad", version_str="Isabelle2025-1")
                rc_bad_ver = faf_main(
                    [
                        "measure-isabelle",
                        "--root",
                        str(bad_isa),
                        "--id",
                        "bad",
                        "--runtime-id",
                        "test",
                        "--output",
                        str(tmp / "bad_isa.toml"),
                    ]
                )
                self.assertNotEqual(rc_bad_ver, 0)

                # 2. Qualified Isabelle2025-2 + live CBMC 6.6.0 full hybrid release
                good_isa = _make_fake_isabelle2025_2(tmp / "isa_ok", version_str="Isabelle2025-2")
                cbmc_pol = tmp / "cbmc.toml"
                isa_pol = tmp / "isa.toml"
                self.assertEqual(
                    faf_main(
                        [
                            "measure-cbmc",
                            "--id",
                            "cbmc",
                            "--runtime-id",
                            "test",
                            "--output",
                            str(cbmc_pol),
                        ]
                    ),
                    0,
                )
                self.assertEqual(
                    faf_main(
                        [
                            "measure-isabelle",
                            "--root",
                            str(good_isa),
                            "--id",
                            "isa2025-2",
                            "--runtime-id",
                            "test",
                            "--output",
                            str(isa_pol),
                        ]
                    ),
                    0,
                )

                bundle = tmp / "hybrid_release.json"
                artifacts = tmp / "artifacts"
                rel = subprocess.run(
                    [
                        sys.executable,
                        str(REPO_ROOT / "tools" / "faf.py"),
                        "release",
                        "--project-root",
                        str(ws.proof),
                        "--repo",
                        f"impl={ws.impl}",
                        "--trust",
                        str(cbmc_pol),
                        "--trust",
                        str(isa_pol),
                        "--artifacts",
                        str(artifacts),
                        "--bundle",
                        str(bundle),
                    ],
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(rel.returncode, 0, rel.stderr)

                # 3. Audit with bundle: both Isabelle2025-2 proof AND its C-grounding are ATTESTED!
                aud1 = json.loads(
                    subprocess.run(
                        [
                            sys.executable,
                            str(REPO_ROOT / "tools" / "faf.py"),
                            "audit",
                            "--project-root",
                            str(ws.proof),
                            "--repo",
                            f"impl={ws.impl}",
                            "--bundle",
                            str(bundle),
                            "--json",
                        ],
                        text=True,
                        capture_output=True,
                    ).stdout
                )
                self.assertEqual(aud1["attestation_counts"], {"attested": 4})
                formal_item = aud1["formal_obligations"][0]
                self.assertEqual(formal_item["attestation"], "attested")
                self.assertEqual(formal_item["grounding_status"], "attested")

                # 4. Edit C source counter_lock.c: Isabelle proof stays ATTESTED, but its C-grounding drops to STALE!
                impl_c = ws.impl / "src" / "counter_lock.c"
                impl_c.write_text(
                    impl_c.read_text(encoding="utf-8") + "\n/* edit C */\n", encoding="utf-8"
                )
                aud2 = json.loads(
                    subprocess.run(
                        [
                            sys.executable,
                            str(REPO_ROOT / "tools" / "faf.py"),
                            "audit",
                            "--project-root",
                            str(ws.proof),
                            "--repo",
                            f"impl={ws.impl}",
                            "--bundle",
                            str(bundle),
                            "--json",
                        ],
                        text=True,
                        capture_output=True,
                    ).stdout
                )
                formal_item2 = aud2["formal_obligations"][0]
                self.assertEqual(formal_item2["attestation"], "attested")
                self.assertEqual(formal_item2["grounding_status"], "stale")

                # 5. Kernel non-definitional axiom detection in Isabelle2025-2 audit
                axiom_isa = _make_fake_isabelle2025_2(
                    tmp / "isa_axiom",
                    version_str="Isabelle2025-2",
                    candidate_axioms="Golden_Tx.Tx_Proof.smuggled_ax",
                )
                ax_pol = tmp / "ax_isa.toml"
                self.assertEqual(
                    faf_main(
                        [
                            "measure-isabelle",
                            "--root",
                            str(axiom_isa),
                            "--id",
                            "ax",
                            "--runtime-id",
                            "test",
                            "--output",
                            str(ax_pol),
                        ]
                    ),
                    0,
                )
                bad_run = subprocess.run(
                    [
                        sys.executable,
                        str(REPO_ROOT / "tools" / "faf.py"),
                        "run",
                        "--project-root",
                        str(ws.proof),
                        "--repo",
                        f"impl={ws.impl}",
                        "--obligation",
                        "OBL-TX-FORMAL",
                        "--trust",
                        str(ax_pol),
                    ],
                    text=True,
                    capture_output=True,
                )
                self.assertNotEqual(bad_run.returncode, 0)
                self.assertIn("non-definitional axioms", bad_run.stderr)
        finally:
            ws.close()

    def test_cross_session_proofterm_sealing_catches_foreign_session_prefix(self) -> None:
        modules_model = [
            {
                "id": "parent-mod",
                "contracts": ["proof:formal/Parent_Contract.thy"],
                "exports": ["Parent_Contract.pub_law"],
                "dependencies": [],
                "theories": [
                    {
                        "name": "Parent_Contract",
                        "ref": "proof:formal/Parent_Contract.thy",
                        "visibility": "contract",
                        "definitions": ["secret_op"],
                    }
                ],
            },
            {
                "id": "child-mod",
                "contracts": [],
                "exports": [],
                "dependencies": ["parent-mod"],
                "theories": [
                    {
                        "name": "Child_Proof",
                        "ref": "proof:formal_child/Child_Proof.thy",
                        "visibility": "private",
                        "definitions": [],
                    }
                ],
            },
        ]
        violations = _check_proofterm_sealing(
            "child-mod",
            "Child_Session",
            [
                "Parent_Session.Parent_Contract.pub_law",
                "Parent_Session.Parent_Contract.secret_op_def",
            ],
            modules_model,
            local_sessions=["Parent_Session", "Child_Session"],
        )
        self.assertEqual(violations, ["unexported-def:Parent_Contract.secret_op_def"])

    def test_session_batched_validation_runs_single_build_and_audit_per_session(self) -> None:
        from faf.isabelle_adapter import run_isabelle_validation_batch

        ws = GoldenWorkspace(cbmc_only=False)
        try:
            with tempfile.TemporaryDirectory(prefix="faf-isa-batch-") as tmp_str:
                tmp = Path(tmp_str)
                call_log = tmp / "isabelle_calls.log"
                bin_dir = tmp / "isa" / "bin"
                etc_dir = tmp / "isa" / "etc"
                bin_dir.mkdir(parents=True, exist_ok=True)
                etc_dir.mkdir(parents=True, exist_ok=True)
                (etc_dir / "settings").write_text("# settings\n", encoding="utf-8")

                def b64(s: str) -> str:
                    return base64.b64encode(s.encode("utf-8")).decode("ascii")

                row1 = "\\t".join(
                    [
                        b64("Golden_Tx.Tx_Proof"),
                        b64("prop_one"),
                        b64(""),
                        b64(""),
                        b64("Lock_Contract.acquire_establishes_owner"),
                        b64("true"),
                    ]
                )
                row2 = "\\t".join(
                    [
                        b64("Golden_Tx.Tx_Proof"),
                        b64("prop_two"),
                        b64(""),
                        b64(""),
                        b64("Lock_Contract.final_release_clears_owner"),
                        b64("true"),
                    ]
                )
                exe = bin_dir / "isabelle"
                exe.write_text(
                    f"""#!/usr/bin/env python3
import pathlib, re, sys
args = sys.argv[1:]
with open({str(call_log)!r}, "a", encoding="utf-8") as fh:
    fh.write(" ".join(args) + "\\n")
if args == ["version"]:
    print("Isabelle2025-2")
    sys.exit(0)
if args and args[0] == "build":
    if "-l" in args:
        d_idx = args.index("-D")
        sroot = pathlib.Path(args[d_idx + 1]).resolve()
        for p in sorted(sroot.rglob("*.thy")):
            print(str(p))
        sys.exit(0)
    d_idx = args.index("-D")
    target_dir = pathlib.Path(args[d_idx + 1]).resolve()
    audit_thy = target_dir / "FAF_Isabelle_Audit.thy"
    if audit_thy.is_file():
        txt = audit_thy.read_text(encoding="utf-8")
        m = re.search(r'Path\\.explode\\s+"([^"]+)"', txt)
        if m:
            out_p = pathlib.Path(m.group(1))
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text("{row1}\\n{row2}\\n", encoding="utf-8")
    sys.exit(0)
sys.exit(1)
""",
                    encoding="utf-8",
                )
                exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

                modules_model = [
                    {
                        "id": "lock",
                        "contracts": ["proof:formal/Lock_Contract.thy"],
                        "exports": [
                            "Lock_Contract.acquire_establishes_owner",
                            "Lock_Contract.final_release_clears_owner",
                        ],
                        "dependencies": [],
                        "theories": [
                            {
                                "name": "Lock_Contract",
                                "ref": "proof:formal/Lock_Contract.thy",
                                "visibility": "contract",
                                "definitions": ["lock_acquire"],
                            }
                        ],
                    },
                    {
                        "id": "tx",
                        "contracts": ["proof:formal/Tx_Contract.thy"],
                        "exports": [],
                        "dependencies": ["lock"],
                        "theories": [
                            {
                                "name": "Tx_Contract",
                                "ref": "proof:formal/Tx_Contract.thy",
                                "visibility": "contract",
                                "definitions": [],
                            },
                            {
                                "name": "Tx_Proof",
                                "ref": "proof:formal/Tx_Proof.thy",
                                "visibility": "private",
                                "definitions": [],
                            },
                        ],
                    },
                ]
                obls = [
                    {
                        "id": "OBL-ISA-1",
                        "module": "tx",
                        "tier": "formal-proof",
                        "status": "verified",
                        "adapter": "isabelle.v1",
                        "isabelle": {
                            "session_root": "proof:formal",
                            "session": "Golden_Tx",
                            "theory": "Tx_Proof",
                            "theorem": "thm_one",
                            "grounding": [],
                        },
                    },
                    {
                        "id": "OBL-ISA-2",
                        "module": "tx",
                        "tier": "formal-proof",
                        "status": "verified",
                        "adapter": "isabelle.v1",
                        "isabelle": {
                            "session_root": "proof:formal",
                            "session": "Golden_Tx",
                            "theory": "Tx_Proof",
                            "theorem": "thm_two",
                            "grounding": [],
                        },
                    },
                ]
                res = run_isabelle_validation_batch(
                    obls,
                    modules_model,
                    {"toolchain_version": "Isabelle2025-2", "toolchain_root": str(tmp / "isa")},
                    {"proof": ws.proof, "impl": ws.impl},
                    {"OBL-ISA-1": tmp / "w1", "OBL-ISA-2": tmp / "w2"},
                )
                self.assertEqual(set(res.keys()), {"OBL-ISA-1", "OBL-ISA-2"})
                self.assertEqual(res["OBL-ISA-1"]["evidence"]["proposition"], "prop_one")
                self.assertEqual(res["OBL-ISA-2"]["evidence"]["proposition"], "prop_two")
                invocations = call_log.read_text(encoding="utf-8").strip().splitlines()
                # Exactly 3 isabelle build invocations (1 build + 1 -l + 1 audit) instead of 6!
                self.assertEqual(len(invocations), 3, invocations)
        finally:
            ws.close()


if __name__ == "__main__":
    unittest.main()
