# Pluggable repository bindings and proof-source reuse

## Status

This is a deferred design proposal. FAF 7.0.3 does not implement it, and this document changes no
source schema, command, adapter, contract, receipt, or release behavior. Implementation should wait
for a concrete second assurance project that needs to reuse an existing proof repository.

## Problem

The current baseline combines three different concerns in each repository declaration:

- the logical repository identity used by requirements and evidence;
- the local filesystem path used by one workspace; and
- the exact revision selected for one release.

FAF can bind several implementation and support repositories, but exactly one proof repository owns
the project and an Isabelle job has one session root. A later project such as
`xvisor-acrndm-faf` can bind both implementation repositories, but it cannot naturally rebuild and
extend an existing `xvisor-faf` Isabelle session. The practical fallback is to copy or migrate theory
sources, which loses repository-level proof reuse and creates avoidable divergence.

## Desired model

An assurance project should declare logical repository slots. An execution-time binding should map
each slot to one local Git repository. Official validation should capture the clean repository's exact
commit and tree and omit the local path from evidence semantics.

For example, a project may declare:

```toml
[[repositories]]
id = "xvisor"
role = "implementation"

[[repositories]]
id = "acrndm"
role = "implementation"

[[repositories]]
id = "xvisor-proof"
role = "support"
```

A local binding supplied outside the proof source repository may select:

```toml
[[bindings]]
id = "xvisor"
path = "../xvisor"

[[bindings]]
id = "acrndm"
path = "../acrn-dm"

[[bindings]]
id = "xvisor-proof"
path = "../xvisor-faf"
```

The binding syntax and transport are intentionally unsettled. A typed external file and repeatable
CLI option are both plausible; neither should be added until the complete boundary is reviewed.

## Proof reuse

Proof reuse should be source- and session-based. A composite project should be able to register an
exact `xvisor-faf` support commit, rebuild its exported Isabelle session inside the same qualified
adapter execution, and extend that session with its own theories:

```text
xvisor-faf@XP
  exports XVisor_Guest_Recovery

xvisor-acrndm-faf@P
  builds XVisor_ACRNDM = XVisor_Guest_Recovery +
```

The adapter must discover only explicitly bound, repository-qualified session roots. It must rebuild
the dependency under the accepted toolchain and audit the final theorem's kernel dependencies. It
must not load an ambient heap or turn a prior JSON receipt into an Isabelle assumption.

Reusable proof modules should expose stable public contract or engineering theories. A consuming
project owns its own original, project, and formal requirements, combined-system boundary, claims,
and implementation mapping. It reuses the established formal theory; it does not inherit another
project's requirement authority or receipt identity.

## Repository closure

Repository binding should be derived rather than repeated on individual theorems.

- A claim reaches implementation repository IDs through its formal requirement and subject.
- A proof job reaches proof and support repository IDs through its actual declared theory and
  Isabelle source closure.
- A job receipt binds the union of those exact repositories.
- A release bundle binds the complete repository closure of the assurance instance.

For a composite XVisor and ACRN-DM theorem, the resulting receipt may therefore bind:

```text
composite-proof@P
xvisor-proof@XP
xvisor@X
acrndm@A
```

Each entry records role, commit, and tree. Local paths are operational inputs, not evidence identity.

## Release and development boundaries

Official validation must continue to require that every bound repository is a clean Git root. All
commits and trees must be captured before materialization, and every normative input must come from
those captured Git blobs.

Changing an implementation binding remains an implementation transition and requires the existing
authority record. Changing derived proof or support source produces a new contract and receipt but
does not create implementation authority. A development-only path may use an uncommitted proof tree,
but it cannot issue evidence.

FAF still cannot decide whether an Isabelle model faithfully describes a newly bound implementation
revision. Requirements, subject boundaries, implementation mapping, and review discipline retain
that responsibility.

## Non-goals

This proposal does not add:

- repository cloning, fetching, remote URL identity, or dependency resolution;
- Git submodule acceptance;
- a proof package registry or general assurance graph;
- profile inheritance or composition;
- trust in a prior receipt as a theorem premise;
- automatic C/model fidelity;
- compatibility readers for an incompatible source schema.

If adopted in an incompatible FAF release, projects start a new initial frontier under the normal
version policy.

## Minimum acceptance scenario

An implementation is justified only when one integration fixture establishes all of the following:

1. `xvisor-faf` remains independently buildable and receiptable.
2. `xvisor-acrndm-faf` imports and rebuilds the exported XVisor session without copying its theories.
3. The composite theorem is audited in one qualified adapter execution.
4. Its receipt binds the composite proof, XVisor proof, XVisor implementation, and ACRN-DM
   implementation commits and trees.
5. Changing any used proof or implementation repository invalidates the frozen binding.
6. An undeclared repository, session root, theory, ambient heap, dirty official input, or mismatched
   revision is rejected.
7. Development validation remains explicitly non-evidentiary.

Until this scenario exists, retain the current 7.0.3 repository and session model.
