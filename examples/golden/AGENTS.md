# Assurance agent rules

Before assurance work, identify the exact FAF release selected by
`assurance/baseline.toml`. Read that release's `AGENTS.md`, `README.md`, and
every document in the README's "Read first" order. Then read the active
profile, subject boundary, and complete requirement lineage before changing
requirements, models, proofs, claims, implementation bindings, or releases.

For implementation-informed work, inspect the exact bound implementation
before modeling it. Derive the model from material implementation semantics,
not from the desired theorem, and keep reviewed projection distinct from
qualified implementation refinement.

Use `faf7 develop` for non-evidence working-tree checks. Only a clean,
committed release execution produces receipts and an accepted checkpoint.
