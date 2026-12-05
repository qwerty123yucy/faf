"""Lexical analysis and sealing preflight for Isabelle2025-2 theories and ROOT files."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .errors import Problems
from .schema import ISABELLE_NAME

THEORY_HEADER = re.compile(
    r"\btheory\s+([A-Za-z][A-Za-z0-9_.'-]*)\s+imports\s+(.*?)\bbegin\b",
    re.DOTALL,
)
THEORY_TOKEN = re.compile(r'"([^"]+)"|([A-Za-z][A-Za-z0-9_./\'-]*)')

DECLARATION_RE = re.compile(
    r"\b(theorem|lemma|corollary|proposition|lemmas|definition|abbreviation|"
    r"fun|function|primrec|inductive|inductive_set|datatype|codatatype|"
    r"record|typedef|locale|sublocale|interpretation)\s+"
    r"(?:\(\s*in\s+[A-Za-z][A-Za-z0-9_.'-]*\s*\)\s+)?"
    r'"?([A-Za-z][A-Za-z0-9_.\'-]*)"?'
)

DEFINITIONAL_KINDS = {
    "definition",
    "abbreviation",
    "fun",
    "function",
    "primrec",
    "inductive",
    "inductive_set",
}

PROOF_ESCAPE_RE = re.compile(r"\b(?:sorry|oops|admit|quick_and_dirty)\b")

PROHIBITED_COMMAND_RE = re.compile(
    r"\b(?:axiomatization|axclass|judgment|"
    r"SML_file|SML_file_debug|SML_file_no_debug|SML_import|SML_export|"
    r"ML|ML_export|ML_prf|ML_val|ML_command|ML_file|ML_file_debug|ML_file_no_debug|"
    r"setup|local_setup|method_setup|attribute_setup|simproc_setup|oracle|"
    r"declaration|syntax_declaration|parse_ast_translation|parse_translation|"
    r"print_translation|typed_print_translation|print_ast_translation|"
    r"compile_generated_files|external_file)\b"
)

ANTIQUOTATION_ESCAPE_RE = re.compile(r"\\<\^\s*(?:ML|SML|scala)\b")

BASE_SESSIONS = {"Main", "Complex_Main", "Pure"}


@dataclass(frozen=True)
class TheoryInfo:
    name: str
    ref: str
    path: Path
    raw_imports: tuple[str, ...]
    declarations: frozenset[str]
    definitional_names: frozenset[str]
    command_stream: str
    escapes: tuple[str, ...]
    prohibited_commands: tuple[str, ...]


def scan_isabelle_outer(source: str) -> tuple[str, str, list[str]]:
    """Single-pass outer scanner returning (comment_stripped, command_only, lexical_errors).

    Tracks (* ... *) nested comments, "..." outer strings, ''...'' inner strings,
    and \\<open>...\\<close> cartouches simultaneously so string literals containing
    '(*' cannot corrupt comment depth, and unclosed delimiters cannot swallow code.
    """
    no_comments: list[str] = []
    commands_only: list[str] = []
    lexical_errors: list[str] = []
    i = 0
    n = len(source)
    comment_depth = 0
    in_dquote = False
    in_squote = False
    cartouche_depth = 0

    while i < n:
        ch = source[i]
        if comment_depth > 0:
            if source.startswith("(*", i):
                comment_depth += 1
                no_comments.append("  ")
                commands_only.append("  ")
                i += 2
                continue
            if source.startswith("*)", i):
                comment_depth -= 1
                no_comments.append("  ")
                commands_only.append("  ")
                i += 2
                continue
            out = "\n" if ch == "\n" else " "
            no_comments.append(out)
            commands_only.append(out)
            i += 1
            continue

        if in_dquote:
            if ch == "\\" and i + 1 < n:
                no_comments.append(source[i : i + 2])
                commands_only.append("  ")
                i += 2
                continue
            if ch == '"':
                in_dquote = False
                no_comments.append('"')
                commands_only.append(" ")
                i += 1
                continue
            no_comments.append(ch)
            commands_only.append("\n" if ch == "\n" else " ")
            i += 1
            continue

        if in_squote:
            if source.startswith("''", i):
                in_squote = False
                no_comments.append("''")
                commands_only.append("  ")
                i += 2
                continue
            no_comments.append(ch)
            commands_only.append("\n" if ch == "\n" else " ")
            i += 1
            continue

        if cartouche_depth > 0:
            if source.startswith(r"\<open>", i):
                cartouche_depth += 1
                step = len(r"\<open>")
                no_comments.append(source[i : i + step])
                commands_only.append(" " * step)
                i += step
                continue
            if source.startswith(r"\<close>", i):
                cartouche_depth -= 1
                step = len(r"\<close>")
                no_comments.append(source[i : i + step])
                commands_only.append(" " * step)
                i += step
                continue
            no_comments.append(ch)
            commands_only.append("\n" if ch == "\n" else " ")
            i += 1
            continue

        if source.startswith("(*", i):
            comment_depth = 1
            no_comments.append("  ")
            commands_only.append("  ")
            i += 2
            continue
        if source.startswith(r"\<comment>", i):
            step = len(r"\<comment>")
            no_comments.append(" " * step)
            commands_only.append(" " * step)
            i += step
            continue
        if source.startswith(r"\<open>", i):
            cartouche_depth = 1
            step = len(r"\<open>")
            no_comments.append(source[i : i + step])
            commands_only.append(" " * step)
            i += step
            continue
        if ch == '"':
            in_dquote = True
            no_comments.append('"')
            commands_only.append(" ")
            i += 1
            continue
        if source.startswith("''", i):
            in_squote = True
            no_comments.append("''")
            commands_only.append("  ")
            i += 2
            continue

        no_comments.append(ch)
        commands_only.append(ch)
        i += 1

    if comment_depth != 0:
        lexical_errors.append("unclosed (* ... *) comment")
    if in_dquote:
        lexical_errors.append("unclosed outer string literal")
    if in_squote:
        lexical_errors.append("unclosed '' ... '' inner string literal")
    if cartouche_depth != 0:
        lexical_errors.append("unclosed \\<open>...\\<close> cartouche")

    return "".join(no_comments), "".join(commands_only), lexical_errors


def parse_theory_file(path: Path, ref: str, problems: Problems) -> TheoryInfo | None:
    try:
        source = path.read_text(encoding="utf-8")
    except OSError as exc:
        problems.error(f"cannot read theory {ref}: {exc}")
        return None
    no_comments, commands_only, lex_errs = scan_isabelle_outer(source)
    for err in lex_errs:
        problems.error(f"theory {ref} has {err}")
    match = THEORY_HEADER.search(no_comments)
    if not match:
        problems.error(f"theory {ref} has no parseable 'theory <Name> imports ... begin' header")
        return None
    name, imports_source = match.groups()
    if path.stem != name:
        problems.error(f"theory {ref} header name '{name}' does not match file stem '{path.stem}'")
    imports = tuple(left or right for left, right in THEORY_TOKEN.findall(imports_source))
    declarations: set[str] = set()
    definitional: set[str] = set()
    for kind, ident in DECLARATION_RE.findall(no_comments):
        declarations.add(ident)
        if kind in DEFINITIONAL_KINDS:
            definitional.add(ident)
    escapes = sorted(set(PROOF_ESCAPE_RE.findall(commands_only)))
    prohibited = set(PROHIBITED_COMMAND_RE.findall(commands_only))
    if ANTIQUOTATION_ESCAPE_RE.search(no_comments):
        prohibited.add("ML_antiquotation")
    return TheoryInfo(
        name=name,
        ref=ref,
        path=path,
        raw_imports=imports,
        declarations=frozenset(declarations),
        definitional_names=frozenset(definitional),
        command_stream=commands_only,
        escapes=tuple(escapes),
        prohibited_commands=tuple(sorted(prohibited)),
    )


def is_base_isabelle_import(
    imported: str, trusted_sessions: set[str] | None = None
) -> bool:
    """Permit standard Isabelle2025-2 HOL/HOL-* imports and explicitly governed external sessions."""
    if imported in BASE_SESSIONS:
        return True
    allowed_ext = trusted_sessions or set()
    if "." in imported and "/" not in imported:
        prefix, rest = imported.split(".", 1)
        if (
            prefix == "HOL" or prefix.startswith("HOL-") or prefix in allowed_ext
        ) and ISABELLE_NAME.fullmatch(rest):
            return True
    return False


def resolve_local_import(
    imported: str,
    known_theories: set[str],
    local_sessions: set[str] | None = None,
) -> list[str]:
    if imported in known_theories:
        return [imported]
    if "/" in imported:
        leaf = imported.rsplit("/", 1)[-1]
        if leaf in known_theories:
            return [leaf]
    if local_sessions and "." in imported and "/" not in imported:
        sess_prefix, leaf = imported.split(".", 1)
        if sess_prefix in local_sessions and leaf in known_theories:
            return [leaf]
    return []


def validate_isabelle_root(
    root_file: Path,
    expected_session: str,
    ref: str,
    problems: Problems,
    *,
    trusted_sessions: set[str] | None = None,
    local_sessions: set[str] | None = None,
) -> str | None:
    try:
        source = root_file.read_text(encoding="utf-8")
    except OSError as exc:
        problems.error(f"cannot read Isabelle ROOT {ref}: {exc}")
        return None
    no_comments, _, lex_errs = scan_isabelle_outer(source)
    for err in lex_errs:
        problems.error(f"Isabelle ROOT {ref} has {err}")
    for forbidden in ("quick_and_dirty", "skip_proofs", "document_build", "show_results"):
        if re.search(rf"\b{forbidden}\b", no_comments):
            problems.error(f"Isabelle ROOT {ref} contains prohibited option '{forbidden}'")
    session_decl = re.compile(
        rf'\bsession\s+(?:"{re.escape(expected_session)}"|{re.escape(expected_session)})'
        r'(?:\s*\([^)]*\))?\s*=\s*(?:"([^"]+)"|([A-Za-z][A-Za-z0-9_.\'-]*))\s*\+'
    )
    parent: str | None = None
    m = session_decl.search(no_comments)
    if not m:
        problems.error(
            f"Isabelle ROOT {ref} does not declare 'session {expected_session} = <Parent> +'"
        )
    else:
        parent = m.group(1) or m.group(2)
        sibling_locals = (local_sessions or set()) - {expected_session}
        allowed_parents = {"HOL", "Pure"} | (trusted_sessions or set()) | sibling_locals
        if parent == expected_session:
            problems.error(
                f"Isabelle ROOT {ref} session '{expected_session}' must not inherit from itself"
            )
        elif not (parent in allowed_parents or parent.startswith("HOL-")):
            problems.error(
                f"Isabelle ROOT {ref} session '{expected_session}' uses unpermitted parent session '{parent}' "
                "[fix: use HOL / HOL-*, another declared project Isabelle session, or declare external session in project.toml trusted_sessions]"
            )
    if ".." in no_comments:
        problems.error(f"Isabelle ROOT {ref} must not reference parent '..' paths")
    return parent


def find_sealed_unfoldings(
    consumer_command_stream: str,
    provider_theory: str,
    sealed_definitions: frozenset[str],
    exported_facts: set[str],
) -> list[str]:
    """Detect direct lexical references to unexported <def>_def or <def>.simps of a provider contract."""
    violations: list[str] = []
    for def_name in sorted(sealed_definitions):
        for suffix in ("_def", ".simps", ".elims", ".cases", ".induct"):
            fact_short = f"{def_name}{suffix}"
            fact_qualified = f"{provider_theory}.{fact_short}"
            if fact_qualified in exported_facts:
                continue
            pattern = re.compile(
                rf"(?<![A-Za-z0-9_.'-])(?:(?:[A-Za-z][A-Za-z0-9_'-]*\.)?{re.escape(provider_theory)}\.)?{re.escape(fact_short)}(?![A-Za-z0-9_'-])"
            )
            if pattern.search(consumer_command_stream):
                violations.append(fact_qualified)
    return sorted(set(violations))
