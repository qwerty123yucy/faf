# Agent rules

Read `docs/CONSTITUTION.md`, `docs/TRUST.md`, and the active project boundary before changing a
claim. Project/formal requirements, models, internal constraints, theorem decomposition, and proof
architecture may be changed autonomously when they remain faithful to the governed boundary.

When a model is intended to describe C before qualified refinement exists, derive it from the exact
bound implementation rather than from the desired theorem. Preserve behaviour material to the
claim, and explain non-obvious abstractions or assumptions near the affected theorem when needed.
Never turn an implementation divergence into a convenient hidden premise. This is agent/reviewer
discipline, not a framework guarantee or registry; such a theorem is formal evidence, not a C
refinement result.

Do not silently shrink a profile, change a subject or target, add an external obligation, or alter
original intent. Those require an external decision. Do not modify an implementation repository
without project authorization; any accepted implementation change must be a real commit and must
be recorded against the parent frontier.

Exploration is not normative state. Do not add attempt logs, constraint registries, debt graphs,
or generic lifecycle objects. Final outcomes are `proved`, `refuted`, or `blocked`. Never use
`sorry`, `oops`, `admit`, or quick-and-dirty proof modes in assurance scope.

Assurance theories must not embed Isabelle/ML, setup hooks, custom methods, syntax translations, or
oracles. Keep executable extensions in the reviewed toolchain/adapter boundary, not candidate source.

Only built-in qualified adapters may produce evidence. Never add an arbitrary command capability
or an unisolated fallback to make a validation pass.
