"""Optional live Isabelle2025-2 integration suite (run on a host with Isabelle2025-2 installed)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from support import GoldenWorkspace, REPO_ROOT


def _run_faf(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "faf.py"), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        check=False,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--isabelle-root", type=Path, required=True)
    args = parser.parse_args()
    isa_root = args.isabelle_root.resolve()

    ws = GoldenWorkspace(cbmc_only=False)
    try:
        with tempfile.TemporaryDirectory(prefix="faf-isa2025-int-") as tmp_str:
            tmp = Path(tmp_str)
            cbmc_pol = tmp / "cbmc.toml"
            isa_pol = tmp / "isabelle.toml"
            assert (
                _run_faf(
                    "measure-cbmc", "--id", "cbmc", "--runtime-id", "int", "--output", str(cbmc_pol)
                ).returncode
                == 0
            )
            assert (
                _run_faf(
                    "measure-isabelle",
                    "--root",
                    str(isa_root),
                    "--id",
                    "isa2025-2",
                    "--runtime-id",
                    "int",
                    "--output",
                    str(isa_pol),
                ).returncode
                == 0
            )
            bundle = tmp / "release.json"
            artifacts = tmp / "artifacts"
            rel = _run_faf(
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
            )
            if rel.returncode != 0:
                raise AssertionError(f"positive release failed: {rel.stderr}")
            ver = _run_faf("verify", "--bundle", str(bundle), "--artifacts", str(artifacts))
            if ver.returncode != 0:
                raise AssertionError(f"bundle verify failed: {ver.stderr}")
            aud = _run_faf(
                "audit",
                "--project-root",
                str(ws.proof),
                "--repo",
                f"impl={ws.impl}",
                "--bundle",
                str(bundle),
                "--json",
            )
            if aud.returncode != 0:
                raise AssertionError(f"audit failed: {aud.stderr}")
            aud_json = json.loads(aud.stdout)
            assert aud_json["attestation_counts"] == {"attested": 4}, aud_json
            assert aud_json["formal_obligations"][0]["grounding_status"] == "attested", aud_json
            print(f"Isabelle2025-2 + CBMC hybrid release verified: {ver.stdout.strip()}")

            # Negative live test 1: swapped theorem conclusion must be rejected by Term.aconv
            tx_proof = ws.proof / "formal" / "Tx_Proof.thy"
            tx_proof.write_text(
                'theory Tx_Proof\n  imports Tx_Contract\nbegin\n\n'
                'theorem tx_preserves_clean_release:\n  "True"\n  by simp\n\nend\n',
                encoding="utf-8",
            )
            bad_pred = _run_faf(
                "run",
                "--project-root",
                str(ws.proof),
                "--repo",
                f"impl={ws.impl}",
                "--obligation",
                "OBL-TX-FORMAL",
                "--trust",
                str(isa_pol),
            )
            if bad_pred.returncode == 0 or "does not match governed" not in bad_pred.stderr:
                raise AssertionError(
                    f"expected contract_predicate mismatch rejection, got rc={bad_pred.returncode} stderr={bad_pred.stderr}"
                )

            # Negative live test 2: consumer-local helper unfolding provider's unexported _def
            # must be caught by BOTH static check AND live Isabelle2025-2 kernel walk_boundary!
            tx_proof.write_text(
                'theory Tx_Proof\n  imports Tx_Contract\nbegin\n\n'
                'lemma sneaky_local_helper:\n'
                '  "who > 0 \\<Longrightarrow> lk_depth st = 0 \\<Longrightarrow> '
                'lock_acquire who st = (0, st\\<lparr>lk_owner := Some who, lk_depth := 1\\<rparr>)"\n'
                '  by (simp add: lock_acquire_def)\n\n'
                'theorem tx_preserves_clean_release:\n'
                '  "tx_preserves_clean_release_spec"\n'
                '  unfolding tx_preserves_clean_release_spec_def run_tx_def\n'
                '  by (auto simp: sneaky_local_helper final_release_clears_owner)\n\n'
                'end\n',
                encoding="utf-8",
            )
            bad_unfold = _run_faf(
                "run",
                "--project-root",
                str(ws.proof),
                "--repo",
                f"impl={ws.impl}",
                "--obligation",
                "OBL-TX-FORMAL",
                "--trust",
                str(isa_pol),
            )
            if bad_unfold.returncode == 0:
                raise AssertionError("expected unexported provider def unfolding to be rejected by faf run")

            # Also invoke run_isabelle_obligation directly (bypassing static syntax check)
            # to prove Isabelle2025-2 kernel walk_boundary catches indirect unfolding through sneaky_local_helper!
            from faf.errors import AssuranceError, Problems
            from faf.isabelle_adapter import run_isabelle_validation
            from faf.model import AssuranceProject
            from faf.trust import load_trust_policy

            # Temporarily bypass static error check by constructing runtime dict directly
            model = AssuranceProject(ws.proof, {"proof": ws.proof, "impl": ws.impl})
            obl = model.obligations["OBL-TX-FORMAL"]
            isa_policy = load_trust_policy(isa_pol, Problems())
            try:
                run_isabelle_validation(
                    obl.as_dict(),
                    model.modules_runtime_model(),
                    isa_policy,
                    {"proof": ws.proof, "impl": ws.impl},
                    tmp / "direct_kernel_audit",
                )
            except AssuranceError as exc:
                if "unexported-def:Lock_Contract.lock_acquire_def" not in str(exc):
                    raise AssertionError(f"unexpected kernel error: {exc}") from exc
            else:
                raise AssertionError("kernel walk_boundary failed to catch indirect def unfolding!")

            # Live test 3: Parameterized contract_predicate (`nat => bool`) accepts universal theorem
            # and rejects constant specialization (`param_spec 0`) without SML crash!
            tx_contract = ws.proof / "formal" / "Tx_Contract.thy"
            tx_contract.write_text(
                tx_contract.read_text(encoding="utf-8").replace(
                    "end",
                    'definition param_spec :: "nat \\<Rightarrow> bool" where\n'
                    '  "param_spec n \\<equiv> (n \\<ge> 0)"\n\nend',
                ),
                encoding="utf-8",
            )
            obl_path = ws.proof / "assurance" / "obligations.toml"
            obl_path.write_text(
                obl_path.read_text(encoding="utf-8").replace(
                    'contract_predicate = "Tx_Contract.tx_preserves_clean_release_spec"',
                    'contract_predicate = "Tx_Contract.param_spec"',
                ),
                encoding="utf-8",
            )
            # 3a. Constant specialization `param_spec 0` must be REJECTED
            tx_proof.write_text(
                "theory Tx_Proof imports Tx_Contract begin\n"
                'theorem tx_preserves_clean_release: "param_spec 0"\n'
                "  by (simp add: param_spec_def)\nend\n",
                encoding="utf-8",
            )
            bad_inst = _run_faf(
                "run",
                "--project-root",
                str(ws.proof),
                "--repo",
                f"impl={ws.impl}",
                "--obligation",
                "OBL-TX-FORMAL",
                "--trust",
                str(isa_pol),
            )
            if bad_inst.returncode == 0 or "does not match governed" not in bad_inst.stderr:
                raise AssertionError(
                    f"expected constant specialization rejection, got rc={bad_inst.returncode} stderr={bad_inst.stderr}"
                )

            # 3b. Universal schematic `param_spec n` must PASS
            tx_proof.write_text(
                "theory Tx_Proof imports Tx_Contract begin\n"
                'theorem tx_preserves_clean_release: "param_spec n"\n'
                "  by (simp add: param_spec_def)\nend\n",
                encoding="utf-8",
            )
            ok_univ = _run_faf(
                "run",
                "--project-root",
                str(ws.proof),
                "--repo",
                f"impl={ws.impl}",
                "--obligation",
                "OBL-TX-FORMAL",
                "--trust",
                str(isa_pol),
            )
            if ok_univ.returncode != 0:
                raise AssertionError(f"expected universal param_spec n to pass, got: {ok_univ.stderr}")
            print("Isabelle2025-2 live checks (predicate swap, indirect kernel def unfolding, parameterized predicate) passed.")
    finally:
        ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
