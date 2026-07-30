# Architecture

FAF 7 uses five source manifest kinds: baseline, requirements, modules, claims, and typed jobs. Generated
contracts, receipts, logs, and bundles remain outside the proof repository. There is no legacy reader,
generic entity graph, user-defined executor, model registry, or workflow state machine.

The command path is deliberately linear:

1. capture clean repository commits and trees from the bootstrap baseline;
2. materialize exact Git blobs without archive attributes or ambient files;
3. parse and validate the project only from that immutable candidate;
4. freeze the active semantic closure into a canonical contract;
5. independently reconstruct and validate the serialized contract;
6. execute built-in adapters under the externally accepted runtime;
7. validate typed receipts and the immediate release transition;
8. emit an immutable bundle for external acceptance.

The separate `develop` command reads the current working tree and reuses the source checks, proof build,
and theorem-anchor audit without entering this release path. It emits no contract, receipt, bundle, or
accepted outcome, and its optional logs are not evidence.

The source loader provides authoring diagnostics. The pure contract validator does not trust its
conclusions: it reconstructs active requirement lineage, governed projection, modules, claims, jobs,
anchors, and trust-policy hashes from the serialized object. This is the intentional semantic
duplication; other layers stay procedural.

The Isabelle adapter builds with proofs enabled and saves a temporary session heap. It selects the build
thread count from the executing process's CPU affinity, with a host CPU-count fallback. The actual
invocation is retained in the receipt-bound build log as opaque execution evidence, without adding
tool-parameter semantics to the receipt schema. The build's cumulative CPU safety envelope scales with
that parallelism while the job timeout remains a wall-clock deadline.

The trusted core launches only its fixed adapter argv, with a fresh HOME/cache, a constructed
environment, process-group timeout handling, and address-space, CPU, file-size, and descriptor limits.
It does not create user, mount, or network namespaces. Filesystem, network, and hard resident-memory
isolation are properties of the accepted external runtime identity, not claims made by the process
runner.

The trusted core then generates a fixed child session that imports only the contracted anchor theories.
Its ML audit obtains the named kernel theorems and uses Isabelle's `Thm_Deps` interface to inspect the
transitive dependency and oracle metadata retained in their proof bodies. Candidate theories cannot
replace this audit because embedded ML, setup hooks, translations, and oracle declarations are rejected
before execution. The receipt binds the actual theorem, proposition, derivation identity, dependency
names, oracle status, and local source closure. Missing anchors, oracles, undeclared local theories, or
changed theory hashes fail the job. Isabelle heaps, databases, and audit inputs are temporary working
state and are removed after a successful audit; only receipt-listed outputs remain.

Candidate assurance theories may not embed Isabelle/ML, setup hooks, custom method implementations,
syntax-translation code, or oracles. This keeps executable extensions in the reviewed toolchain rather
than treating proof-source code as part of the kernel TCB. The kernel-metadata audit remains a second line of
defense.

Modules own theories, not people or generic entities. Direct cross-module imports require an explicit
acyclic dependency and a public provider theory. Isabelle transitive imports are not hidden, so public
theories should be small semantic contracts; this convention is guidance rather than a second module
system.

The installed `faf7` Python package is the versioned trusted core. Its code manifest is checked at
runtime and its digest is recorded in new contracts. The full source release, including documentation,
examples, and tests, has a separate distribution manifest. Historical bundles are verified with their
recorded FAF release. A new release may validate an immediate parent only while its schema remains
accepted; an incompatible schema starts a new initial frontier instead of adding a legacy reader.

FAF 7.1 intentionally has no C adapter. A C claim can bind implementation commits and retain proved
formal facts, but cannot be promoted by a hand-written model or an unverifiable fidelity declaration.
