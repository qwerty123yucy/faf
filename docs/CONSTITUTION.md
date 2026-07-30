# Constitution

## Authority and freedom

Approved original intent constrains every lower layer. A proof may not be obtained by silently
strengthening caller obligations, shrinking the supported subject, changing the target, or treating
an implementation-informed model as the implementation itself.

The governed boundary is a derived projection of original requirement sources, the active profile,
active subjects and their implementation repositories, and the obligations identified by
`(original, profile, subject, target)`. Changing that projection requires external decision evidence.
The decision artifact is transition evidence; it is not persistent governed state.

Everything between that boundary and C implementation is agent-maintained derived work. Project and
formal requirements, assumptions, state models, interfaces, lemmas, locales, and proof structure may
be corrected or refactored without recording their edit history. They must remain faithful to the
governed intent. The framework cannot mechanically decide whether a premise is reasonable or a model
is faithful.

Changing an implementation requires external permission, a real repository commit, and a transition
record binding the repository and reason. The framework records authority; it does not grant it.

## Outcomes

Every active formal requirement has exactly one final claim:

- `proved`: accepted evidence establishes the declared formal target;
- `refuted`: accepted evidence establishes a contradiction or replayable counterexample theorem;
- `blocked`: neither conclusion is established.

Operational errors and timeouts are not refutations. A blocked claim contains no target evidence. It
may list separately proved `established` theorems and their supporting evidence. An unproved target is
never available as a downstream fact; conditional knowledge remains a theorem with explicit premises.

## Formal and C targets

A `formal` target says only that the named Isabelle theorem was checked for the exact committed input
and accepted tool policy.

A `c` target binds the relevant implementation repository commits. FAF 7.1 has no qualified C
semantics/refinement adapter, so a C target cannot be `proved` or `refuted`; it remains `blocked`.
Implementation-informed Isabelle theorems may still be recorded as `established` formal facts.

Agents modeling C are expected to follow the actual C semantics relevant to the property: data widths,
overflow, memory and concurrency behavior, control flow, and environmental assumptions. Non-obvious
abstractions or constraints should be explained beside the model or theorem. This is review guidance,
not a machine-enforced claim of C/model equivalence.

## Release closure

Accepted execution starts from clean committed repositories, materializes exact Git tree blobs,
excludes ignored and untracked state, executes every active evidence job, and verifies the complete
contract, receipt, and immediate parent transition. Full release is the correctness rule; manual
impact selection is not.

Content hashes provide identity and mutation detection, not producer authentication. Signing,
authorization, and append-only storage belong to the external acceptance boundary.
