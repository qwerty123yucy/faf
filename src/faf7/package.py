"""Distribution manifest integrity."""

from __future__ import annotations

from pathlib import Path

from .canonical import file_sha256

MANIFEST = "PACKAGE_MANIFEST.sha256"
CORE_MANIFEST = "TRUSTED_CORE.sha256"
IGNORED_PARTS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "build",
    "dist",
    "artifacts",
    ".faf7",
}


def package_files(root: Path) -> list[Path]:
    result = []
    for path in root.rglob("*"):
        if not path.is_file() or path.name == MANIFEST:
            continue
        if any(
            part in IGNORED_PARTS or part.endswith(".egg-info")
            for part in path.relative_to(root).parts
        ):
            continue
        if path.suffix in {".pyc", ".pyo"}:
            continue
        result.append(path)
    return sorted(result)


def generate(root: Path) -> str:
    return "".join(
        f"{file_sha256(path)}  {path.relative_to(root).as_posix()}\n"
        for path in package_files(root)
    )


def verify(root: Path) -> list[str]:
    manifest = root / MANIFEST
    if not manifest.is_file():
        return [f"missing {MANIFEST}"]
    expected = generate(root)
    actual = manifest.read_text(encoding="utf-8")
    return [] if actual == expected else [f"{MANIFEST} does not match package contents"]


def trusted_core_files() -> list[Path]:
    root = Path(__file__).resolve().parent
    return sorted(path for path in root.glob("*.py") if path.is_file())


def trusted_core_manifest() -> str:
    root = Path(__file__).resolve().parent
    return "".join(
        f"{file_sha256(path)}  {path.relative_to(root).as_posix()}\n"
        for path in trusted_core_files()
    )


def verify_trusted_core() -> list[str]:
    root = Path(__file__).resolve().parent
    manifest = root / CORE_MANIFEST
    if not manifest.is_file():
        return [f"missing {CORE_MANIFEST}"]
    return (
        []
        if manifest.read_text(encoding="utf-8") == trusted_core_manifest()
        else [f"{CORE_MANIFEST} does not match trusted core"]
    )
