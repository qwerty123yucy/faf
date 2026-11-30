"""Optional Isabelle integration suite (run on a host with Isabelle installed)."""

from __future__ import annotations

import argparse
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

    # 1. Full positive release (both CBMC + Isabelle obligations)
    ws = GoldenWorkspace(cbmc_only=False)
    try:
        with tempfile.TemporaryDirectory(prefix="faf8-isa-int-") as tmp_str:
            tmp = Path(tmp_str)
            cbmc_pol = tmp / "cbmc.toml"
            isa_pol = tmp / "isabelle.toml"
            assert _run_faf(
                "measure-cbmc", "--id", "cbmc", "--runtime-id", "int", "--output", str(cbmc_pol)
            ).returncode == 0
            assert _run_faf(
                "measure-isabelle",
                "--root",
                str(isa_root),
                "--id",
                "isa",
                "--runtime-id",
                "int",
                "--output",
                str(isa_pol),
            ).returncode == 0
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
            print(f"positive release verified: {ver.stdout.strip()}")
    finally:
        ws.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
