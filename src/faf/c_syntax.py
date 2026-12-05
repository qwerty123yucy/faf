"""Deterministic C lexical, preprocessor-output, and CBMC symbol-table helpers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Sequence

from .errors import Problems

INCLUDE_RE = re.compile(r'^\s*#\s*include\s*([<"])([^>"]+)[>"]', re.MULTILINE)
FORBIDDEN_SPEC_LOOP_RE = re.compile(r"\b(while|for|do|goto)\b")
ASSUME_CALL_RE = re.compile(r"\b(__CPROVER_assume|FAF_ASSUME)\s*\(")
ASSERT_LIKE_CALL_RE = re.compile(r"\b(?:assert|__CPROVER_assert|FAF_CHECK|FAF_WITNESS)\s*\(")
IDENT_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
FUNC_DEF_HEAD_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
PREPROC_LINE_MARKER_RE = re.compile(r'^#\s+\d+\s+"([^"]+)"')
IFDEF_STUB_RE = re.compile(
    r"^\s*#\s*(?:ifdef\s+(FAF_STUB_[A-Za-z0-9_]+)|if\s+defined\s*(?:\(\s*(FAF_STUB_[A-Za-z0-9_]+)\s*\)|(FAF_STUB_[A-Za-z0-9_]+)))\s*$"
)
PRIV_OWNER_DEFINE_RE = re.compile(r"^\s*#\s*define\s+(FAF_PRIV_[A-Za-z0-9_]+)\s+1\b", re.MULTILINE)
IF_ANY_RE = re.compile(r"^\s*#\s*(?:if|ifdef|ifndef)\b")
ELSE_ELIF_RE = re.compile(r"^\s*#\s*(?:else|elif)\b")
ENDIF_RE = re.compile(r"^\s*#\s*endif\b")
DEFINE_LINE_RE = re.compile(r"^\s*#\s*define\b")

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
    "do",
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


def _mask_preprocessor_defines(cleaned: str) -> str:
    """Blank out #define macro definitions with spaces while preserving exact byte offsets and line numbers."""
    lines = cleaned.splitlines(keepends=True)
    out: list[str] = []
    in_define = False
    for line in lines:
        stripped = line.rstrip("\r\n")
        ending = line[len(stripped) :]
        if in_define:
            in_define = stripped.endswith("\\")
            out.append((" " * len(stripped)) + ending)
            continue
        if DEFINE_LINE_RE.match(stripped):
            in_define = stripped.endswith("\\")
            out.append((" " * len(stripped)) + ending)
            continue
        out.append(line)
    return "".join(out)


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


def _stub_guard_line_ranges(cleaned_source: str) -> list[tuple[int, int, str]]:
    """Identify 1-based inclusive line ranges strictly inside `#ifdef FAF_STUB_<MODULE>` positive branches."""
    stack: list[tuple[str | None, int, bool]] = []
    ranges: list[tuple[int, int, str]] = []
    lines = cleaned_source.splitlines()
    for lineno, raw in enumerate(lines, 1):
        m_stub = IFDEF_STUB_RE.match(raw)
        if m_stub:
            guard_name = next(g for g in m_stub.groups() if g)
            stack.append((guard_name, lineno, True))
            continue
        if IF_ANY_RE.match(raw):
            stack.append((None, lineno, False))
            continue
        if ELSE_ELIF_RE.match(raw):
            if stack:
                gname, start_ln, active = stack[-1]
                if gname is not None and active:
                    ranges.append((start_ln, lineno - 1, gname))
                    stack[-1] = (gname, lineno, False)
            continue
        if ENDIF_RE.match(raw):
            if stack:
                gname, start_ln, active = stack.pop()
                if gname is not None and active:
                    ranges.append((start_ln, lineno, gname))
    return ranges


def extract_c_assumptions(
    path: Path,
    ref: str,
    *,
    only_stub_guards: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Extract __CPROVER_assume(...) and FAF_ASSUME(...) occurrences after masking comments, strings, and #define lines."""
    source = path.read_text(encoding="utf-8")
    cleaned_raw = strip_c_comments_and_strings(source)
    stub_ranges = _stub_guard_ranges_map(cleaned_raw)
    cleaned = _mask_preprocessor_defines(cleaned_raw)
    results: list[dict[str, Any]] = []
    for match in ASSUME_CALL_RE.finditer(cleaned):
        lineno = _line_of_offset(cleaned, match.start())
        guard = stub_ranges.get(lineno)
        if only_stub_guards is not None and guard not in only_stub_guards:
            continue
        open_idx = match.end() - 1
        extracted = _extract_balanced_parens(cleaned, open_idx)
        if extracted is None:
            continue
        expr_clean, _ = extracted
        raw_expr = source[open_idx + 1 : open_idx + 1 + len(expr_clean)]
        compact = " ".join(raw_expr.split())
        entry: dict[str, Any] = {
            "file": ref,
            "line": lineno,
            "expression": compact,
        }
        if guard is not None:
            entry["stub_guard"] = guard
        results.append(entry)
    return results


def _stub_guard_ranges_map(cleaned_source: str) -> dict[int, str]:
    line_to_guard: dict[int, str] = {}
    for start_ln, end_ln, gname in _stub_guard_line_ranges(cleaned_source):
        for ln in range(start_ln, end_ln + 1):
            line_to_guard.setdefault(ln, gname)
    return line_to_guard


def extract_stub_guards(path: Path) -> list[str]:
    """Return sorted `FAF_STUB_<MODULE>` guard names declared in a C contract header."""
    cleaned = strip_c_comments_and_strings(path.read_text(encoding="utf-8"))
    return sorted({gname for _, _, gname in _stub_guard_line_ranges(cleaned) if gname})


def active_stub_guards(defines: Sequence[str]) -> set[str]:
    """Extract enabled `FAF_STUB_<MODULE>` guard names from preprocessor define strings."""
    guards: set[str] = set()
    for d in defines:
        key, _, val = d.partition("=")
        if key.startswith("FAF_STUB_") and val != "0":
            guards.add(key)
    return guards


def extract_priv_ownership_macros(path: Path) -> list[str]:
    """Return sorted `FAF_PRIV_<MODULE>` macros defined to 1 in an owning C source file."""
    cleaned = strip_c_comments_and_strings(path.read_text(encoding="utf-8"))
    return sorted(set(PRIV_OWNER_DEFINE_RE.findall(cleaned)))


def contract_defines_stub(path: Path, stub_name: str, enabled_guards: set[str]) -> bool:
    """Check whether `path` defines `stub_name` inside an enabled `#ifdef FAF_STUB_<MODULE>` slice."""
    if not enabled_guards:
        return False
    cleaned = strip_c_comments_and_strings(path.read_text(encoding="utf-8"))
    lines = cleaned.splitlines()
    active_slices: list[str] = []
    for start_ln, end_ln, gname in _stub_guard_line_ranges(cleaned):
        if gname in enabled_guards:
            active_slices.append("\n".join(lines[start_ln - 1 : end_ln]))
    if not active_slices:
        return False
    joined = "\n".join(active_slices)
    return bool(re.search(rf"\b{re.escape(stub_name)}\s*\([^;{{}}]*\)\s*\{{", joined))


def parse_c_includes(source: str) -> list[str]:
    return [m.group(2).strip() for m in INCLUDE_RE.finditer(strip_c_comments(source))]


def validate_c_contract_header(path: Path, ref: str, problems: Problems) -> list[str]:
    """Validate a governed single-source C contract header and return its #include targets.

    - Loops (while/for/do/goto) are prohibited everywhere in contract headers.
    - Pure specification code (outside `#ifdef FAF_STUB_<MODULE>`) must not contain
      __CPROVER_assume or FAF_ASSUME.
    - Dual caller stubs inside `#ifdef FAF_STUB_<MODULE>` may use FAF_ASSUME /
      __CPROVER_assume to constrain nondeterministic outputs to the postcondition.
    """
    try:
        source = path.read_text(encoding="utf-8")
    except OSError as exc:
        problems.error(f"cannot read C contract header {ref}: {exc}")
        return []
    cleaned_raw = strip_c_comments_and_strings(source)
    guard_map = _stub_guard_ranges_map(cleaned_raw)
    cleaned = _mask_preprocessor_defines(cleaned_raw)

    for match in ASSUME_CALL_RE.finditer(cleaned):
        line = _line_of_offset(cleaned, match.start())
        if line not in guard_map:
            problems.error(
                f"governed C contract header {ref}:{line} contains '{match.group(1)}' outside "
                "'#ifdef FAF_STUB_<MODULE>' [fix: keep pure spec functions assume-free; place "
                "caller-stub postcondition assumptions inside '#ifdef FAF_STUB_<MODULE>' or "
                "harness preconditions in the CBMC harness]"
            )
            break

    loop_match = FORBIDDEN_SPEC_LOOP_RE.search(cleaned)
    if loop_match:
        line = _line_of_offset(cleaned, loop_match.start())
        kw = loop_match.group(1)
        problems.error(
            f"governed C contract header {ref}:{line} contains '{kw}' "
            "[fix: contract headers must define loop-free single-step functions and stubs]"
        )
    return parse_c_includes(source)


def check_preprocessed_contract_slice(
    preprocessed_stdout: str,
    target_contract_path: Path,
    ref: str,
    *,
    forbid_assume: bool,
) -> list[str]:
    """Inspect `cc -E` output belonging to target_contract_path to block macro-hidden loops or assumes."""
    target_resolved = target_contract_path.resolve()
    relevant_lines: list[str] = []
    in_target = False

    for raw_line in preprocessed_stdout.splitlines():
        m = PREPROC_LINE_MARKER_RE.match(raw_line)
        if m:
            marker_file = m.group(1)
            if marker_file.startswith("<"):
                in_target = False
            else:
                try:
                    in_target = Path(marker_file).resolve() == target_resolved
                except OSError:
                    in_target = False
            continue
        if in_target:
            relevant_lines.append(raw_line)

    cleaned = strip_c_comments_and_strings("\n".join(relevant_lines))
    errors: list[str] = []
    loop_m = FORBIDDEN_SPEC_LOOP_RE.search(cleaned)
    if loop_m:
        errors.append(
            f"preprocessed C contract header {ref} expands to prohibited loop keyword '{loop_m.group(1)}' "
            "[fix: remove loops from macros/functions in the contract header]"
        )
    if forbid_assume and re.search(r"\b__CPROVER_assume\s*\(", cleaned):
        errors.append(
            f"preprocessed C contract header {ref} expands to '__CPROVER_assume' in pure/self-verification mode "
            "[fix: a module must not enable its own FAF_STUB_* macro or hide __CPROVER_assume in spec macros]"
        )
    return errors


_ASSIGN_OP_RE = re.compile(r"(?<![=!<>+\-*/%&|^])(?:[+\-*/%&|^]|<<|>>)?=(?!=)")
_INCDEC_OP_RE = re.compile(r"\+\+|--")
_TYPE_MODIFIERS = {
    "const",
    "signed",
    "unsigned",
    "short",
    "long",
    "struct",
    "union",
    "enum",
}
_NON_DECL_KEYWORDS = C_KEYWORDS | {
    "case",
    "default",
    "break",
    "continue",
    "goto",
    "static",
    "extern",
    "typedef",
}


def _split_top_level_commas(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(text):
        if ch in "([":
            depth += 1
        elif ch in ")]" and depth > 0:
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:idx])
            start = idx + 1
    parts.append(text[start:])
    return parts


def _extract_local_vars(args_str: str, body_clean: str) -> set[str]:
    """Extract value/pointer parameter names and non-static local variable names in a C function."""
    locals_set: set[str] = set()
    for raw_param in _split_top_level_commas(args_str):
        p_no_arr = re.sub(r"\[[^\]]*\]", " ", raw_param).strip()
        if not p_no_arr or p_no_arr in {"void", "..."}:
            continue
        idents = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", p_no_arr)
        if idents and idents[-1] not in C_KEYWORDS:
            locals_set.add(idents[-1])

    # Scan local declarations (`u32 i;`, `unsigned acc = 0, bit = 0;`, `const struct dlist *cur = ...;`, `for (int i = 0; ...)`)
    decl_stmt_re = re.compile(
        r"(?:^|[;{}])\s*([A-Za-z_][^;{}]*?)\s*;|\bfor\s*\(\s*([A-Za-z_][^;{}]*?)\s*;"
    )
    for m in decl_stmt_re.finditer(body_clean):
        chunk = (m.group(1) or m.group(2) or "").strip()
        if not chunk:
            continue
        declarators = _split_top_level_commas(chunk)
        first_lhs = declarators[0].split("=", 1)[0].strip()
        if not first_lhs or not re.fullmatch(r"[A-Za-z0-9_\s\*\[\]]+", first_lhs):
            continue
        first_lhs_no_arr = re.sub(r"\[[^\]]*\]", " ", first_lhs).strip()
        tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\*", first_lhs_no_arr)
        if len(tokens) < 2:
            continue
        if any(t in _NON_DECL_KEYWORDS for t in tokens):
            continue
        first_ident = tokens[0]
        if first_ident in locals_set:
            continue
        for decl_idx, part in enumerate(declarators):
            raw_lhs = part.split("=", 1)[0].strip()
            if not raw_lhs or not re.fullmatch(r"[A-Za-z0-9_\s\*\[\]]+", raw_lhs):
                if decl_idx == 0:
                    break
                continue
            part_lhs = re.sub(r"\[[^\]]*\]", " ", raw_lhs).strip()
            all_idents = [
                t
                for t in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", part_lhs)
                if t not in C_KEYWORDS
            ]
            var_idents = [t for t in all_idents if t not in _TYPE_MODIFIERS]
            if decl_idx == 0:
                if (
                    len(all_idents) < 2
                    or not var_idents
                    or all_idents[-1] in _TYPE_MODIFIERS
                ):
                    break
            elif not var_idents or all_idents[-1] in _TYPE_MODIFIERS:
                continue
            locals_set.add(var_idents[-1])
    return locals_set


def _is_pure_static_body(args_str: str, body_clean: str) -> tuple[bool, set[str]]:
    """Verify a static helper body has zero assertions/assumes/asm and mutates only its own locals."""
    if (
        ASSERT_LIKE_CALL_RE.search(body_clean)
        or ASSUME_CALL_RE.search(body_clean)
        or re.search(r"\b(?:asm|__asm__|__asm|volatile)\b", body_clean)
    ):
        return False, set()

    local_vars = _extract_local_vars(args_str, body_clean)

    # Every ++ / -- must target a bare local variable (never *p, p->f, s.f, arr[i], or a global)
    for m in _INCDEC_OP_RE.finditer(body_clean):
        op_start, op_end = m.start(), m.end()
        before = body_clean[:op_start].rstrip()
        after = body_clean[op_end:].lstrip()
        post_m = re.search(r"(?<![.\w>\]\*])\b([A-Za-z_][A-Za-z0-9_]*)\Z", before)
        pre_m = re.match(r"\b([A-Za-z_][A-Za-z0-9_]*)\b(?!\s*(?:\[|\.|->))", after)
        target = post_m.group(1) if post_m else (pre_m.group(1) if pre_m else None)
        if target is None or target not in local_vars:
            return False, set()

    # Every = / op= must either initialize a local declaration or assign to a bare local variable
    for m in _ASSIGN_OP_RE.finditer(body_clean):
        eq_pos = m.start()
        # Find start of enclosing clause/statement/declarator
        clause_start = max(
            body_clean.rfind(";", 0, eq_pos),
            body_clean.rfind("{", 0, eq_pos),
            body_clean.rfind("}", 0, eq_pos),
            body_clean.rfind("(", 0, eq_pos),
            body_clean.rfind(",", 0, eq_pos),
            -1,
        ) + 1
        lhs = body_clean[clause_start:eq_pos].strip()
        if not lhs or any(ch in lhs for ch in ("[", "]", ".", "->")):
            return False, set()
        lhs_tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\*", lhs)
        if not lhs_tokens or lhs_tokens[-1] == "*":
            return False, set()
        target_var = lhs_tokens[-1]
        if target_var not in local_vars:
            return False, set()
        # Reject pointer dereference assignment `*p = ...` (single `*` + var without leading type token)
        non_star = [t for t in lhs_tokens if t != "*"]
        if "*" in lhs_tokens and len(non_star) < 2:
            return False, set()

    callees = {
        cm.group(1)
        for cm in IDENT_CALL_RE.finditer(body_clean)
        if cm.group(1) not in C_KEYWORDS
    }
    return True, callees


def extract_pure_static_functions(
    path: Path,
    base_allowed_pure: set[str] | None = None,
    excluded_functions: set[str] | None = None,
) -> set[str]:
    """Return side-effect-free static non-void helper functions defined in `path`."""
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return set()
    cleaned_raw = strip_c_comments_and_strings(source)
    guard_map = _stub_guard_ranges_map(cleaned_raw)
    cleaned = _mask_preprocessor_defines(cleaned_raw)
    excluded = excluded_functions or set()
    pure_set = set(base_allowed_pure or set()) | SAFE_ASSERT_OPERATORS

    candidates: dict[str, set[str]] = {}
    idx = 0
    prev_end = 0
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
        args_str, after_args = args_res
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
            semi = cleaned.find(";", after_args)
            prev_end = (semi + 1) if semi != -1 and semi < probe + 32 else after_args
            idx = after_args
            continue
        body_res = _extract_balanced_braces(cleaned, probe)
        if body_res is None:
            idx = probe + 1
            continue
        body_clean, body_end = body_res
        decl_prefix = cleaned[prev_end : m.start()]
        lineno = _line_of_offset(cleaned, m.start())
        prev_end = body_end
        idx = body_end

        if fn_name in excluded or lineno in guard_map:
            continue
        if not re.search(r"\bstatic\b", decl_prefix):
            continue
        ret_tokens = [
            t
            for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\*", decl_prefix.rsplit(";", 1)[-1])
            if t not in {"static", "inline", "__inline", "__inline__", "const"}
        ]
        if ret_tokens == ["void"]:
            continue
        ok, callees = _is_pure_static_body(args_str, body_clean)
        if ok:
            candidates[fn_name] = callees

    changed = True
    discovered: set[str] = set()
    while changed:
        changed = False
        for fn_name, callees in list(candidates.items()):
            if callees <= (pure_set | discovered | {fn_name}):
                discovered.add(fn_name)
                del candidates[fn_name]
                changed = True
    return discovered


def find_calls_in_harness_assertions(
    path: Path,
    excluded_functions: set[str] | None = None,
    *,
    allowed_pure_callees: set[str] | None = None,
) -> list[tuple[int, str, str, str]]:
    """Detect side-effecting function calls nested inside assert / __CPROVER_assert / FAF_CHECK / FAF_WITNESS."""
    excluded = excluded_functions or set()
    base_pure = (allowed_pure_callees or set()) | SAFE_ASSERT_OPERATORS
    local_pure = extract_pure_static_functions(
        path, base_allowed_pure=base_pure, excluded_functions=excluded
    )
    pure_allowed = base_pure | local_pure
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return []
    cleaned = _mask_preprocessor_defines(strip_c_comments_and_strings(source))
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
        for am in ASSERT_LIKE_CALL_RE.finditer(body_clean):
            open_p = am.end() - 1
            cond_res = _extract_balanced_parens(body_clean, open_p)
            if cond_res is None:
                continue
            cond_clean, _ = cond_res
            for cm in IDENT_CALL_RE.finditer(cond_clean):
                callee = cm.group(1)
                if callee in pure_allowed:
                    continue
                abs_offset = body_start + am.start()
                lineno = _line_of_offset(source, abs_offset)
                raw_cond = " ".join(
                    source[body_start + open_p + 1 : body_start + open_p + 1 + len(cond_clean)].split()
                )
                violations.append((lineno, fn_name, callee, raw_cond))
    return violations


def extract_inline_function_names(path: Path) -> set[str]:
    """Return static / static inline pure helper names defined in a governed C contract header."""
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return set()
    cleaned_raw = strip_c_comments_and_strings(source)
    guard_map = _stub_guard_ranges_map(cleaned_raw)
    cleaned = _mask_preprocessor_defines(cleaned_raw)
    names: set[str] = set()
    for m in re.finditer(
        r"\b(?:static(?:\s+inline)?|inline\s+static)\b[^{;]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*\(",
        cleaned,
        re.DOTALL,
    ):
        lineno = _line_of_offset(cleaned, m.start())
        if lineno not in guard_map:
            ident = m.group(1)
            if ident not in C_KEYWORDS:
                names.add(ident)
    return names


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
        if i == 0 or source[i - 1] == "\n":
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
            if ident in symbols and not in_record and prev_sig not in {".", "->", "##"}:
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
