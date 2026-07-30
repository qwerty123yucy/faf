"""Load and validate the deliberately small FAF 7 project domain model."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import VERSION
from .canonical import file_sha256
from .errors import Problems
from .schema import (
    GIT_REVISION,
    ISABELLE_NAME,
    SHA256,
    array,
    check_id,
    check_schema,
    integer,
    load_toml,
    optional_array,
    table,
    text,
    unknown,
)

THEORY_HEADER = re.compile(
    r"\btheory\s+([A-Za-z][A-Za-z0-9_.'-]*)\s+imports\s+(.*?)\bbegin\b",
    re.DOTALL,
)
THEORY_TOKEN = re.compile(r'"([^"]+)"|([A-Za-z][A-Za-z0-9_./\'-]*)')
DECLARATION = re.compile(
    r"\b(?:theorem|lemma|corollary|proposition|definition|fun|primrec|inductive|"
    r"inductive_set|datatype|codatatype|typedef|locale|sublocale|interpretation)\s+"
    r"([A-Za-z][A-Za-z0-9_.'-]*)"
)
PROOF_ESCAPE = re.compile(r"\b(?:sorry|oops|admit|quick_and_dirty)\b")
EMBEDDED_CODE = re.compile(
    r"\b(?:SML_file|SML_file_debug|SML_file_no_debug|"
    r"ML|ML_export|ML_prf|ML_val|ML_command|ML_file|ML_file_debug|ML_file_no_debug|"
    r"setup|local_setup|method_setup|attribute_setup|simproc_setup|oracle|"
    r"declaration|syntax_declaration|parse_ast_translation|parse_translation|"
    r"print_translation|typed_print_translation|print_ast_translation)\b"
)

LEVELS = {"original", "project", "formal"}
TARGETS = {"formal", "c"}
OUTCOMES = {"proved", "refuted", "blocked"}
REPOSITORY_ROLES = {"proof", "implementation", "support"}
BLOCKERS = {"authority", "model", "implementation", "adapter", "tool", "resources"}
ADAPTERS = {"isabelle.v1"}


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def local_import_candidates(imported: str, names: set[str]) -> list[str]:
    """Resolve Isabelle path qualifiers against known local theory headers."""

    if imported in names:
        return [imported]
    if "/" not in imported:
        return []
    leaf = imported.rsplit("/", 1)[-1]
    return sorted(
        name
        for name in names
        if name == leaf
    )


def strip_isabelle_comments(source: str) -> str:
    """Remove nested Isabelle comments for conservative lexical checks."""

    result: list[str] = []
    index = 0
    depth = 0
    while index < len(source):
        pair = source[index : index + 2]
        if pair == "(*":
            depth += 1
            result.append("  ")
            index += 2
        elif pair == "*)" and depth:
            depth -= 1
            result.append("  ")
            index += 2
        else:
            char = source[index]
            result.append("\n" if depth and char == "\n" else (" " if depth else char))
            index += 1
    return "".join(result)


def strip_isabelle_literals(source: str) -> str:
    """Remove quoted strings and cartouches while preserving line structure."""

    result: list[str] = []
    index = 0
    quoted = False
    cartouche_depth = 0
    while index < len(source):
        if not quoted and source.startswith(r"\<open>", index):
            cartouche_depth += 1
            result.extend(" " * len(r"\<open>"))
            index += len(r"\<open>")
            continue
        if cartouche_depth and source.startswith(r"\<close>", index):
            cartouche_depth -= 1
            result.extend(" " * len(r"\<close>"))
            index += len(r"\<close>")
            continue
        char = source[index]
        if not cartouche_depth and char == '"':
            quoted = not quoted
            result.append(" ")
        elif quoted and char == "\\" and index + 1 < len(source):
            result.extend("  ")
            index += 1
        else:
            hidden = quoted or bool(cartouche_depth)
            result.append("\n" if hidden and char == "\n" else (" " if hidden else char))
        index += 1
    return "".join(result)


def parse_theory(path: Path, problems: Problems, label: str) -> dict[str, Any]:
    try:
        source = path.read_text(encoding="utf-8")
    except OSError as exc:
        problems.error(f"cannot read {label}: {exc}")
        return {
            "name": "",
            "imports": [],
            "declarations": set(),
            "escapes": [],
            "embedded_code": [],
        }
    lexical = strip_isabelle_comments(source)
    match = THEORY_HEADER.search(lexical)
    if not match:
        problems.error(f"{label} has no parseable theory/imports/begin header")
        return {
            "name": "",
            "imports": [],
            "declarations": set(),
            "escapes": [],
            "embedded_code": [],
        }
    name, imports_source = match.groups()
    imports = [left or right for left, right in THEORY_TOKEN.findall(imports_source)]
    commands = strip_isabelle_literals(lexical)
    escapes = sorted(set(PROOF_ESCAPE.findall(commands)))
    embedded_code = sorted(set(EMBEDDED_CODE.findall(commands)))
    return {
        "name": name,
        "imports": imports,
        "declarations": set(DECLARATION.findall(lexical)),
        "escapes": escapes,
        "embedded_code": embedded_code,
    }


class Project:
    """A source candidate before Git freezing or tool execution."""

    def __init__(self, root: Path, repository_roots: dict[str, Path] | None = None):
        self.root = root.resolve()
        self._snapshot_roots = (
            {ident: path.resolve() for ident, path in repository_roots.items()}
            if repository_roots is not None
            else None
        )
        self.problems = Problems()
        self.baseline_path = self.root / "assurance" / "baseline.toml"
        self.baseline = load_toml(self.baseline_path, self.problems, "baseline")
        self.repositories: dict[str, dict[str, Any]] = {}
        self.repository_roots: dict[str, Path] = {}
        self.profiles: dict[str, dict[str, Any]] = {}
        self.subjects: dict[str, dict[str, Any]] = {}
        self.requirements: dict[str, dict[str, Any]] = {}
        self.modules: dict[str, dict[str, Any]] = {}
        self.theories: dict[str, dict[str, Any]] = {}
        self.claims: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, dict[str, Any]] = {}
        self.input_paths: set[Path] = {self.baseline_path}
        self._load_baseline()
        self._load_requirements()
        self._load_modules()
        self._load_jobs()
        self._load_claims()
        self._check_complete_claims()
        self._check_local_theory_closure()

    def _manifest_path(self, key: str, default: str) -> Path:
        raw = self.baseline.get(key, default)
        if not isinstance(raw, str) or not raw:
            self.problems.error(f"baseline.{key} must be a relative path")
            raw = default
        path = (self.root / raw).resolve()
        if not path.is_relative_to(self.root):
            self.problems.error(f"baseline.{key} escapes project root")
        self.input_paths.add(path)
        return path

    def _load_baseline(self) -> None:
        doc = self.baseline
        unknown(
            doc,
            {
                "schema_version",
                "framework_version",
                "id",
                "profile",
                "requirements",
                "modules",
                "claims",
                "jobs",
                "repositories",
                "change",
            },
            "baseline",
            self.problems,
        )
        check_schema(doc, "baseline", self.problems)
        if doc.get("framework_version") != VERSION:
            self.problems.error(f"baseline.framework_version must be {VERSION}")
        baseline_id = text(doc, "id", "baseline", self.problems)
        check_id(baseline_id, "baseline.id", self.problems)
        profile = text(doc, "profile", "baseline", self.problems)
        check_id(profile, "baseline.profile", self.problems)
        repositories = array(doc, "repositories", "baseline", self.problems)
        proof_count = 0
        for number, item in enumerate(repositories, 1):
            label = f"baseline.repositories[{number}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(item, {"id", "role", "path", "revision"}, label, self.problems)
            ident = text(item, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems, module=True)
            role = text(item, "role", label, self.problems)
            raw_path = text(item, "path", label, self.problems)
            revision = text(item, "revision", label, self.problems)
            if role not in REPOSITORY_ROLES:
                self.problems.error(f"{label}.role must be one of {sorted(REPOSITORY_ROLES)}")
            if ident in self.repositories:
                self.problems.error(f"duplicate repository id: {ident}")
            if self._snapshot_roots is not None and ident in self._snapshot_roots:
                root = self._snapshot_roots[ident]
            else:
                root = (self.root / raw_path).resolve() if raw_path else self.root
            self.repositories[ident] = item
            self.repository_roots[ident] = root
            if role == "proof":
                proof_count += 1
                if root != self.root:
                    self.problems.error("the proof repository path must be project root")
                if revision != "clean-head":
                    self.problems.error("the proof repository revision must be clean-head")
            elif not GIT_REVISION.fullmatch(revision):
                self.problems.error(f"{label}.revision must be a full Git object id")
        if proof_count != 1:
            self.problems.error("baseline must declare exactly one proof repository")
        change = table(doc, "change", "baseline", self.problems)
        self._validate_change(change)

    def _validate_change(self, change: dict[str, Any]) -> None:
        unknown(change, {"summary", "parent", "requirements", "implementations"}, "change", self.problems)
        text(change, "summary", "change", self.problems)
        parent = text(change, "parent", "change", self.problems)
        if parent != "initial" and not SHA256.fullmatch(parent):
            self.problems.error("change.parent must be initial or a SHA-256 bundle id")
        decision_ids: set[str] = set()
        for number, item in enumerate(optional_array(change, "requirements", "change", self.problems), 1):
            label = f"change.requirements[{number}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(item, {"id", "decision", "reason"}, label, self.problems)
            ident = text(item, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems)
            if ident in decision_ids:
                self.problems.error(f"duplicate requirement decision id: {ident}")
            decision_ids.add(ident)
            decision = text(item, "decision", label, self.problems)
            text(item, "reason", label, self.problems)
            if decision:
                path = self.resolve_ref(decision, f"{label}.decision")
                self.input_paths.add(path)
        changed_repositories: set[str] = set()
        for number, item in enumerate(optional_array(change, "implementations", "change", self.problems), 1):
            label = f"change.implementations[{number}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(item, {"repository", "reason", "diagnostic"}, label, self.problems)
            repository = text(item, "repository", label, self.problems)
            text(item, "reason", label, self.problems)
            if self.repositories.get(repository, {}).get("role") != "implementation":
                self.problems.error(f"{label}.repository must name an implementation repository")
            diagnostic = item.get("diagnostic")
            if diagnostic is not None and (
                not isinstance(diagnostic, str) or not SHA256.fullmatch(diagnostic)
            ):
                self.problems.error(f"{label}.diagnostic must be a SHA-256 bundle id")
            if repository in changed_repositories:
                self.problems.error(f"duplicate implementation change: {repository}")
            changed_repositories.add(repository)
        if parent == "initial" and (
            change.get("requirements") or change.get("implementations")
        ):
            self.problems.error("initial change must not contain transition records")

    def resolve_ref(self, value: str, label: str) -> Path:
        if ":" not in value:
            self.problems.error(f"{label} must use repository:path syntax")
            return self.root / "__invalid__"
        repository, relative = value.split(":", 1)
        root = self.repository_roots.get(repository)
        if root is None:
            self.problems.error(f"{label} references unknown repository: {repository}")
            return self.root / "__invalid__"
        if not relative or Path(relative).is_absolute():
            self.problems.error(f"{label} must use a non-empty relative path")
            return root / "__invalid__"
        try:
            path = (root / relative).resolve()
        except (OSError, RuntimeError) as exc:
            self.problems.error(f"{label} cannot be resolved safely: {exc}")
            return root / "__invalid__"
        if not path.is_relative_to(root):
            self.problems.error(f"{label} escapes repository {repository}")
        return path

    def repository_for(self, path: Path) -> str:
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError):
            return ""
        candidates = [
            (ident, root)
            for ident, root in self.repository_roots.items()
            if resolved.is_relative_to(root)
        ]
        if not candidates:
            return ""
        return max(candidates, key=lambda item: len(item[1].parts))[0]

    def _load_requirements(self) -> None:
        path = self._manifest_path("requirements", "assurance/requirements.toml")
        doc = load_toml(path, self.problems, "requirements")
        unknown(doc, {"schema_version", "profiles", "subjects", "requirements"}, "requirements", self.problems)
        check_schema(doc, "requirements", self.problems)
        for number, item in enumerate(optional_array(doc, "profiles", "requirements", self.problems), 1):
            label = f"profiles[{number}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(item, {"id", "source"}, label, self.problems)
            ident = text(item, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems)
            source = text(item, "source", label, self.problems)
            if ident in self.profiles:
                self.problems.error(f"duplicate profile: {ident}")
            self.profiles[ident] = item
            if source:
                source_path = self.resolve_ref(source, f"{label}.source")
                self.input_paths.add(source_path)
        for number, item in enumerate(optional_array(doc, "subjects", "requirements", self.problems), 1):
            label = f"subjects[{number}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(item, {"id", "source", "repositories"}, label, self.problems)
            ident = text(item, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems)
            source = text(item, "source", label, self.problems)
            repositories = array(item, "repositories", label, self.problems)
            if len(repositories) != len(set(value for value in repositories if isinstance(value, str))):
                self.problems.error(f"{label}.repositories must not contain duplicates")
            for repository in repositories:
                if not isinstance(repository, str) or repository not in self.repositories:
                    self.problems.error(f"{label} references unknown repository: {repository}")
                elif self.repositories[repository].get("role") != "implementation":
                    self.problems.error(f"{label} repository is not implementation: {repository}")
            if ident in self.subjects:
                self.problems.error(f"duplicate subject: {ident}")
            self.subjects[ident] = item
            if source:
                source_path = self.resolve_ref(source, f"{label}.source")
                self.input_paths.add(source_path)
        for number, item in enumerate(optional_array(doc, "requirements", "requirements", self.problems), 1):
            label = f"requirements[{number}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(
                item,
                {"id", "level", "source", "parents", "profile", "subject", "target"},
                label,
                self.problems,
            )
            ident = text(item, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems)
            level = text(item, "level", label, self.problems)
            source = text(item, "source", label, self.problems)
            if level not in LEVELS:
                self.problems.error(f"{label}.level must be one of {sorted(LEVELS)}")
            if ident in self.requirements:
                self.problems.error(f"duplicate requirement: {ident}")
            self.requirements[ident] = item
            if source:
                source_path = self.resolve_ref(source, f"{label}.source")
                self.input_paths.add(source_path)
        for ident, item in self.requirements.items():
            self._validate_requirement(ident, item)
        active_profile = self.baseline.get("profile")
        if not isinstance(active_profile, str) or active_profile not in self.profiles:
            self.problems.error("baseline.profile does not exist")

    def _validate_requirement(self, ident: str, item: dict[str, Any]) -> None:
        level = item.get("level")
        parent_values = item.get("parents")
        parents = parent_values if isinstance(parent_values, list) else []
        profile = item.get("profile")
        subject = item.get("subject")
        target = item.get("target")
        if level == "original":
            for field in ("parents", "profile", "subject", "target"):
                if field in item:
                    self.problems.error(f"requirement {ident}: original must not declare {field}")
        elif level == "project":
            self._validate_requirement_parents(ident, parent_values, "original")
            if not isinstance(profile, str) or profile not in self.profiles:
                self.problems.error(f"requirement {ident}: unknown profile {profile}")
            if not isinstance(subject, str) or subject not in self.subjects:
                self.problems.error(f"requirement {ident}: unknown subject {subject}")
            if target is not None:
                self.problems.error(f"requirement {ident}: project must not declare target")
        elif level == "formal":
            self._validate_requirement_parents(ident, parent_values, "project")
            projects = [
                self.requirements[parent]
                for parent in parents
                if isinstance(parent, str) and parent in self.requirements
            ]
            if (
                not isinstance(profile, str)
                or profile not in self.profiles
                or any(project.get("profile") != profile for project in projects)
            ):
                self.problems.error(f"requirement {ident}: profile mismatch")
            if (
                not isinstance(subject, str)
                or subject not in self.subjects
                or any(project.get("subject") != subject for project in projects)
            ):
                self.problems.error(f"requirement {ident}: subject mismatch")
            if not isinstance(target, str) or target not in TARGETS:
                self.problems.error(f"requirement {ident}: target must be one of {sorted(TARGETS)}")
            if target == "c" and not (
                isinstance(subject, str)
                and self.subjects.get(subject, {}).get("repositories")
            ):
                self.problems.error(f"requirement {ident}: C target requires implementation repositories")

    def _validate_requirement_parents(
        self, ident: str, value: Any, expected_level: str
    ) -> None:
        if not isinstance(value, list) or not value:
            self.problems.error(f"requirement {ident}: parents must be a non-empty array")
            return
        if any(not isinstance(parent, str) for parent in value):
            self.problems.error(f"requirement {ident}: parents must contain requirement ids")
        string_parents = [parent for parent in value if isinstance(parent, str)]
        if len(string_parents) != len(set(string_parents)):
            self.problems.error(f"requirement {ident}: parents must not contain duplicates")
        for parent in string_parents:
            if self.requirements.get(parent, {}).get("level") != expected_level:
                self.problems.error(
                    f"requirement {ident}: every parent must be {expected_level}"
                )

    def governed_projection(self) -> dict[str, Any]:
        active = self.active_requirement_ids()
        requirements = {ident: self.requirements[ident] for ident in active}
        formal = [item for item in requirements.values() if item.get("level") == "formal"]
        subject_ids = sorted({str(item["subject"]) for item in formal})
        originals_for: dict[str, set[str]] = {}
        for item in formal:
            originals: set[str] = set()
            for project_id in _strings(item.get("parents")):
                project = requirements.get(str(project_id), {})
                for original_id in _strings(project.get("parents")):
                    original = requirements.get(str(original_id), {})
                    if isinstance(original.get("id"), str):
                        originals.add(str(original["id"]))
            originals_for[str(item["id"])] = originals
        original_ids = sorted(
            {
                original
                for originals in originals_for.values()
                for original in originals
            }
        )
        protected = [self.profiles[str(self.baseline["profile"])]["source"]]
        protected.extend(self.subjects[ident]["source"] for ident in subject_ids)
        protected.extend(self.requirements[ident]["source"] for ident in original_ids)
        files = {
            ref: file_sha256(self.resolve_ref(ref, "governed source"))
            for ref in sorted(set(protected))
        }
        obligations = sorted(
            {
                (
                    original,
                    str(item["profile"]),
                    str(item["subject"]),
                    str(item["target"]),
                )
                for item in formal
                for original in originals_for.get(str(item.get("id")), set())
            }
        )
        return {
            "schema_version": 1,
            "profile": self.baseline.get("profile"),
            "subjects": [
                {
                    "id": ident,
                    "repositories": sorted(self.subjects[ident].get("repositories", [])),
                }
                for ident in subject_ids
            ],
            "obligations": [
                {
                    "original": original,
                    "profile": profile,
                    "subject": subject,
                    "target": target,
                }
                for original, profile, subject, target in obligations
            ],
            "files": files,
        }

    def active_requirement_ids(self) -> set[str]:
        active_profile = self.baseline.get("profile")
        formal = {
            ident
            for ident, item in self.requirements.items()
            if item.get("level") == "formal" and item.get("profile") == active_profile
        }
        project = {
            str(parent)
            for ident in formal
            for parent in _strings(self.requirements[ident].get("parents"))
        }
        original = {
            str(parent)
            for ident in project
            if ident in self.requirements
            for parent in _strings(self.requirements[ident].get("parents"))
        }
        return formal | project | original

    def ref_for_path(self, path: Path) -> str:
        repository = self.repository_for(path)
        if not repository:
            return str(path)
        return f"{repository}:{path.resolve().relative_to(self.repository_roots[repository]).as_posix()}"

    def _load_modules(self) -> None:
        path = self._manifest_path("modules", "assurance/modules.toml")
        doc = load_toml(path, self.problems, "modules")
        unknown(doc, {"schema_version", "modules"}, "modules", self.problems)
        check_schema(doc, "modules", self.problems)
        for number, item in enumerate(optional_array(doc, "modules", "modules", self.problems), 1):
            label = f"modules[{number}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(item, {"id", "theories", "public", "dependencies"}, label, self.problems)
            ident = text(item, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems, module=True)
            theories = array(item, "theories", label, self.problems)
            public = array(item, "public", label, self.problems)
            dependencies = array(item, "dependencies", label, self.problems)
            if not theories:
                self.problems.error(f"{label}.theories must not be empty")
            if len(public) != len(set(value for value in public if isinstance(value, str))):
                self.problems.error(f"{label}.public must not contain duplicates")
            if len(dependencies) != len(set(value for value in dependencies if isinstance(value, str))):
                self.problems.error(f"{label}.dependencies must not contain duplicates")
            if ident in self.modules:
                self.problems.error(f"duplicate module: {ident}")
            self.modules[ident] = {
                **item,
                "theories": theories,
                "public": public,
                "dependencies": dependencies,
            }
            for theory_ref in theories:
                if not isinstance(theory_ref, str):
                    self.problems.error(f"{label}.theories must contain repository:path references")
                    continue
                theory_path = self.resolve_ref(theory_ref, f"{label}.theories")
                self.input_paths.add(theory_path)
                info = parse_theory(theory_path, self.problems, theory_ref)
                name = info["name"]
                if name in self.theories:
                    self.problems.error(f"theory has multiple owners: {name}")
                self.theories[name] = {
                    **info,
                    "module": ident,
                    "path": theory_path,
                    "ref": theory_ref,
                }
                if info["escapes"]:
                    self.problems.error(
                        f"{theory_ref} contains proof escape tokens: {info['escapes']}"
                    )
                if info["embedded_code"]:
                    self.problems.error(
                        f"{theory_ref} contains embedded Isabelle/ML commands: "
                        f"{info['embedded_code']}"
                    )
        for ident, item in self.modules.items():
            owned = {name for name, info in self.theories.items() if info["module"] == ident}
            for name in item.get("public", []):
                if not isinstance(name, str) or name not in owned:
                    self.problems.error(f"module {ident} public theory is not owned: {name}")
            for dependency in item.get("dependencies", []):
                if not isinstance(dependency, str) or dependency not in self.modules:
                    self.problems.error(f"module {ident} has unknown dependency: {dependency}")
                elif dependency == ident:
                    self.problems.error(f"module {ident} must not depend on itself")
        theory_names = set(self.theories)
        for name, info in self.theories.items():
            normalized: list[str] = []
            for imported in info["imports"]:
                candidates = local_import_candidates(imported, theory_names)
                if len(candidates) > 1:
                    self.problems.error(
                        f"theory {name} has ambiguous local import {imported}: {candidates}"
                    )
                    normalized.append(imported)
                else:
                    normalized.append(candidates[0] if candidates else imported)
            info["imports"] = normalized
        for name, info in self.theories.items():
            consumer = info["module"]
            allowed = {
                value
                for value in self.modules.get(consumer, {}).get("dependencies", [])
                if isinstance(value, str)
            }
            for imported in info["imports"]:
                candidates = local_import_candidates(imported, set(self.theories))
                if not candidates:
                    continue
                imported_name = candidates[0]
                provider_info = self.theories[imported_name]
                provider = provider_info["module"]
                if provider == consumer:
                    continue
                if provider not in allowed:
                    self.problems.error(
                        f"theory {name} imports module {provider} without dependency"
                    )
                provider_public = {
                    value
                    for value in self.modules[provider].get("public", [])
                    if isinstance(value, str)
                }
                if imported_name not in provider_public:
                    self.problems.error(f"theory {name} imports private theory {imported_name}")
        self._check_module_cycles()

    def _check_module_cycles(self) -> None:
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(module: str, trail: list[str]) -> None:
            if module in visiting:
                self.problems.error("module dependency cycle: " + " -> ".join(trail + [module]))
                return
            if module in visited:
                return
            visiting.add(module)
            for dependency in self.modules.get(module, {}).get("dependencies", []):
                if isinstance(dependency, str) and dependency in self.modules:
                    visit(dependency, trail + [module])
            visiting.remove(module)
            visited.add(module)

        for module in self.modules:
            visit(module, [])

    def _load_jobs(self) -> None:
        job_refs = array(self.baseline, "jobs", "baseline", self.problems)
        seen_paths: set[Path] = set()
        for number, job_ref in enumerate(job_refs, 1):
            if not isinstance(job_ref, str):
                self.problems.error(
                    f"baseline.jobs[{number}] must be a repository:path reference"
                )
                continue
            path = self.resolve_ref(job_ref, f"baseline.jobs[{number}]")
            if path in seen_paths:
                self.problems.error(f"duplicate job manifest: {job_ref}")
                continue
            seen_paths.add(path)
            self.input_paths.add(path)
            doc = load_toml(path, self.problems, f"job {path.name}")
            label = f"job {path.name}"
            unknown(
                doc,
                {
                    "schema_version",
                    "id",
                    "adapter",
                    "session_root",
                    "session",
                    "timeout_seconds",
                    "memory_mb",
                },
                label,
                self.problems,
            )
            check_schema(doc, label, self.problems)
            ident = text(doc, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems)
            adapter = text(doc, "adapter", label, self.problems)
            if adapter not in ADAPTERS:
                self.problems.error(f"{label}.adapter is not supported: {adapter}")
            if adapter == "isabelle.v1":
                session_root = text(doc, "session_root", label, self.problems)
                session = text(doc, "session", label, self.problems)
                if session_root:
                    root_path = self.resolve_ref(session_root, f"{label}.session_root")
                    if not root_path.is_dir():
                        self.problems.error(f"{label}.session_root must be a directory")
                if session and not ISABELLE_NAME.fullmatch(session):
                    self.problems.error(f"{label}.session is not an Isabelle identifier")
            timeout = integer(doc, "timeout_seconds", label, self.problems)
            memory = integer(doc, "memory_mb", label, self.problems)
            if not 1 <= timeout <= 86400:
                self.problems.error(f"{label}.timeout_seconds must be in 1..86400")
            if not 512 <= memory <= 131072:
                self.problems.error(f"{label}.memory_mb must be in 512..131072")
            if ident in self.jobs:
                self.problems.error(f"duplicate job: {ident}")
            self.jobs[ident] = doc

    def _load_claims(self) -> None:
        path = self._manifest_path("claims", "assurance/claims.toml")
        doc = load_toml(path, self.problems, "claims")
        unknown(doc, {"schema_version", "claims"}, "claims", self.problems)
        check_schema(doc, "claims", self.problems)
        allowed = {
            "id",
            "module",
            "requirement",
            "outcome",
            "summary",
            "evidence",
            "proof",
            "refutation",
            "reason",
            "blocker",
            "established",
            "supporting_evidence",
        }
        for number, item in enumerate(optional_array(doc, "claims", "claims", self.problems), 1):
            label = f"claims[{number}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(item, allowed, label, self.problems)
            ident = text(item, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems)
            if ident in self.claims:
                self.problems.error(f"duplicate claim: {ident}")
            self.claims[ident] = item
        for ident, item in self.claims.items():
            self._validate_claim(ident, item)

    def _anchor(self, value: Any, label: str) -> dict[str, Any]:
        if not isinstance(value, dict):
            self.problems.error(f"{label} must be a theorem anchor table")
            return {}
        allowed = {"theory", "theorem"}
        unknown(value, allowed, label, self.problems)
        theory = text(value, "theory", label, self.problems)
        theorem = text(value, "theorem", label, self.problems)
        if theory not in self.theories:
            self.problems.error(f"{label}.theory is not module-owned: {theory}")
        if theorem and not ISABELLE_NAME.fullmatch(theorem):
            self.problems.error(f"{label}.theorem is not an Isabelle identifier")
        elif theory in self.theories and theorem not in self.theories[theory]["declarations"]:
            self.problems.error(f"{label}.theorem is not declared in {theory}: {theorem}")
        return {"theory": theory, "theorem": theorem}

    def _validate_claim(self, ident: str, item: dict[str, Any]) -> None:
        label = f"claim {ident}"
        module = text(item, "module", label, self.problems)
        requirement_id = text(item, "requirement", label, self.problems)
        outcome = text(item, "outcome", label, self.problems)
        text(item, "summary", label, self.problems)
        requirement = self.requirements.get(requirement_id, {})
        if module not in self.modules:
            self.problems.error(f"{label}.module does not exist: {module}")
        if requirement.get("level") != "formal":
            self.problems.error(f"{label}.requirement must be formal")
        target = requirement.get("target")
        if requirement.get("profile") != self.baseline.get("profile"):
            self.problems.error(f"{label}.requirement is outside the active profile")
        if outcome not in OUTCOMES:
            self.problems.error(f"{label}.outcome must be one of {sorted(OUTCOMES)}")
        if not isinstance(target, str) or target not in TARGETS:
            self.problems.error(f"{label}.target must be one of {sorted(TARGETS)}")
        if outcome == "proved":
            evidence = text(item, "evidence", label, self.problems)
            proof = self._anchor(item.get("proof"), f"{label}.proof")
            if self.theories.get(proof.get("theory"), {}).get("module") != module:
                self.problems.error(f"{label}.proof must belong to claim module")
            job = self.jobs.get(evidence)
            if not job:
                self.problems.error(f"{label}.evidence job does not exist: {evidence}")
            elif target == "formal" and job.get("adapter") != "isabelle.v1":
                self.problems.error(f"{label}: formal proof requires isabelle.v1")
            if target == "c":
                self.problems.error(
                    f"{label}: C proof is unavailable until a qualified Xvisor refinement adapter exists"
                )
            for forbidden in {"refutation", "reason", "blocker", "established", "supporting_evidence"}:
                if forbidden in item:
                    self.problems.error(f"{label}: proved must not contain {forbidden}")
        elif outcome == "refuted":
            evidence = text(item, "evidence", label, self.problems)
            refutation = self._anchor(item.get("refutation"), f"{label}.refutation")
            text(item, "reason", label, self.problems)
            if self.theories.get(refutation.get("theory"), {}).get("module") != module:
                self.problems.error(f"{label}.refutation must belong to claim module")
            job = self.jobs.get(evidence)
            if not job:
                self.problems.error(f"{label}.evidence job does not exist: {evidence}")
            elif target == "formal" and job.get("adapter") != "isabelle.v1":
                self.problems.error(f"{label}: formal refutation requires isabelle.v1")
            if target == "c":
                self.problems.error(
                    f"{label}: C refutation is unavailable until a qualified Xvisor refinement adapter exists"
                )
            for forbidden in {"proof", "blocker", "established", "supporting_evidence"}:
                if forbidden in item:
                    self.problems.error(f"{label}: refuted must not contain {forbidden}")
        elif outcome == "blocked":
            text(item, "reason", label, self.problems)
            blocker = text(item, "blocker", label, self.problems)
            if blocker not in BLOCKERS:
                self.problems.error(f"{label}.blocker must be one of {sorted(BLOCKERS)}")
            if "evidence" in item:
                self.problems.error(f"{label}: blocked must not contain target evidence")
            established = item.get("established", [])
            if not isinstance(established, list):
                self.problems.error(f"{label}.established must be an array")
                established = []
            for number, anchor in enumerate(established, 1):
                value = self._anchor(anchor, f"{label}.established[{number}]")
                if self.theories.get(value.get("theory"), {}).get("module") != module:
                    self.problems.error(
                        f"{label}.established[{number}] must belong to claim module"
                    )
            supporting = item.get("supporting_evidence")
            if established:
                if not isinstance(supporting, str) or supporting not in self.jobs:
                    self.problems.error(f"{label}: established theorems require supporting_evidence job")
                elif self.jobs[supporting].get("adapter") != "isabelle.v1":
                    self.problems.error(f"{label}: established theorems require isabelle.v1")
            elif supporting is not None:
                self.problems.error(f"{label}: supporting_evidence requires established theorems")
            for forbidden in {"proof", "refutation"}:
                if forbidden in item:
                    self.problems.error(f"{label}: blocked must not contain {forbidden}")

    def _check_complete_claims(self) -> None:
        active_profile = self.baseline.get("profile")
        for ident, requirement in self.requirements.items():
            if requirement.get("level") != "formal" or requirement.get("profile") != active_profile:
                continue
            matches = [claim for claim in self.claims.values() if claim.get("requirement") == ident]
            if len(matches) != 1:
                self.problems.error(f"active formal requirement {ident} must have exactly one final claim")

    def _check_local_theory_closure(self) -> None:
        discovered: dict[str, Path] = {}
        for repository_root in self.repository_roots.values():
            if not repository_root.is_dir():
                continue
            for path in sorted(repository_root.rglob("*.thy")):
                if not path.is_file() or path.is_symlink():
                    continue
                scratch = Problems()
                info = parse_theory(path, scratch, str(path))
                name = info.get("name")
                if name and name in discovered and discovered[name] != path:
                    self.problems.error(
                        f"local theory name is ambiguous: {name}: "
                        f"{discovered[name]} and {path}"
                    )
                elif name:
                    discovered[name] = path
        declared = set(self.theories)
        for name, info in self.theories.items():
            for imported in info["imports"]:
                candidates = local_import_candidates(imported, set(discovered))
                if len(candidates) > 1:
                    self.problems.error(
                        f"theory {name} has ambiguous local import {imported}: {candidates}"
                    )
                    continue
                if candidates and candidates[0] not in declared:
                    local_name = candidates[0]
                    self.problems.error(
                        f"theory {name} imports undeclared local theory {local_name}: {discovered[local_name]}"
                    )

    def anchors_for_job(self, job_id: str) -> list[dict[str, str]]:
        anchors: list[dict[str, str]] = []
        for claim_id, claim in self.claims.items():
            if claim.get("evidence") == job_id:
                field = "proof" if claim.get("outcome") == "proved" else "refutation"
                anchor = claim.get(field)
                if isinstance(anchor, dict):
                    anchors.append(
                        {
                            "id": f"{claim_id}:{field}",
                            "claim": claim_id,
                            "role": field,
                            "theory": str(anchor.get("theory", "")),
                            "theorem": str(anchor.get("theorem", "")),
                        }
                    )
            if claim.get("supporting_evidence") == job_id:
                for number, anchor in enumerate(claim.get("established", []), 1):
                    anchors.append(
                        {
                            "id": f"{claim_id}:established:{number}",
                            "claim": claim_id,
                            "role": "established",
                            "theory": str(anchor.get("theory", "")),
                            "theorem": str(anchor.get("theorem", "")),
                        }
                    )
        return anchors

    def active_jobs(self) -> list[str]:
        return sorted(
            {
                str(value)
                for claim in self.claims.values()
                for value in (claim.get("evidence"), claim.get("supporting_evidence"))
                if isinstance(value, str)
            }
        )

    def contract_requirements(self) -> dict[str, list[dict[str, Any]]]:
        active = self.active_requirement_ids()
        active_profile = str(self.baseline.get("profile", ""))
        subject_ids = sorted(
            {
                str(item.get("subject"))
                for ident, item in self.requirements.items()
                if ident in active and item.get("level") == "formal"
            }
        )
        return {
            "profiles": [self.profiles[active_profile]] if active_profile in self.profiles else [],
            "subjects": [self.subjects[ident] for ident in subject_ids if ident in self.subjects],
            "requirements": [self.requirements[ident] for ident in sorted(active)],
        }

    def contract_claims(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for ident in sorted(self.claims):
            source = self.claims[ident]
            requirement = self.requirements.get(str(source.get("requirement")), {})
            result.append(
                {
                    **source,
                    "profile": requirement.get("profile"),
                    "subject": requirement.get("subject"),
                    "target": requirement.get("target"),
                }
            )
        return result

    def input_refs(self) -> list[str]:
        return sorted(self.ref_for_path(path) for path in self.input_paths)
