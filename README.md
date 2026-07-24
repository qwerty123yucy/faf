# Formal Assurance Framework 7

FAF 7 binds approved intent, committed source, kernel evidence, and an immutable release frontier. It is
a deliberately small orchestration framework: no legacy schema, arbitrary shell evidence, generic
assurance graph, model-fidelity registry, or hidden compatibility layer.

Version `7.0.3` adds non-evidence working-tree validation and replaces singular requirement parents
with explicit non-empty parent arrays. The clean committed release boundary, trusted child-session
audit, receipt schema, and claim semantics remain unchanged.

## Read first

1. `docs/CONSTITUTION.md` — authority, freedom, outcomes, and target meaning.
2. `docs/WORKFLOW.md` — the agent workflow and non-enforced modeling guide.
3. `docs/TRUST.md` — exact guarantee and trusted computing base.
4. `docs/ARCHITECTURE.md` — the closed execution and validation path.
5. `docs/SCHEMA.md` — manifest fields.
6. `docs/DEVELOPMENT.md` — bounded design for non-evidence working-tree validation.
7. `docs/REPOSITORY_BINDINGS.md` — deferred proposal for pluggable source bindings and proof reuse.

`examples/golden` is a source fixture and should be copied to a fresh Git repository before use.

## Commands

```bash
python3 tools/assurance.py check --project-root PROJECT
python3 tools/assurance.py develop --project-root PROJECT \
  --trust /outside/project/isabelle.toml --logs /outside/project/development-logs
python3 tools/assurance.py measure-isabelle \
  --root /path/to/Isabelle --id local-isabelle \
  --runtime-id reviewed-host-runtime --output /outside/project/isabelle.toml
python3 tools/assurance.py execute --project-root PROJECT \
  --trust /outside/project/isabelle.toml \
  --artifacts /outside/project/artifacts --bundle /outside/project/release.json
python3 tools/assurance.py verify \
  --bundle /outside/project/release.json --artifacts /outside/project/artifacts
```

Trust policies, contracts, receipts, logs, and bundles stay outside the proof source repository.

## Release capability

`isabelle.v1` builds with proofs enabled inside a networkless, read-only-source bubblewrap sandbox. A
trusted generated child session reads kernel theorem metadata after candidate ML has been excluded. The
release test covers a valid theorem, a blocked C claim with an established formal theorem, and rejection
of an oracle hidden behind a theorem dependency.

FAF 7.0 has no C semantics/refinement adapter. It binds implementation commits for C-target work but
does not claim that an Isabelle model equals the C program. Such claims remain `blocked`; faithful C
modeling and nearby explanations are review obligations, not an unenforceable registry checkbox.
