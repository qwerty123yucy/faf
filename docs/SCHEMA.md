# Source schema

All TOML sources use `schema_version = 1`; unknown fields are errors. This schema is only FAF 7.1 and
has no compatibility or migration path. FAF 7.1 removes the FAF 7.0 Bubblewrap policy and receipt
fields, so a project moving from 7.0 starts a new initial frontier.

## `baseline.toml`

The baseline declares framework version, baseline and active-profile IDs, manifest paths, explicit job
references, repositories, and the current transition. Exactly one proof repository uses `clean-head`.
Implementation and support repositories use full Git commit IDs. Every repository must be clean.

`change.parent` is `initial` or the previous accepted bundle SHA-256. Requirement transition records
contain `id`, a repository-qualified external decision artifact, and `reason`. Implementation transition
records contain `repository`, `reason`, and optional diagnostic bundle SHA-256. Old and new commits are
derived from parent and current contracts. Decision artifacts are inputs to that transition but are not
part of the persistent governed projection.

## `requirements.toml`

A profile has `id` and protected `source`. A subject has `id`, protected `source`, and implementation
`repositories`. Original requirements have only `id`, `level`, and protected `source`. Project
requirements declare a non-empty `parents` array of original requirements and bind profile and subject.
Formal requirements declare a non-empty `parents` array of project requirements with the same profile
and subject, and add target `formal` or `c`. These arrays are the complete cross-level correspondence;
there is no separate relationship object or relation type.

Only the active profile's exact formal/project/original lineage and subjects enter the contract. Derived
project/formal sources remain proof inputs, but their identities and wording are not governed authority.

## `modules.toml`

Each module has `id`, non-empty repository-qualified `theories`, theory-name `public`, and module
`dependencies`. Theory ownership is unique, dependencies are acyclic, and a direct cross-module import
must name a public theory of a declared dependency.

Theory files may not use proof escapes, embedded Isabelle/ML or setup commands, syntax-translation code,
custom method/simproc setup, or oracle declarations.

## `claims.toml`

Every active formal requirement has exactly one claim. Source claims declare `id`, `module`,
`requirement`, `outcome`, and `summary`; profile, subject, and target are derived from the requirement.

- `proved`: `evidence` job and `proof = { theory, theorem }`;
- `refuted`: `evidence`, `reason`, and `refutation = { theory, theorem }`;
- `blocked`: `reason`, typed `blocker`, and optional same-module `established` anchors with one
  `supporting_evidence` job.

Only `isabelle.v1` produces evidence in 7.1. Therefore a C requirement can only be `blocked`; its
supporting Isabelle theorems remain formal facts, not C evidence.

## Jobs and trust policy

An Isabelle job declares only `id`, `adapter = "isabelle.v1"`, repository-qualified `session_root`,
`session`, `timeout_seconds`, and `memory_mb`. It cannot declare argv, environment, capability, expected
exit code, or arbitrary commands.

An external trust policy binds ID, adapter, toolchain path/version/tree SHA-256, and runtime ID. The
path is used locally but omitted from the contract; the remaining fields and policy digest are frozen
into each active job. The runtime ID covers externally reviewed filesystem, network, and hard resource
isolation where those properties are required.

## Generated objects

Contracts, receipts, and bundles are strict canonical JSON with internal SHA-256. A contract contains
the active semantic closure, exact repository commits/trees and input hashes, derived governed
projection, jobs, trust policies, isolation policy, and transition. Receipts contain structured adapter
evidence and artifact hashes. A release bundle embeds the contract, receipts, claims, transition,
immediate parent, timestamp, and verification status.
