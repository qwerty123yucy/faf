"""Deterministic C lexical and CBMC symbol-table helpers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .errors import Problems

INCLUDE_RE = re.compile(r'^\s*#\s*include\s*([<"])([^>"]+)[>"]', re.MULTILINE)
FORBIDDEN_SPEC_LOOP_RE = re.compile(r"\b(while|for|goto)\b")
IDENT_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
FUNC_DEF_HEAD_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")

SAFE_ASSERT_OPERATORS = {
    "sizeof",
    "offsetof",
    "_Alignof",
    "__alignof",
    "__alignof__",
    "typeof",
    "__typeof",
    "__typeof__",
    "_Generic",
}

C_KEYWORDS = {
    "if",
    "else",
    "while",
    "for",
    "switch",
    "return",
    "sizeof",
    "_Alignof",
    "typeof",
    "__typeof__",
    "__attribute__",
    "__asm__",
    "asm",
}


def _scan_c_source(source: str, *, blank_strings: bool) -> str:
    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        if source.startswith("//", i):
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if source.startswith("/*", i):
            out.append("  ")
            i += 2
            while i < n and not source.startswith("*/", i):
                out.append("\n" if source[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append("  ")
                i += 2
            continue
        if ch in ('"', "'"):
            quote = ch
            out.append(" " if blank_strings else ch)
            i += 1
            while i < n:
                c = source[i]
                if c == "\\" and i + 1 < n:
                    if blank_strings:
                        out.append("\n" if source[i] == "\n" else " ")
                        out.append("\n" if source[i + 1] == "\n" else " ")
                    else:
                        out.append(source[i : i + 2])
                    i += 2
                    continue
                out.append(("\n" if c == "\n" else " ") if blank_strings else c)
                i += 1
                if c == quote:
                    break
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def strip_c_comments(source: str) -> str:
    """Strip // and /* */ comments while keeping string literals intact."""
    return _scan_c_source(source, blank_strings=False)


def strip_c_comments_and_strings(source: str) -> str:
    """Replace C comments and string/char literals with spaces while preserving line numbers."""
    return _scan_c_source(source, blank_strings=True)


def _line_of_offset(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _extract_balanced_parens(text: str, open_paren_idx: int) -> tuple[str, int] | None:
    if open_paren_idx >= len(text) or text[open_paren_idx] != "(":
        return None
    depth = 1
    i = open_paren_idx + 1
    n = len(text)
    while i < n and depth > 0:
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
        i += 1
    if depth != 0:
        return None
    return text[open_paren_idx + 1 : i - 1], i


def _extract_balanced_braces(text: str, open_brace_idx: int) -> tuple[str, int] | None:
    if open_brace_idx >= len(text) or text[open_brace_idx] != "{":
        return None
    depth = 1
    i = open_brace_idx + 1
    n = len(text)
    while i < n and depth > 0:
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
        i += 1
    if depth != 0:
        return None
    return text[open_brace_idx + 1 : i - 1], i


def extract_c_assumptions(path: Path, ref: str) -> list[dict[str, Any]]:
    """Extract single- or multi-line __CPROVER_assume(...) occurrences after masking comments/strings."""
    source = path.read_text(encoding="utf-8")
    cleaned = strip_c_comments_and_strings(source)
    results: list[dict[str, Any]] = []
    for match in re.finditer(r"\b__CPROVER_assume\s*\(", cleaned):
        open_idx = match.end() - 1
        extracted = _extract_balanced_parens(cleaned, open_idx)
        if extracted is None:
            continue
        expr_clean, _ = extracted
        raw_expr = source[open_idx + 1 : open_idx + 1 + len(expr_clean)]
        compact = " ".join(raw_expr.split())
        results.append(
            {
                "file": ref,
                "line": _line_of_offset(source, match.start()),
                "expression": compact,
            }
        )
    return results


def parse_c_includes(source: str) -> list[str]:
    return [m.group(2).strip() for m in INCLUDE_RE.finditer(strip_c_comments(source))]


def validate_c_contract_header(path: Path, ref: str, problems: Problems) -> list[str]:
    """Validate a governed pure C contract header (*_spec.h / *_stub.h) and return its #include targets."""
    try:
        source = path.read_text(encoding="utf-8")
    except OSError as exc:
        problems.error(f"cannot read C contract header {ref}: {exc}")
        return []
    cleaned = strip_c_comments_and_strings(source)
    assumes = extract_c_assumptions(path, ref)
    if assumes:
        line = assumes[0]["line"]
        problems.error(
            f"governed C contract header {ref}:{line} contains __CPROVER_assume "
            "[fix: keep contract headers pure; place __CPROVER_assume preconditions in the CBMC harness]"
        )
    loop_match = FORBIDDEN_SPEC_LOOP_RE.search(cleaned)
    if loop_match:
        line = _line_of_offset(cleaned, loop_match.start())
        kw = loop_match.group(1)
        problems.error(
            f"governed C contract header {ref}:{line} contains '{kw}' "
            "[fix: contract headers must define loop-free single-step functions]"
        )
    return parse_c_includes(source)


def find_calls_in_harness_assertions(
    path: Path, excluded_functions: set[str] | None = None
) -> list[tuple[int, str, str, str]]:
    """Detect function calls nested inside assert(...) or __CPROVER_assert(...) across all non-stub functions in path."""
    excluded = excluded_functions or set()
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return []
    cleaned = strip_c_comments_and_strings(source)
    violations: list[tuple[int, str, str, str]] = []

    idx = 0
    while idx < len(cleaned):
        m = FUNC_DEF_HEAD_RE.search(cleaned, idx)
        if m is None:
            break
        fn_name = m.group(1)
        if fn_name in C_KEYWORDS:
            idx = m.end()
            continue
        args_res = _extract_balanced_parens(cleaned, m.end() - 1)
        if args_res is None:
            idx = m.end()
            continue
        _, after_args = args_res
        # Skip optional __attribute__((...)) annotations between ')' and '{'
        probe = after_args
        while True:
            ws = re.match(r"\s*", cleaned[probe:])
            probe += ws.end() if ws else 0
            if cleaned.startswith("__attribute__", probe):
                p_open = cleaned.find("(", probe)
                if p_open != -1:
                    attr_res = _extract_balanced_parens(cleaned, p_open)
                    if attr_res is not None:
                        _, probe = attr_res
                        continue
            break
        if probe >= len(cleaned) or cleaned[probe] != "{":
            idx = after_args
            continue
        body_res = _extract_balanced_braces(cleaned, probe)
        if body_res is None:
            idx = probe + 1
            continue
        body_clean, body_end = body_res
        idx = body_end
        if fn_name in excluded:
            continue

        body_start = probe + 1
        for am in re.finditer(r"\b(?:assert|__CPROVER_assert)\s*\(", body_clean):
            open_p = am.end() - 1
            cond_res = _extract_balanced_parens(body_clean, open_p)
            if cond_res is None:
                continue
            cond_clean, _ = cond_res
            for cm in IDENT_CALL_RE.finditer(cond_clean):
                callee = cm.group(1)
                if callee in SAFE_ASSERT_OPERATORS:
                    continue
                abs_offset = body_start + am.start()
                lineno = _line_of_offset(source, abs_offset)
                raw_cond = " ".join(
                    source[body_start + open_p + 1 : body_start + open_p + 1 + len(cond_clean)].split()
                )
                violations.append((lineno, fn_name, callee, raw_cond))
    return violations


def parse_cbmc_symbol_table_text(stdout: str) -> dict[str, dict[str, Any]]:
    """Parse plain-text `cbmc --show-symbol-table` output line-by-line (safe across multi-line Value bodies)."""
    table: dict[str, dict[str, Any]] = {}
    raw_sym = ""
    flags: set[str] = set()
    loc_file = ""
    value_nonempty = False
    in_value = False

    def flush() -> None:
        if not raw_sym:
            return
        sym = raw_sym.rsplit("$$", 1)[-1].strip()
        if not sym or "::" in sym or sym.startswith("__CPROVER_"):
            return
        is_def = (
            not (flags & {"file_local", "extern", "type", "macro"})
            and ("static_lifetime" in flags or value_nonempty)
        )
        prev = table.get(sym)
        if prev is None or (is_def and not prev["is_definition"]):
            table[sym] = {
                "location_file": loc_file,
                "flags": set(flags),
                "is_definition": is_def,
            }

    for raw_line in stdout.splitlines():
        if raw_line.startswith("Symbol......:"):
            flush()
            raw_sym = raw_line.split(":", 1)[1].strip()
            flags = set()
            loc_file = ""
            value_nonempty = False
            in_value = False
        elif raw_line.startswith("Value.......:"):
            in_value = True
            if raw_line.split(":", 1)[1].strip():
                value_nonempty = True
        elif raw_line.startswith("Flags.......:"):
            in_value = False
            flags = set(raw_line.split(":", 1)[1].split())
        elif raw_line.startswith("Location....:"):
            in_value = False
            loc_str = raw_line.split(":", 1)[1].strip()
            m = re.match(r"file\s+(.+?)\s+line\s+\d+", loc_str)
            if m:
                loc_file = m.group(1).strip()
        elif raw_line.startswith(
            ("Pretty name.:", "Module......:", "Base name...:", "Mode........:", "Type........:")
        ):
            in_value = False
        elif in_value and raw_line.strip():
            value_nonempty = True
    flush()
    return table


def external_defs_in_files(
    sym_table: dict[str, dict[str, Any]], target_files: set[Path]
) -> set[str]:
    """Return top-level external-linkage functions and global variables defined in target_files."""
    resolved_targets = {str(p.resolve()) for p in target_files}
    out: set[str] = set()
    for sym, info in sym_table.items():
        if not info.get("is_definition"):
            continue
        loc_file = info.get("location_file", "")
        if not loc_file:
            continue
        try:
            norm_loc = str(Path(loc_file).resolve())
        except OSError:
            norm_loc = loc_file
        if norm_loc in resolved_targets:
            out.add(sym)
    return out


def rename_c_external_identifiers(source: str, symbols: set[str], prefix: str) -> str:
    """Rename external C identifiers in source while preserving comments, strings, #include lines,
    struct/union member declarations, and '.' / '->' field accesses."""
    if not symbols:
        return source
    out: list[str] = []
    i = 0
    n = len(source)
    prev_sig = ""
    header_tokens: list[str] = []
    brace_is_record: list[bool] = []

    while i < n:
        # Preserve preprocessor #include lines verbatim
        if (i == 0 or source[i - 1] == "\n"):
            inc_m = re.match(r"[ \t]*#[ \t]*include[^\n]*", source[i:])
            if inc_m:
                out.append(inc_m.group(0))
                i += inc_m.end()
                prev_sig = ""
                header_tokens.clear()
                continue
        if source.startswith("//", i):
            nl = source.find("\n", i)
            end = n if nl == -1 else nl
            out.append(source[i:end])
            i = end
            continue
        if source.startswith("/*", i):
            end_c = source.find("*/", i + 2)
            end = n if end_c == -1 else end_c + 2
            out.append(source[i:end])
            i = end
            continue
        if source[i] in ('"', "'"):
            quote = source[i]
            start = i
            i += 1
            while i < n:
                if source[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                if source[i] == quote:
                    i += 1
                    break
                i += 1
            out.append(source[start:i])
            prev_sig = "lit"
            continue
        if source[i].isspace():
            out.append(source[i])
            i += 1
            continue
        if source.startswith("->", i):
            out.append("->")
            prev_sig = "->"
            header_tokens.append("->")
            i += 2
            continue
        if source.startswith("##", i):
            out.append("##")
            prev_sig = "##"
            i += 2
            continue

        ch = source[i]
        if ch.isalpha() or ch == "_":
            start = i
            i += 1
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
            ident = source[start:i]
            in_record = bool(brace_is_record and brace_is_record[-1])
            if (
                ident in symbols
                and not in_record
                and prev_sig not in {".", "->", "##"}
            ):
                out.append(f"{prefix}{ident}")
            else:
                out.append(ident)
            prev_sig = ident
            header_tokens.append(ident)
            continue

        if ch == "{":
            is_rec = (
                ("struct" in header_tokens or "union" in header_tokens or "enum" in header_tokens)
                and "(" not in header_tokens
                and "=" not in header_tokens
            )
            brace_is_record.append(is_rec)
            header_tokens.clear()
            out.append(ch)
            prev_sig = ch
            i += 1
            continue
        if ch == "}":
            if brace_is_record:
                brace_is_record.pop()
            header_tokens.clear()
            out.append(ch)
            prev_sig = ch
            i += 1
            continue
        if ch == ";":
            header_tokens.clear()
            out.append(ch)
            prev_sig = ch
            i += 1
            continue

        header_tokens.append(ch)
        out.append(ch)
        prev_sig = ch
        i += 1

    return "".join(out)
