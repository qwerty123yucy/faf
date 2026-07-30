# Workflow

1. Fix the original intent, active profile, subject, target, and externally visible obligation.
2. Inspect existing public theories and choose the smallest semantic module that should own the result.
3. For implementation-informed work, inspect the exact implementation commit before modeling it.
4. Model, challenge, add justified assumptions, find counterexamples, and refactor the derived layer.
5. Use `faf7 develop` while the proof tree is uncommitted; its result is never release evidence.
6. Finish each active requirement as `proved`, `refuted`, or `blocked`.
7. Commit the proof repository with a descriptive message and pin implementation repositories to full
   commit IDs.
8. If the governed boundary changed, attach the external decision artifact for that transition. If an
   implementation commit changed, record the repository and reason.
9. Freeze one immutable contract under an externally accepted trust policy, execute every active job,
   verify the receipts and parent, and publish the resulting bundle through the acceptance process.

Steps 3 through 8 may repeat across several proof and implementation commits before step 9. FAF does
not require one release per theorem or commit. Use Git to inspect the commit delta and the parent and
candidate contracts to inspect the exact assurance delta; do not add a second framework-maintained
history or status model.

## Modeling guide (reviewed, not enforced)

Prefer a small public theory that states vocabulary and semantic contracts, with representation and
proof machinery in dependent modules. Reuse an existing public concept instead of creating a parallel
name or state model. Keep state, transition, environment, and guarantee boundaries explicit.

Premises are part of the theorem and may be changed freely while developing the middle layer, but they
must not smuggle in the desired conclusion or contradict the governed scope. Explain a non-obvious
constraint close to the theorem. For C-informed models, document the important mapping from C state and
events to the abstract state. FAF checks neither reasonableness nor fidelity.

Derive an implementation-informed model from the exact bound implementation and the implementation
semantics relevant to the claim, not from the conclusion the proof is intended to establish. Preserve
material behavior, and make each non-obvious abstraction explicit enough to review against the bound
source.

Keep reviewed implementation projection, proof-internal refinement, and qualified implementation
refinement distinct. A faithful projection plus a proof about an abstract execution model does not by
itself establish that the implementation refines that model. The theorem name, claim summary, and
release statement must describe only the deepest boundary actually established by accepted evidence.

For concurrent reasoning, establish the synchronization primitive or API contract separately before
using it to derive serialization of protected operations. State the memory, liveness, lifecycle, and
environment boundaries required by the result rather than letting them enter implicitly.

Do not register exploratory edits. The final theorem, its premises, module interface, committed inputs,
and evidence are the maintained record.

## Requirement and portfolio organization (reviewed, not enforced)

### Requirement decomposition

Natural-language requirements are not expected to form one-to-one boundaries. One original requirement
may have several project refinements, one project requirement may have several formal refinements, and
each refinement may cite several parents. The parent arrays are complete traceability edges, not a
general relationship model.

Split a requirement when its governed scope, target, outcome, or change authority can vary
independently. Do not create requirements merely to mirror lemmas, files, proof steps, or internal
contracts. Those belong to proof architecture and may be refactored without changing requirement
identity.

### Portfolio and contract ownership

A proof repository normally represents a governed assurance portfolio for a system or product
lineage, not one repository per requirement. Requirements under the same governance and release
lifecycle should normally be sibling semantic domains that share the repository's requirement,
module, and claim manifests. Use a separate proof repository when the governed system, authority
boundary, or release lifecycle is genuinely independent. Directory names remain a project convention,
not FAF schema.

Keep profile, subject, and release identity distinct. A profile states the active assurance envelope;
a subject names what is guaranteed and the relevant implementation repositories; a release binds exact
commits and evidence. Do not collapse these roles into a single requirement-specific or release-specific
document.

Place contracts with their semantic owner. A domain's public contract remains in that domain even when
other domains import it. Promote a contract into a common foundation only after real independent
consumers establish a stable shared meaning; a filename suffix or anticipated reuse is not sufficient.
Keep proof machinery private unless it is itself an intentional stable interface.

## Failure paths

If a counterexample exposes an implementation defect, preserve the replayable diagnostic against the
old commit. After external authorization, make the minimal implementation commit and record that commit
change, its reason, and optionally the diagnostic bundle hash in the next release.

If the issue is a derived assumption or model error, correct the middle layer and prove the final claim;
the exploration history is not a framework entity.

If no faithful fix or justified model is available, use `blocked` with the concrete blocker and reason.
List only kernel-checked `established` theorems. Important conjectures may remain in comments or branches,
but cannot discharge later proofs.
