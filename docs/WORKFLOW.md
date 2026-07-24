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

## Modeling guide (reviewed, not enforced)

Prefer a small public theory that states vocabulary and semantic contracts, with representation and
proof machinery in dependent modules. Reuse an existing public concept instead of creating a parallel
name or state model. Keep state, transition, environment, and guarantee boundaries explicit.

Premises are part of the theorem and may be changed freely while developing the middle layer, but they
must not smuggle in the desired conclusion or contradict the governed scope. Explain a non-obvious
constraint close to the theorem. For C-informed models, document the important mapping from C state and
events to the abstract state. FAF checks neither reasonableness nor fidelity.

Do not register exploratory edits. The final theorem, its premises, module interface, committed inputs,
and evidence are the maintained record.

## Failure paths

If a counterexample exposes an implementation defect, preserve the replayable diagnostic against the
old commit. After external authorization, make the minimal implementation commit and record that commit
change, its reason, and optionally the diagnostic bundle hash in the next release.

If the issue is a derived assumption or model error, correct the middle layer and prove the final claim;
the exploration history is not a framework entity.

If no faithful fix or justified model is available, use `blocked` with the concrete blocker and reason.
List only kernel-checked `established` theorems. Important conjectures may remain in comments or branches,
but cannot discharge later proofs.
