"""Unified typed domain model, single-source C & Isabelle2025-2 contract sealing, and tightened governed-boundary projection."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from . import SCHEMA_VERSION, VERSION
from .c_syntax import (
    active_stub_guards,
    extract_c_assumptions,
    extract_inline_function_names,
    find_calls_in_harness_assertions,
    parse_c_includes,
    validate_c_contract_header,
)
from .errors import Problems
from .isabelle_syntax import (
    TheoryInfo,
    find_sealed_unfoldings,
    is_base_isabelle_import,
    parse_theory_file,
    resolve_local_import,
    validate_isabelle_root,
)
from .schema import (
    C_IDENTIFIER,
    DEFINE_TOKEN,
    GIT_REVISION,
    ID,
    ISABELLE_NAME,
    LOWER_ID,
    QUALIFIED_FACT,
    UNWINDSET_TOKEN,
    array,
    check_id,
    check_schema,
    integer,
    load_toml,
    optional_table,
    optional_text,
    string_list,
    table,
    text,
    unknown,
)
from .schema_json import canonical_sha256, file_sha256

REPOSITORY_ROLES = {"proof", "implementation", "support"}
TIERS = {"bounded-c", "formal-proof"}
STATUSES = {"verified", "refuted", "open"}
ADAPTERS = {"cbmc.v1", "isabelle.v1"}
BLOCKERS = {"authority", "model", "implementation", "adapter", "tool", "resources"}
ARCHS = {"arm64", "arm32", "riscv64", "x86_64", "generic"}
CBMC_CHECKS = ("bounds", "pointer", "signed-overflow", "unsigned-overflow", "div-by-zero")


@dataclass(frozen=True)
class ProfileSpec:
    id: str
    arch: str
    source: str


@dataclass(frozen=True)
class RepoSlot:
    id: str
    role: str
    revision: str | None = None


@dataclass(frozen=True)
class ModuleSpec:
    id: str
    contracts: tuple[str, ...]
    exports: tuple[str, ...]
    private_patterns: tuple[str, ...]
    private_files: tuple[str, ...]
    dependencies: tuple[str, ...]
    bridge_note: str | None = None


@dataclass(frozen=True)
class IntentSpec:
    id: str
    source: str
    boundary: str | None
    repositories: tuple[str, ...]


@dataclass(frozen=True)
class CbmcSpec:
    harness: str
    entry: str
    sources: tuple[str, ...]
    includes: tuple[str, ...]
    defines: tuple[str, ...]
    unwind: int
    stubs: tuple[str, ...]
    disable_checks: tuple[str, ...]
    contract_header: str | None
    witnesses: tuple[str, ...]
    unwindset: tuple[str, ...] = ()
    entries: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "harness": self.harness,
            "entry": self.entry,
            "sources": list(self.sources),
            "includes": list(self.includes),
            "defines": list(self.defines),
            "unwind": self.unwind,
            "stubs": list(self.stubs),
            "witnesses": list(self.witnesses),
        }
        if len(self.entries) > 1:
            result["entries"] = list(self.entries)
        if self.unwindset:
            result["unwindset"] = list(self.unwindset)
        if self.contract_header is not None:
            result["contract_header"] = self.contract_header
        if self.disable_checks:
            result["disable_checks"] = list(self.disable_checks)
        return result


@dataclass(frozen=True)
class IsabelleSpec:
    session_root: str
    session: str
    theory: str
    theorem: str
    contract_predicate: str | None
    grounding: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "session_root": self.session_root,
            "session": self.session,
            "theory": self.theory,
            "theorem": self.theorem,
        }
        if self.contract_predicate is not None:
            result["contract_predicate"] = self.contract_predicate
        if self.grounding:
            result["grounding"] = list(self.grounding)
        return result


@dataclass(frozen=True)
class ObligationSpec:
    id: str
    intents: tuple[str, ...]
    module: str
    tier: str
    status: str
    summary: str
    adapter: str | None
    blocker: str | None
    reason: str | None
    cbmc: CbmcSpec | None
    isabelle: IsabelleSpec | None

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "id": self.id,
            "intents": list(self.intents),
            "module": self.module,
            "tier": self.tier,
            "status": self.status,
            "summary": self.summary,
        }
        if self.adapter is not None:
            result["adapter"] = self.adapter
        if self.blocker is not None:
            result["blocker"] = self.blocker
        if self.reason is not None:
            result["reason"] = self.reason
        if self.cbmc is not None:
            result["cbmc"] = self.cbmc.as_dict()
        if self.isabelle is not None:
            result["isabelle"] = self.isabelle.as_dict()
        return result

    def is_runnable_spec(self) -> bool:
        if self.adapter not in ADAPTERS:
            return False
        if self.tier == "bounded-c":
            return self.adapter == "cbmc.v1" and self.cbmc is not None
        if self.tier == "formal-proof":
            return self.adapter == "isabelle.v1" and self.isabelle is not None
        return False


def valid_repo_ref(value: str, repo_ids: set[str]) -> bool:
    if value.count(":") != 1 or "\\" in value:
        return False
    repo, rel = value.split(":", 1)
    if repo not in repo_ids or not rel:
        return False
    posix = PurePosixPath(rel)
    return not posix.is_absolute() and "." not in posix.parts and ".." not in posix.parts


def load_project_slots(project_root: Path, problems: Problems) -> dict[str, dict[str, str | None]]:
    """Bootstrap-read repository slots from assurance/project.toml before workspace inspection."""
    path = project_root.resolve() / "assurance" / "project.toml"
    doc = load_toml(path, problems, "project")
    if not doc:
        return {}
    entries = doc.get("repositories")
    if not isinstance(entries, list) or not entries:
        problems.error("project.repositories must be a non-empty array")
        return {}
    slots: dict[str, dict[str, str | None]] = {}
    proof_count = 0
    for idx, entry in enumerate(entries, 1):
        label = f"project.repositories[{idx}]"
        if not isinstance(entry, dict):
            problems.error(f"{label} must be a table")
            continue
        unknown(entry, {"id", "role", "revision"}, label, problems)
        ident = text(entry, "id", label, problems)
        check_id(ident, f"{label}.id", problems, lower=True)
        role = text(entry, "role", label, problems)
        revision = optional_text(entry, "revision", label, problems)
        if role not in REPOSITORY_ROLES:
            problems.error(f"{label}.role must be one of {sorted(REPOSITORY_ROLES)}")
        if role == "proof":
            proof_count += 1
            if ident != "proof":
                problems.error("the proof repository slot id must be 'proof'")
            if revision is not None:
                problems.error("the proof repository slot must not pin a static revision")
        elif revision is not None and not GIT_REVISION.fullmatch(revision):
            problems.error(f"{label}.revision must be a full 40/64-hex Git commit ID")
        if ident in slots:
            problems.error(f"duplicate repository id: {ident}")
            continue
        if ident:
            slots[ident] = {"role": role, "revision": revision}
    if proof_count != 1:
        problems.error("project.toml must declare exactly one proof repository")
    return slots


class AssuranceProject:
    """Loaded and validated FAF project against resolved repository roots."""

    def __init__(
        self,
        root: Path,
        repo_roots: dict[str, Path],
        *,
        target_obligation: str | None = None,
    ):
        self.root = root.resolve()
        self.repo_roots = {k: v.resolve() for k, v in repo_roots.items()}
        self.target_obligation = target_obligation
        self.problems = Problems()
        self.project_id = ""
        self.profile: ProfileSpec | None = None
        self.trusted_sessions: tuple[str, ...] = ()
        self.repositories: dict[str, RepoSlot] = {}
        self.modules: dict[str, ModuleSpec] = {}
        self.theories: dict[str, TheoryInfo] = {}
        self.theory_owner: dict[str, tuple[str, str]] = {}
        self.c_file_owner: dict[str, tuple[str, str]] = {}
        self._c_contract_includes: dict[str, tuple[str, ...]] = {}
        self._pure_contract_inlines: set[str] = set()
        self._deferred_private_thy_problems: list[tuple[str, str, Problems]] = []
        self.intents: dict[str, IntentSpec] = {}
        self.obligations: dict[str, ObligationSpec] = {}
        self.tracked_files: set[str] = set()

        self._load_project()
        self._load_modules()
        self._load_obligations()
        self._resolve_deferred_private_thy_problems()
        self._validate_module_graph_and_sealing()
        self._check_local_theory_closure()
        self._check_local_c_header_closure()

    def resolve_ref(
        self,
        ref: str,
        label: str,
        *,
        must_exist: bool = True,
        expect_dir: bool = False,
        track: bool = True,
    ) -> Path | None:
        if not valid_repo_ref(ref, set(self.repositories)):
            self.problems.error(
                f"{label} must be a clean 'repo:relative/path' reference: {ref} "
                f"[fix: prefix path with one of {sorted(self.repositories)}:]"
            )
            return None
        repo, rel = ref.split(":", 1)
        repo_root = self.repo_roots.get(repo)
        if repo_root is None:
            self.problems.error(f"{label} references unbound repository '{repo}'")
            return None
        candidate = (repo_root / rel).resolve()
        if not candidate.is_relative_to(repo_root):
            self.problems.error(f"{label} escapes repository '{repo}': {ref}")
            return None
        if must_exist:
            if expect_dir:
                if not candidate.is_dir():
                    self.problems.error(f"{label} directory does not exist: {ref}")
                    return None
            else:
                if not candidate.is_file() or candidate.is_symlink():
                    self.problems.error(f"{label} regular file does not exist: {ref}")
                    return None
                if track:
                    self.tracked_files.add(
                        f"{repo}:{candidate.relative_to(repo_root).as_posix()}"
                    )
        return candidate

    def ref_for_path(self, path: Path) -> str | None:
        resolved = path.resolve()
        matches = [
            (ident, root)
            for ident, root in self.repo_roots.items()
            if resolved.is_relative_to(root)
        ]
        if not matches:
            return None
        ident, root = max(matches, key=lambda item: len(item[1].parts))
        return f"{ident}:{resolved.relative_to(root).as_posix()}"

    def _expand_glob_ref(self, pattern_ref: str, label: str) -> list[tuple[str, Path]]:
        if ":" not in pattern_ref or "\\" in pattern_ref:
            self.problems.error(f"{label} must use 'repo:pattern' syntax: {pattern_ref}")
            return []
        repo, rel_pattern = pattern_ref.split(":", 1)
        if repo not in self.repositories or not rel_pattern or rel_pattern.startswith("/"):
            self.problems.error(f"{label} has invalid repository or pattern: {pattern_ref}")
            return []
        if ".." in PurePosixPath(rel_pattern).parts:
            self.problems.error(f"{label} pattern must not contain '..': {pattern_ref}")
            return []
        repo_root = self.repo_roots.get(repo)
        if repo_root is None:
            self.problems.error(f"{label} references unbound repository '{repo}'")
            return []
        if any(ch in rel_pattern for ch in "*?["):
            matched = sorted(
                p.resolve()
                for p in repo_root.glob(rel_pattern)
                if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(repo_root)
            )
            return [(f"{repo}:{p.relative_to(repo_root).as_posix()}", p) for p in matched]
        resolved = self.resolve_ref(pattern_ref, label, must_exist=True, track=True)
        return [(pattern_ref, resolved)] if resolved is not None else []

    def _load_project(self) -> None:
        rel = "assurance/project.toml"
        path = self.root / rel
        self.tracked_files.add(f"proof:{rel}")
        doc = load_toml(path, self.problems, "project")
        unknown(
            doc,
            {
                "schema_version",
                "id",
                "profile",
                "repositories",
                "modules",
                "obligations",
                "trusted_sessions",
            },
            "project",
            self.problems,
        )
        check_schema(doc, "project", self.problems)
        self.project_id = text(doc, "id", "project", self.problems)
        check_id(self.project_id, "project.id", self.problems)

        tsessions = string_list(doc, "trusted_sessions", "project", self.problems, optional=True)
        for sess in tsessions:
            if not ISABELLE_NAME.fullmatch(sess):
                self.problems.error(f"project.trusted_sessions contains invalid session name: {sess}")
        self.trusted_sessions = tuple(sorted(set(tsessions)))

        slots = load_project_slots(self.root, self.problems)
        for ident, info in slots.items():
            self.repositories[ident] = RepoSlot(
                id=ident,
                role=str(info["role"]),
                revision=info["revision"],
            )

        prof = table(doc, "profile", "project", self.problems)
        unknown(prof, {"id", "arch", "source"}, "project.profile", self.problems)
        prof_id = text(prof, "id", "project.profile", self.problems)
        check_id(prof_id, "project.profile.id", self.problems)
        arch = text(prof, "arch", "project.profile", self.problems)
        if arch and arch not in ARCHS:
            self.problems.error(f"project.profile.arch must be one of {sorted(ARCHS)}")
        prof_source = text(prof, "source", "project.profile", self.problems)
        if prof_source:
            self.resolve_ref(prof_source, "project.profile.source")
        self.profile = ProfileSpec(id=prof_id, arch=arch, source=prof_source)
        self._modules_manifest = optional_text(doc, "modules", "project", self.problems) or "assurance/modules.toml"
        self._obligations_manifest = optional_text(doc, "obligations", "project", self.problems) or "assurance/obligations.toml"

    def _manifest_file(self, rel: str, label: str) -> Path:
        ref = f"proof:{rel}"
        resolved = self.resolve_ref(ref, label, must_exist=True, track=True)
        return resolved if resolved is not None else (self.root / "__missing__")

    def _register_c_module_file(
        self, module_id: str, visibility: str, ref: str, path: Path
    ) -> None:
        if ref in self.c_file_owner:
            prev_mod, _ = self.c_file_owner[ref]
            self.problems.error(f"C module file '{ref}' is multiply owned ({prev_mod} and {module_id})")
            return
        self.c_file_owner[ref] = (module_id, visibility)
        if visibility == "contract":
            inc_list = validate_c_contract_header(path, ref, self.problems)
            self._c_contract_includes[ref] = tuple(inc_list)
            self._pure_contract_inlines |= extract_inline_function_names(path)

    def _load_modules(self) -> None:
        path = self._manifest_file(self._modules_manifest, "project.modules")
        doc = load_toml(path, self.problems, "modules")
        unknown(doc, {"schema_version", "modules"}, "modules", self.problems)
        check_schema(doc, "modules", self.problems)
        entries = array(doc, "modules", "modules", self.problems)
        if not entries:
            self.problems.error("modules.modules must not be empty")

        for idx, item in enumerate(entries, 1):
            label = f"modules[{idx}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(
                item,
                {"id", "contracts", "exports", "private", "dependencies", "bridge_note"},
                label,
                self.problems,
            )
            ident = text(item, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems, lower=True)
            contracts = string_list(item, "contracts", label, self.problems, optional=True)
            exports = string_list(item, "exports", label, self.problems, optional=True)
            private_patterns = string_list(item, "private", label, self.problems, optional=True)
            deps = string_list(item, "dependencies", label, self.problems, optional=True)
            bridge_note = optional_text(item, "bridge_note", label, self.problems)

            for exp in exports:
                if not QUALIFIED_FACT.fullmatch(exp):
                    self.problems.error(f"{label}.exports entry must be 'Theory.fact': {exp}")

            contract_refs: list[str] = []
            has_c_contract = False
            has_isa_contract = False
            for cref in contracts:
                if not cref.endswith((".thy", ".h")):
                    self.problems.error(
                        f"{label}.contracts must reference C contract (.h) or Isabelle2025-2 (.thy) files: {cref}"
                    )
                    continue
                cpath = self.resolve_ref(cref, f"{label}.contracts")
                if cpath is not None:
                    contract_refs.append(cref)
                    if cref.endswith(".thy"):
                        has_isa_contract = True
                        self._register_theory(ident, "contract", cref, cpath)
                    else:
                        has_c_contract = True
                        self._register_c_module_file(ident, "contract", cref, cpath)

            if has_c_contract and has_isa_contract and not bridge_note:
                self.problems.error(
                    f"module '{ident}' declares both C (.h) and Isabelle (.thy) contracts without a 'bridge_note' "
                    f"[fix: add bridge_note = \"...\" on module '{ident}' in modules.toml to document the C <-> Isabelle2025-2 projection]"
                )

            private_refs: list[str] = []
            contract_set = set(contract_refs)
            for pat in private_patterns:
                for pref, ppath in self._expand_glob_ref(pat, f"{label}.private"):
                    if not pref.endswith((".thy", ".h", ".c")):
                        self.problems.error(
                            f"{label}.private must match .thy, .h, or .c files: {pref}"
                        )
                        continue
                    if pref in contract_set or pref in private_refs:
                        continue
                    self.tracked_files.add(pref)
                    private_refs.append(pref)
                    if pref.endswith(".thy"):
                        self._register_theory(ident, "private", pref, ppath)
                    else:
                        self._register_c_module_file(ident, "private", pref, ppath)

            if ident in self.modules:
                self.problems.error(f"duplicate module id: {ident}")
                continue
            if ident:
                self.modules[ident] = ModuleSpec(
                    id=ident,
                    contracts=tuple(contract_refs),
                    exports=tuple(exports),
                    private_patterns=tuple(private_patterns),
                    private_files=tuple(sorted(private_refs)),
                    dependencies=tuple(deps),
                    bridge_note=bridge_note,
                )

        # Second pass on C contract headers: reject nested side-effecting calls inside assertions
        for cref, (owner, vis) in sorted(self.c_file_owner.items()):
            if vis == "contract" and cref.endswith(".h"):
                cpath = self.resolve_ref(cref, "contract header", must_exist=False, track=False)
                if cpath is not None and cpath.is_file():
                    for lineno, fn_name, callee, raw_cond in find_calls_in_harness_assertions(
                        cpath,
                        allowed_pure_callees=self._pure_contract_inlines,
                    ):
                        self.problems.error(
                            f"{cref}:{lineno}: contract function '{fn_name}' calls non-pure function '{callee}(...)' "
                            f"inside assertion '{raw_cond}' [fix: assign return values to local variables first]"
                        )

    def _register_theory(self, module_id: str, visibility: str, ref: str, path: Path) -> None:
        defer_private = visibility == "private" and self.target_obligation is not None
        sink = Problems() if defer_private else self.problems
        info = parse_theory_file(path, ref, sink)
        if info is None:
            if defer_private and not sink.ok:
                self._deferred_private_thy_problems.append((module_id, ref, sink))
            return
        if info.escapes:
            sink.error(
                f"theory {ref} contains prohibited proof escapes: {list(info.escapes)} "
                "[fix: finish the proof without sorry/oops/admit, or set obligation status='open']"
            )
        if info.prohibited_commands:
            sink.error(
                f"theory {ref} contains prohibited Isabelle commands/axioms: {list(info.prohibited_commands)} "
                "[fix: replace axiomatization/ML with definitions or locale/contract parameters]"
            )
        if defer_private and not sink.ok:
            self._deferred_private_thy_problems.append((module_id, ref, sink))
        if info.name in self.theory_owner:
            prev_mod, _ = self.theory_owner[info.name]
            self.problems.error(
                f"theory '{info.name}' is multiply owned ({prev_mod} and {module_id})"
            )
            return
        self.theories[info.name] = info
        self.theory_owner[info.name] = (module_id, visibility)

    def _relevant_formal_modules(self) -> set[str] | None:
        """Return modules whose private Isabelle theories must be strictly valid for target_obligation, or None for all."""
        if self.target_obligation is None:
            return None
        target = self.obligations.get(self.target_obligation)
        if target is None:
            return None
        if target.tier != "formal-proof" or target.isabelle is None:
            return set()
        relevant: set[str] = set()
        stack = [target.module]
        while stack:
            cur = stack.pop()
            if cur in relevant or cur not in self.modules:
                continue
            relevant.add(cur)
            stack.extend(self.modules[cur].dependencies)
        target_sroot = target.isabelle.session_root
        for obl in self.obligations.values():
            if obl.isabelle is not None and obl.isabelle.session_root == target_sroot:
                relevant.add(obl.module)
        return relevant

    def _resolve_deferred_private_thy_problems(self) -> None:
        if not self._deferred_private_thy_problems:
            return
        relevant_mods = self._relevant_formal_modules()
        for mod_id, _ref, prob in self._deferred_private_thy_problems:
            for w in prob.warnings:
                self.problems.warning(w)
            if relevant_mods is None or mod_id in relevant_mods:
                for e in prob.errors:
                    self.problems.error(e)
            else:
                for e in prob.errors:
                    self.problems.warning(f"[deferred outside {self.target_obligation}] {e}")

    def _resolve_c_include_owner(self, inc_target: str) -> list[tuple[str, str, str]]:
        """Match a #include target against declared module C headers (.h)."""
        matches: list[tuple[str, str, str]] = []
        norm = inc_target.strip("/")
        for ref, (owner, vis) in self.c_file_owner.items():
            if not ref.endswith(".h"):
                continue
            rel = ref.split(":", 1)[1]
            if rel == norm or rel.endswith(f"/{norm}") or PurePosixPath(rel).name == norm:
                matches.append((ref, owner, vis))
        return matches

    def _check_c_includes_against_module(
        self, source_label: str, consumer_mod: str, consumer_vis: str, includes: list[str]
    ) -> None:
        if consumer_mod not in self.modules:
            return
        allowed_deps = set(self.modules[consumer_mod].dependencies)
        for inc in includes:
            for ref, provider_mod, provider_vis in self._resolve_c_include_owner(inc):
                if provider_mod == consumer_mod:
                    if consumer_vis == "contract" and provider_vis != "contract":
                        self.problems.error(
                            f"governed C contract '{source_label}' must not #include private header '{ref}' "
                            f"[fix: move shared types into '{consumer_mod}' contracts]"
                        )
                else:
                    if provider_mod not in allowed_deps:
                        self.problems.error(
                            f"C file '{source_label}' ({consumer_mod}) #includes '{ref}' ({provider_mod}) "
                            f"without a declared module dependency [fix: add '{provider_mod}' to '{consumer_mod}.dependencies' in modules.toml]"
                        )
                    if provider_vis != "contract":
                        self.problems.error(
                            f"C file '{source_label}' ({consumer_mod}) #includes private header '{ref}' "
                            f"of module '{provider_mod}' [fix: include only '{provider_mod}' public contract headers]"
                        )

    def _validate_module_graph_and_sealing(self) -> None:
        for ident, mod in self.modules.items():
            for dep in mod.dependencies:
                if dep not in self.modules:
                    self.problems.error(f"module '{ident}' depends on unknown module '{dep}'")
                elif dep == ident:
                    self.problems.error(f"module '{ident}' must not depend on itself")
            owned_contracts = {
                name
                for name, (owner, vis) in self.theory_owner.items()
                if owner == ident and vis == "contract"
            }
            for exp in mod.exports:
                if "." not in exp:
                    continue
                thy_name, fact_name = exp.split(".", 1)
                if thy_name not in owned_contracts:
                    self.problems.error(
                        f"module '{ident}' export '{exp}' is not from an owned contract theory"
                    )
                elif fact_name not in self.theories[thy_name].declarations:
                    self.problems.error(
                        f"module '{ident}' exported fact '{exp}' is not declared in {thy_name}"
                    )

        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(mid: str, trail: list[str]) -> None:
            if mid in visiting:
                self.problems.error("module dependency cycle: " + " -> ".join(trail + [mid]))
                return
            if mid in visited:
                return
            visiting.add(mid)
            for dep in self.modules[mid].dependencies:
                if dep in self.modules:
                    visit(dep, trail + [mid])
            visiting.remove(mid)
            visited.add(mid)

        for mid in self.modules:
            visit(mid, [])

        known_names = set(self.theories)
        trusted_ext = set(self.trusted_sessions)
        local_sessions_set = set(self.isabelle_session_layout()[0])
        for thy_name, info in self.theories.items():
            consumer_mod, consumer_vis = self.theory_owner[thy_name]
            allowed_deps = set(self.modules[consumer_mod].dependencies)

            for raw_imp in info.raw_imports:
                local_matches = resolve_local_import(raw_imp, known_names, local_sessions_set)
                if not local_matches:
                    if not is_base_isabelle_import(raw_imp, trusted_ext):
                        self.problems.error(
                            f"theory {thy_name} imports unpermitted external theory '{raw_imp}' "
                            f"(only HOL/HOL-*, declared trusted_sessions, or local theories are allowed)"
                        )
                    continue
                imp_name = local_matches[0]
                provider_mod, provider_vis = self.theory_owner[imp_name]
                if provider_mod == consumer_mod:
                    if consumer_vis == "contract" and provider_vis != "contract":
                        self.problems.error(
                            f"governed contract theory '{thy_name}' must not import private theory '{imp_name}'"
                        )
                else:
                    if provider_mod not in allowed_deps:
                        self.problems.error(
                            f"theory '{thy_name}' ({consumer_mod}) imports '{imp_name}' ({provider_mod}) "
                            f"without a declared module dependency"
                        )
                    if provider_vis != "contract":
                        self.problems.error(
                            f"theory '{thy_name}' ({consumer_mod}) imports private theory '{imp_name}' "
                            f"of module '{provider_mod}'"
                        )

            for provider_mod in allowed_deps:
                if provider_mod not in self.modules:
                    continue
                exported_set = set(self.modules[provider_mod].exports)
                for p_thy_name, (owner, vis) in self.theory_owner.items():
                    if owner == provider_mod and vis == "contract":
                        p_info = self.theories[p_thy_name]
                        unfolded = find_sealed_unfoldings(
                            info.command_stream,
                            p_thy_name,
                            p_info.definitional_names,
                            exported_set,
                        )
                        for bad_fact in unfolded:
                            self.problems.error(
                                f"contract sealing violation: theory '{thy_name}' ({consumer_mod}) "
                                f"unfolds sealed definition '{bad_fact}' from module '{provider_mod}' "
                                f"[fix: prove via '{provider_mod}' exported lemmas in modules.toml]"
                            )

        for cref, inc_list in self._c_contract_includes.items():
            c_mod, c_vis = self.c_file_owner[cref]
            self._check_c_includes_against_module(cref, c_mod, c_vis, list(inc_list))

    def _load_obligations(self) -> None:
        path = self._manifest_file(self._obligations_manifest, "project.obligations")
        doc = load_toml(path, self.problems, "obligations")
        unknown(doc, {"schema_version", "intents", "obligations"}, "obligations", self.problems)
        check_schema(doc, "obligations", self.problems)

        intent_entries = array(doc, "intents", "obligations", self.problems)
        if not intent_entries:
            self.problems.error("obligations.intents must not be empty")
        for idx, item in enumerate(intent_entries, 1):
            label = f"intents[{idx}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(item, {"id", "source", "boundary", "repositories"}, label, self.problems)
            ident = text(item, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems)
            source = text(item, "source", label, self.problems)
            boundary = optional_text(item, "boundary", label, self.problems)
            repos = string_list(item, "repositories", label, self.problems, optional=True)
            if source:
                self.resolve_ref(source, f"{label}.source")
            if boundary:
                self.resolve_ref(boundary, f"{label}.boundary")
            for repo in repos:
                if repo not in self.repositories:
                    self.problems.error(f"{label} references unknown repository '{repo}'")
                elif self.repositories[repo].role != "implementation":
                    self.problems.error(f"{label} repository '{repo}' is not an implementation repository")
            if ident in self.intents:
                self.problems.error(f"duplicate intent id: {ident}")
                continue
            if ident:
                self.intents[ident] = IntentSpec(
                    id=ident,
                    source=source,
                    boundary=boundary,
                    repositories=tuple(repos),
                )

        obl_entries = array(doc, "obligations", "obligations", self.problems)
        if not obl_entries:
            self.problems.error("obligations.obligations must not be empty")
        for idx, item in enumerate(obl_entries, 1):
            label = f"obligations[{idx}]"
            if not isinstance(item, dict):
                self.problems.error(f"{label} must be a table")
                continue
            unknown(
                item,
                {
                    "id",
                    "intents",
                    "module",
                    "tier",
                    "status",
                    "summary",
                    "adapter",
                    "blocker",
                    "reason",
                    "cbmc",
                    "isabelle",
                },
                label,
                self.problems,
            )
            ident = text(item, "id", label, self.problems)
            check_id(ident, f"{label}.id", self.problems)
            intents = string_list(item, "intents", label, self.problems, non_empty=True)
            for intent_id in intents:
                if intent_id not in self.intents:
                    self.problems.error(f"{label} references unknown intent '{intent_id}'")
            module_id = text(item, "module", label, self.problems)
            if module_id and module_id not in self.modules:
                self.problems.error(f"{label} references unknown module '{module_id}'")
            tier = text(item, "tier", label, self.problems)
            if tier not in TIERS:
                self.problems.error(f"{label}.tier must be one of {sorted(TIERS)}")
            status = text(item, "status", label, self.problems)
            if status not in STATUSES:
                self.problems.error(f"{label}.status must be one of {sorted(STATUSES)}")
            summary = text(item, "summary", label, self.problems)
            adapter = optional_text(item, "adapter", label, self.problems)
            blocker = optional_text(item, "blocker", label, self.problems)
            reason = optional_text(item, "reason", label, self.problems)

            cbmc_table = optional_table(item, "cbmc", label, self.problems)
            isa_table = optional_table(item, "isabelle", label, self.problems)

            cbmc_spec: CbmcSpec | None = None
            isa_spec: IsabelleSpec | None = None

            if status == "open":
                if not blocker or blocker not in BLOCKERS:
                    self.problems.error(f"{label} with status='open' requires blocker in {sorted(BLOCKERS)}")
                if not reason:
                    self.problems.error(f"{label} with status='open' requires non-empty reason")
            elif status == "refuted":
                if blocker is not None:
                    self.problems.error(f"{label} with status='refuted' must not set blocker")
                if not reason:
                    self.problems.error(f"{label} with status='refuted' requires non-empty reason")
            elif status == "verified":
                if blocker is not None or reason is not None:
                    self.problems.error(f"{label} with status='verified' must not set blocker or reason")

            if status in {"verified", "refuted"} or adapter is not None:
                if adapter not in ADAPTERS:
                    self.problems.error(f"{label}.adapter must be one of {sorted(ADAPTERS)}")
                if tier == "bounded-c" and adapter != "cbmc.v1":
                    self.problems.error(f"{label} with tier='bounded-c' requires adapter='cbmc.v1'")
                if tier == "formal-proof" and adapter != "isabelle.v1":
                    self.problems.error(f"{label} with tier='formal-proof' requires adapter='isabelle.v1'")

            is_target = self.target_obligation is None or ident == self.target_obligation

            if cbmc_table is not None:
                if tier != "bounded-c":
                    self.problems.error(f"{label}.cbmc is only valid for tier='bounded-c'")
                else:
                    cbmc_spec = self._parse_cbmc_spec(
                        cbmc_table, f"{label}.cbmc", intents, module_id, is_target=is_target
                    )
            elif status in {"verified", "refuted"} and tier == "bounded-c":
                self.problems.error(f"{label} requires [obligations.cbmc] configuration")

            if isa_table is not None:
                if tier != "formal-proof":
                    self.problems.error(f"{label}.isabelle is only valid for tier='formal-proof'")
                else:
                    isa_spec = self._parse_isabelle_spec(
                        isa_table, f"{label}.isabelle", module_id, is_target=is_target
                    )
            elif status in {"verified", "refuted"} and tier == "formal-proof":
                self.problems.error(f"{label} requires [obligations.isabelle] configuration")

            if ident in self.obligations:
                self.problems.error(f"duplicate obligation id: {ident}")
                continue
            if ident:
                self.obligations[ident] = ObligationSpec(
                    id=ident,
                    intents=tuple(intents),
                    module=module_id,
                    tier=tier,
                    status=status,
                    summary=summary,
                    adapter=adapter,
                    blocker=blocker,
                    reason=reason,
                    cbmc=cbmc_spec,
                    isabelle=isa_spec,
                )

        # Cross-validate Isabelle ROOT session DAG, grounding links, and C <-> HOL bridge_note symmetry
        local_sessions_list, _ = self.isabelle_session_layout()
        local_sessions_set = set(local_sessions_list)
        checked_roots: set[tuple[str, str]] = set()
        session_parents: dict[str, str] = {}
        for obl in self.obligations.values():
            if obl.isabelle is None or not obl.isabelle.session_root or not obl.isabelle.session:
                continue
            key = (obl.isabelle.session_root, obl.isabelle.session)
            if key in checked_roots:
                continue
            checked_roots.add(key)
            root_ref = f"{obl.isabelle.session_root}/ROOT"
            root_file = self.resolve_ref(
                root_ref, f"obligation '{obl.id}' session_root/ROOT", must_exist=False, track=False
            )
            if root_file is not None and root_file.is_file():
                parent_sess = validate_isabelle_root(
                    root_file,
                    obl.isabelle.session,
                    root_ref,
                    self.problems,
                    trusted_sessions=set(self.trusted_sessions),
                    local_sessions=local_sessions_set,
                )
                if parent_sess and parent_sess in local_sessions_set:
                    session_parents[obl.isabelle.session] = parent_sess

        sess_visiting: set[str] = set()
        sess_visited: set[str] = set()

        def visit_sess(sname: str, trail: list[str]) -> None:
            if sname in sess_visiting:
                self.problems.error("Isabelle session inheritance cycle: " + " -> ".join(trail + [sname]))
                return
            if sname in sess_visited:
                return
            sess_visiting.add(sname)
            ps = session_parents.get(sname)
            if ps:
                visit_sess(ps, trail + [sname])
            sess_visiting.remove(sname)
            sess_visited.add(sname)

        for sname in sorted(session_parents):
            visit_sess(sname, [])

        for oid, obl in self.obligations.items():
            if obl.isabelle is not None:
                grounded_modules: list[str] = []
                for gid in obl.isabelle.grounding:
                    target = self.obligations.get(gid)
                    if target is None:
                        self.problems.error(
                            f"obligation '{oid}' grounding references unknown obligation '{gid}'"
                        )
                    elif target.tier != "bounded-c":
                        self.problems.error(
                            f"obligation '{oid}' grounding '{gid}' must be a 'bounded-c' obligation"
                        )
                    else:
                        grounded_modules.append(target.module)
                if obl.isabelle.grounding:
                    own_mod = self.modules.get(obl.module)
                    has_bridge = bool(own_mod and own_mod.bridge_note) or any(
                        bool(self.modules.get(gm) and self.modules[gm].bridge_note)
                        for gm in grounded_modules
                    )
                    if not has_bridge:
                        self.problems.error(
                            f"obligation '{oid}' grounds Isabelle proof on bounded-c obligation(s) "
                            f"{list(obl.isabelle.grounding)} without a 'bridge_note' on module '{obl.module}' "
                            f"or any grounded C module [fix: add bridge_note = \"...\" to module '{obl.module}' "
                            f"in modules.toml documenting C <-> HOL bit-width, overflow, and concurrency assumptions]"
                        )

    def _parse_cbmc_spec(
        self,
        doc: dict[str, Any],
        label: str,
        intent_ids: list[str],
        module_id: str,
        *,
        is_target: bool = True,
    ) -> CbmcSpec:
        unknown(
            doc,
            {
                "harness",
                "entry",
                "entries",
                "sources",
                "includes",
                "defines",
                "unwind",
                "unwindset",
                "stubs",
                "disable_checks",
                "contract_header",
                "witnesses",
            },
            label,
            self.problems,
        )
        harness = text(doc, "harness", label, self.problems)
        harness_path: Path | None = None
        if harness:
            if not harness.endswith(".c"):
                self.problems.error(f"{label}.harness must be a .c file: {harness}")
            harness_path = self.resolve_ref(
                harness, f"{label}.harness", must_exist=is_target
            )
            if not is_target and harness_path is not None and not harness_path.is_file():
                self.problems.warning(
                    f"[deferred outside {self.target_obligation}] {label}.harness file does not exist: {harness}"
                )
        has_entry = "entry" in doc
        has_entries = "entries" in doc
        entries_list: list[str] = []
        entry = ""
        if has_entry and has_entries:
            self.problems.error(f"{label} must specify either 'entry' or 'entries', not both")
        elif has_entries:
            entries_list = string_list(doc, "entries", label, self.problems, optional=False)
            seen_ep: set[str] = set()
            for ep in entries_list:
                if not C_IDENTIFIER.fullmatch(ep):
                    self.problems.error(f"{label}.entries contains invalid C identifier: {ep}")
                if ep in seen_ep:
                    self.problems.error(f"duplicate entry function in {label}.entries: {ep}")
                seen_ep.add(ep)
            entry = entries_list[0] if entries_list else ""
        else:
            entry = text(doc, "entry", label, self.problems)
            if entry and not C_IDENTIFIER.fullmatch(entry):
                self.problems.error(f"{label}.entry is not a valid C identifier: {entry}")
            entries_list = [entry] if entry else []

        contract_hdr = optional_text(doc, "contract_header", label, self.problems)
        if contract_hdr is not None:
            if not contract_hdr.endswith(".h"):
                self.problems.error(f"{label}.contract_header must be a .h file: {contract_hdr}")
            elif self.c_file_owner.get(contract_hdr) != (module_id, "contract"):
                self.problems.error(
                    f"{label}.contract_header '{contract_hdr}' must belong to module '{module_id}' contracts in modules.toml"
                )

        witnesses = string_list(doc, "witnesses", label, self.problems, optional=True)
        seen_w: set[str] = set()
        for w in witnesses:
            check_id(w, f"{label}.witnesses", self.problems, lower=True)
            if w in seen_w:
                self.problems.error(f"duplicate witness id in {label}: {w}")
            seen_w.add(w)

        stubs = string_list(doc, "stubs", label, self.problems, optional=True)
        for stub in stubs:
            if not C_IDENTIFIER.fullmatch(stub):
                self.problems.error(f"{label}.stubs contains invalid C identifier: {stub}")

        if harness_path is not None and harness_path.is_file():
            try:
                self._check_c_includes_against_module(
                    harness,
                    module_id,
                    "private",
                    parse_c_includes(harness_path.read_text(encoding="utf-8")),
                )
            except OSError:
                pass
            for lineno, fn_name, callee, raw_cond in find_calls_in_harness_assertions(
                harness_path,
                set(stubs),
                allowed_pure_callees=self._pure_contract_inlines,
            ):
                msg = (
                    f"{harness}:{lineno}: function '{fn_name}' calls function '{callee}(...)' directly inside "
                    f"assert({raw_cond}) [fix: assign the return value of '{callee}(...)' to a local variable "
                    f"before assert(...) so CBMC --cover assertion can verify reachability]"
                )
                if is_target:
                    self.problems.error(msg)
                else:
                    self.problems.warning(f"[deferred outside {self.target_obligation}] {msg}")

        sources = string_list(doc, "sources", label, self.problems, optional=True)
        intent_repos = {
            repo
            for iid in intent_ids
            if iid in self.intents
            for repo in self.intents[iid].repositories
        }
        for src in sources:
            if not src.endswith(".c"):
                self.problems.error(f"{label}.sources must reference .c files: {src}")
            self.resolve_ref(src, f"{label}.sources")
            src_repo = src.split(":", 1)[0] if ":" in src else ""
            if src_repo != "proof" and intent_repos and src_repo not in intent_repos:
                self.problems.error(
                    f"{label}.sources '{src}' must belong to an implementation repository declared by its intents {sorted(intent_repos)}"
                )
        includes = string_list(doc, "includes", label, self.problems, optional=True)
        for inc in includes:
            inc_path = self.resolve_ref(inc, f"{label}.includes", expect_dir=True, track=False)
            if inc_path is not None and inc.startswith("proof:"):
                for hdr in sorted(inc_path.rglob("*.h")):
                    if hdr.is_file() and not hdr.is_symlink():
                        hdr_ref = self.ref_for_path(hdr)
                        if hdr_ref:
                            self.tracked_files.add(hdr_ref)
        defines = string_list(doc, "defines", label, self.problems, optional=True)
        for define in defines:
            if not DEFINE_TOKEN.fullmatch(define):
                self.problems.error(f"{label}.defines has invalid macro token: {define}")
        unwind = integer(doc, "unwind", label, self.problems)
        if not 1 <= unwind <= 4096:
            self.problems.error(f"{label}.unwind must be in 1..4096")

        unwindset = string_list(doc, "unwindset", label, self.problems, optional=True)
        for us in unwindset:
            if not UNWINDSET_TOKEN.fullmatch(us):
                self.problems.error(
                    f"{label}.unwindset entry must be '<loop_id>:<bound>': {us}"
                )
            else:
                bval = int(us.rsplit(":", 1)[1])
                if not 1 <= bval <= 4096:
                    self.problems.error(f"{label}.unwindset bound must be in 1..4096: {us}")

        disable_checks = string_list(doc, "disable_checks", label, self.problems, optional=True)
        for chk in disable_checks:
            if chk not in CBMC_CHECKS:
                self.problems.error(
                    f"{label}.disable_checks unknown check '{chk}'; allowed: {list(CBMC_CHECKS)}"
                )

        return CbmcSpec(
            harness=harness,
            entry=entry,
            sources=tuple(sources),
            includes=tuple(includes),
            defines=tuple(defines),
            unwind=unwind,
            stubs=tuple(sorted(stubs)),
            disable_checks=tuple(sorted(disable_checks)),
            contract_header=contract_hdr,
            witnesses=tuple(witnesses),
            unwindset=tuple(unwindset),
            entries=tuple(entries_list),
        )

    def _parse_isabelle_spec(
        self,
        doc: dict[str, Any],
        label: str,
        module_id: str,
        *,
        is_target: bool = True,
    ) -> IsabelleSpec:
        unknown(
            doc,
            {"session_root", "session", "theory", "theorem", "contract_predicate", "grounding"},
            label,
            self.problems,
        )
        session_root = text(doc, "session_root", label, self.problems)
        session = text(doc, "session", label, self.problems)
        theory = text(doc, "theory", label, self.problems)
        theorem = text(doc, "theorem", label, self.problems)
        contract_pred = optional_text(doc, "contract_predicate", label, self.problems)
        grounding = string_list(doc, "grounding", label, self.problems, optional=True)
        for gid in grounding:
            check_id(gid, f"{label}.grounding", self.problems)

        if session and not ISABELLE_NAME.fullmatch(session):
            self.problems.error(f"{label}.session is not a valid Isabelle name: {session}")
        if session_root:
            root_dir = self.resolve_ref(
                session_root, f"{label}.session_root", expect_dir=True, track=False
            )
            if root_dir is not None:
                root_ref = f"{session_root}/ROOT"
                self.resolve_ref(
                    root_ref, f"{label}.session_root/ROOT", must_exist=True, track=True
                )

        if theory not in self.theories:
            deferred_broken = any(
                r.endswith((f"/{theory}.thy", f":{theory}.thy"))
                for _, r, _ in self._deferred_private_thy_problems
            )
            msg = f"{label}.theory '{theory}' is not declared in modules.toml"
            if not is_target and deferred_broken:
                self.problems.warning(f"[deferred outside {self.target_obligation}] {msg}")
            else:
                self.problems.error(msg)
        else:
            owner_mod, _ = self.theory_owner[theory]
            if owner_mod != module_id:
                self.problems.error(
                    f"{label}.theory '{theory}' belongs to module '{owner_mod}', expected '{module_id}'"
                )
            if theorem and theorem not in self.theories[theory].declarations:
                msg = f"{label}.theorem '{theorem}' is not declared in theory '{theory}'"
                if is_target:
                    self.problems.error(msg)
                else:
                    self.problems.warning(f"[deferred outside {self.target_obligation}] {msg}")

        if contract_pred is not None:
            if not QUALIFIED_FACT.fullmatch(contract_pred):
                self.problems.error(
                    f"{label}.contract_predicate must be '<ContractTheory>.<pred>': {contract_pred}"
                )
            else:
                pred_thy, pred_name = contract_pred.split(".", 1)
                if pred_thy not in self.theories or self.theory_owner.get(pred_thy) != (
                    module_id,
                    "contract",
                ):
                    self.problems.error(
                        f"{label}.contract_predicate '{contract_pred}' must reside in a governed contract theory of module '{module_id}'"
                    )
                elif pred_name not in self.theories[pred_thy].definitional_names:
                    self.problems.error(
                        f"{label}.contract_predicate '{pred_name}' is not a definition in '{pred_thy}'"
                    )

        return IsabelleSpec(
            session_root=session_root,
            session=session,
            theory=theory,
            theorem=theorem,
            contract_predicate=contract_pred,
            grounding=tuple(sorted(set(grounding))),
        )

    def _check_local_theory_closure(self) -> None:
        discovered: dict[str, Path] = {}
        proof_root = self.repo_roots.get("proof")
        if proof_root and proof_root.is_dir():
            for path in sorted(proof_root.rglob("*.thy")):
                if not path.is_file() or path.is_symlink():
                    continue
                scratch = Problems()
                info = parse_theory_file(path, str(path), scratch)
                if info is None:
                    continue
                if info.name in discovered and discovered[info.name] != path:
                    self.problems.error(
                        f"ambiguous local theory name '{info.name}': {discovered[info.name]} vs {path}"
                    )
                else:
                    discovered[info.name] = path
        declared = set(self.theories)
        local_sessions_set = set(self.isabelle_session_layout()[0])
        for name, info in self.theories.items():
            for raw_imp in info.raw_imports:
                matches = resolve_local_import(raw_imp, set(discovered), local_sessions_set)
                if matches and matches[0] not in declared:
                    self.problems.error(
                        f"theory '{name}' imports undeclared local theory '{matches[0]}' ({discovered[matches[0]]})"
                    )

    def isabelle_session_layout(self) -> tuple[list[str], list[str]]:
        sessions: set[str] = set()
        roots: set[str] = set()
        for obl in self.obligations.values():
            if obl.isabelle is not None:
                if obl.isabelle.session and ISABELLE_NAME.fullmatch(obl.isabelle.session):
                    sessions.add(obl.isabelle.session)
                if obl.isabelle.session_root and ":" in obl.isabelle.session_root:
                    roots.add(obl.isabelle.session_root)
        return sorted(sessions), sorted(roots)

    def _check_local_c_header_closure(self) -> None:
        proof_root = self.repo_roots.get("proof")
        if not proof_root or not proof_root.is_dir():
            return
        for path in sorted(proof_root.rglob("*.h")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.resolve().relative_to(proof_root).as_posix()
            ref = f"proof:{rel}"
            if rel.startswith("c_shims/"):
                try:
                    incs = parse_c_includes(path.read_text(encoding="utf-8"))
                except OSError:
                    continue
                for inc in incs:
                    for matched_ref, _, vis in self._resolve_c_include_owner(inc):
                        if vis != "contract":
                            self.problems.error(
                                f"hardware shim '{ref}' must not #include private module header '{matched_ref}'"
                            )
                continue
            if ref not in self.c_file_owner:
                self.problems.error(
                    f"unowned local C header '{ref}' is not declared in modules.toml "
                    f"[fix: declare '{ref}' under a module's 'contracts' or 'private' in modules.toml, "
                    "or place hardware assembly overrides under 'proof:c_shims/']"
                )

    def active_obligations(self, selected_id: str | None = None) -> list[ObligationSpec]:
        items = [
            obl
            for obl in self.obligations.values()
            if obl.status in {"verified", "refuted"}
            and (selected_id is None or obl.id == selected_id)
        ]
        return sorted(items, key=lambda o: o.id)

    def needed_repository_ids(self) -> set[str]:
        needed = {"proof"}
        for ref in self.tracked_files:
            needed.add(ref.split(":", 1)[0])
        for obl in self.obligations.values():
            if obl.cbmc is not None:
                for ref in (*obl.cbmc.sources, *obl.cbmc.includes, obl.cbmc.harness):
                    if ":" in ref:
                        needed.add(ref.split(":", 1)[0])
            if obl.isabelle is not None and ":" in obl.isabelle.session_root:
                needed.add(obl.isabelle.session_root.split(":", 1)[0])
        return needed & set(self.repositories)

    def all_contract_c_headers(self) -> set[str]:
        return {
            ref
            for ref, (_, vis) in self.c_file_owner.items()
            if vis == "contract" and ref.endswith(".h")
        }

    def modules_runtime_model(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for mid in sorted(self.modules):
            mod = self.modules[mid]
            out.append(
                {
                    "id": mod.id,
                    "contracts": list(mod.contracts),
                    "exports": list(mod.exports),
                    "dependencies": list(mod.dependencies),
                    "bridge_note": mod.bridge_note,
                    "c_files": [
                        {"ref": ref, "visibility": vis}
                        for ref, (owner, vis) in sorted(self.c_file_owner.items())
                        if owner == mid
                    ],
                    "theories": [
                        {
                            "name": t,
                            "ref": self.theories[t].ref,
                            "visibility": self.theory_owner[t][1],
                            "definitions": sorted(self.theories[t].definitional_names),
                        }
                        for t in sorted(self.theories)
                        if self.theory_owner[t][0] == mid
                    ],
                }
            )
        return out

    def collect_cbmc_static_footprint(self, obl: ObligationSpec) -> dict[str, Any]:
        """Collect reachable contract headers, shim headers, and active assumptions for a CBMC obligation."""
        assert obl.cbmc is not None
        contract_c_set = self.all_contract_c_headers()
        active_guards = active_stub_guards(obl.cbmc.defines)

        hpath = self.resolve_ref(obl.cbmc.harness, "harness", must_exist=False, track=False)
        assumptions: list[dict[str, Any]] = []
        visited_contracts: set[str] = set()
        queue: list[Path] = []
        if hpath is not None and hpath.is_file():
            assumptions.extend(extract_c_assumptions(hpath, obl.cbmc.harness))
            queue.append(hpath)
        if obl.cbmc.contract_header:
            visited_contracts.add(obl.cbmc.contract_header)
            cp = self.resolve_ref(
                obl.cbmc.contract_header, "contract_header", must_exist=False, track=False
            )
            if cp is not None and cp.is_file():
                queue.append(cp)

        while queue:
            cur = queue.pop()
            try:
                incs = parse_c_includes(cur.read_text(encoding="utf-8"))
            except OSError:
                continue
            for inc in incs:
                for ref, _, vis in self._resolve_c_include_owner(inc):
                    if vis == "contract" and ref not in visited_contracts:
                        visited_contracts.add(ref)
                        p = self.resolve_ref(ref, "contract header", must_exist=False, track=False)
                        if p is not None and p.is_file():
                            queue.append(p)

        contract_headers = sorted(visited_contracts)
        if active_guards:
            for cref in contract_headers:
                cp = self.resolve_ref(cref, "contract header", must_exist=False, track=False)
                if cp is not None and cp.is_file():
                    assumptions.extend(
                        extract_c_assumptions(cp, cref, only_stub_guards=active_guards)
                    )

        shim_headers: list[str] = []
        for inc in obl.cbmc.includes:
            if inc.startswith("proof:"):
                inc_dir = self.resolve_ref(inc, "shim dir", expect_dir=True, track=False)
                if inc_dir is not None:
                    for hdr in sorted(inc_dir.rglob("*.h")):
                        if hdr.is_file() and not hdr.is_symlink():
                            href = self.ref_for_path(hdr)
                            if href and href not in contract_c_set and href not in self.c_file_owner:
                                shim_headers.append(href)
                                assumptions.extend(extract_c_assumptions(hdr, href))

        return {
            "contract_headers": contract_headers,
            "shim_headers": sorted(set(shim_headers)),
            "assumptions": assumptions,
        }

    def governed_projection(self) -> dict[str, Any]:
        """Construct the minimal governed boundary (intents + contracts + bridges + explicit compromises).

        Excludes mechanical derived details:
        - Private Isabelle theories (when anchored to contract_predicate)
        - CBMC harness implementation & loop unwind bounds (when anchored to contract_header;
          assumptions, stubs, defines, disable_checks, witnesses, and shims remain governed).
        """
        governed_files: dict[str, str] = {}

        def record_file(ref: str | None) -> str | None:
            if not ref:
                return None
            p = self.resolve_ref(ref, "governed file", must_exist=True, track=False)
            if p is None or not p.is_file():
                return None
            digest = file_sha256(p)
            governed_files[ref] = digest
            return digest

        assert self.profile is not None
        record_file(self.profile.source)

        intents_out = []
        for iid in sorted(self.intents):
            intent = self.intents[iid]
            record_file(intent.source)
            record_file(intent.boundary)
            intents_out.append(
                {
                    "id": intent.id,
                    "repositories": list(intent.repositories),
                    "source": intent.source,
                    "boundary": intent.boundary,
                }
            )

        contracts_out = []
        for mid in sorted(self.modules):
            mod = self.modules[mid]
            for cref in mod.contracts:
                record_file(cref)
            mod_item: dict[str, Any] = {
                "module": mod.id,
                "contracts": list(mod.contracts),
                "exports": list(mod.exports),
                "dependencies": list(mod.dependencies),
            }
            if mod.bridge_note is not None:
                mod_item["bridge_note"] = mod.bridge_note
            contracts_out.append(mod_item)

        obligations_out = []
        for oid in sorted(self.obligations):
            obl = self.obligations[oid]
            entry: dict[str, Any] = {
                "id": obl.id,
                "intents": list(obl.intents),
                "module": obl.module,
                "tier": obl.tier,
                "status": obl.status,
                "adapter": obl.adapter,
            }
            if obl.cbmc is not None:
                fp = self.collect_cbmc_static_footprint(obl)
                for sh in fp["shim_headers"]:
                    record_file(sh)
                if obl.cbmc.contract_header is None:
                    record_file(obl.cbmc.harness)
                cbmc_gov: dict[str, Any] = {
                    "sources": list(obl.cbmc.sources),
                    "defines": list(obl.cbmc.defines),
                    "stubs": list(obl.cbmc.stubs),
                    "witnesses": list(obl.cbmc.witnesses),
                    "shim_headers": fp["shim_headers"],
                    "assumptions": [
                        {"file": a["file"], "expression": a["expression"]}
                        for a in fp["assumptions"]
                    ],
                }
                if obl.cbmc.contract_header is not None:
                    cbmc_gov["contract_header"] = obl.cbmc.contract_header
                else:
                    cbmc_gov["harness"] = obl.cbmc.harness
                    cbmc_gov["entry"] = obl.cbmc.entry
                    if len(obl.cbmc.entries) > 1:
                        cbmc_gov["entries"] = list(obl.cbmc.entries)
                if obl.cbmc.disable_checks:
                    cbmc_gov["disable_checks"] = list(obl.cbmc.disable_checks)
                entry["cbmc"] = cbmc_gov
            if obl.isabelle is not None:
                if (
                    obl.isabelle.contract_predicate is None
                    and obl.isabelle.theory in self.theories
                ):
                    record_file(self.theories[obl.isabelle.theory].ref)
                entry["isabelle"] = obl.isabelle.as_dict()
            if obl.status == "open":
                entry["blocker"] = obl.blocker
                entry["reason"] = obl.reason
            obligations_out.append(entry)

        gov: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "project_id": self.project_id,
            "profile": {
                "id": self.profile.id,
                "arch": self.profile.arch,
                "source": self.profile.source,
            },
            "intents": intents_out,
            "contracts": contracts_out,
            "obligations": obligations_out,
            "files": {k: governed_files[k] for k in sorted(governed_files)},
        }
        if self.trusted_sessions:
            gov["trusted_sessions"] = list(self.trusted_sessions)
        return gov

    def build_contract_payload(
        self,
        repo_states: dict[str, Any],
        trust_policies: dict[str, dict[str, Any]],
    ) -> tuple[dict[str, Any], Problems]:
        problems = Problems()
        problems.extend(self.problems)
        for obl in self.active_obligations():
            if obl.adapter not in trust_policies:
                problems.error(
                    f"active obligation '{obl.id}' requires an external trust policy for '{obl.adapter}'"
                )

        inputs: dict[str, str] = {}
        for ref in sorted(self.tracked_files):
            p = self.resolve_ref(ref, "tracked input", must_exist=True, track=False)
            if p is not None and p.is_file():
                inputs[ref] = file_sha256(p)

        governed = self.governed_projection()
        governed_sha256 = canonical_sha256(governed)
        assert self.profile is not None

        modules_out = []
        for mid in sorted(self.modules):
            mod = self.modules[mid]
            theories_out = []
            for tname in sorted(self.theories):
                owner, vis = self.theory_owner[tname]
                if owner != mid:
                    continue
                tinfo = self.theories[tname]
                theories_out.append(
                    {
                        "name": tinfo.name,
                        "ref": tinfo.ref,
                        "visibility": vis,
                        "sha256": file_sha256(tinfo.path),
                        "imports": list(tinfo.raw_imports),
                        "definitions": sorted(tinfo.definitional_names),
                    }
                )
            c_files_out = []
            for cref, (owner, vis) in sorted(self.c_file_owner.items()):
                if owner != mid:
                    continue
                cpath = self.resolve_ref(cref, "module C file", must_exist=True, track=False)
                if cpath is not None and cpath.is_file():
                    c_files_out.append(
                        {
                            "ref": cref,
                            "visibility": vis,
                            "sha256": file_sha256(cpath),
                        }
                    )
            mod_entry: dict[str, Any] = {
                "id": mod.id,
                "contracts": list(mod.contracts),
                "exports": list(mod.exports),
                "dependencies": list(mod.dependencies),
                "theories": theories_out,
            }
            if mod.bridge_note is not None:
                mod_entry["bridge_note"] = mod.bridge_note
            if c_files_out:
                mod_entry["c_files"] = c_files_out
            modules_out.append(mod_entry)

        trust_out = {}
        for adapter_name in sorted(trust_policies):
            policy = trust_policies[adapter_name]
            trust_out[adapter_name] = {
                k: v for k, v in policy.items() if not k.endswith("_path") and k != "toolchain_root"
            }

        payload = {
            "schema_version": SCHEMA_VERSION,
            "framework_version": VERSION,
            "project_id": self.project_id,
            "profile": {
                "id": self.profile.id,
                "arch": self.profile.arch,
                "source": self.profile.source,
            },
            "repositories": [repo_states[rid].as_dict() for rid in sorted(repo_states)],
            "inputs": inputs,
            "governed_sha256": governed_sha256,
            "governed_boundary": governed,
            "modules": modules_out,
            "obligations": [self.obligations[oid].as_dict() for oid in sorted(self.obligations)],
            "trust_policies": trust_out,
        }
        return payload, problems
