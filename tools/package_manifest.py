#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from faf7.package import (  # noqa: E402
    CORE_MANIFEST,
    generate,
    trusted_core_manifest,
    verify,
    verify_trusted_core,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["generate", "verify"])
    args = parser.parse_args()
    if args.command == "generate":
        (ROOT / "src" / "faf7" / CORE_MANIFEST).write_text(
            trusted_core_manifest(), encoding="utf-8"
        )
        (ROOT / "PACKAGE_MANIFEST.sha256").write_text(generate(ROOT), encoding="utf-8")
        return 0
    errors = verify_trusted_core() + verify(ROOT)
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    return 0 if not errors else 1


raise SystemExit(main())
