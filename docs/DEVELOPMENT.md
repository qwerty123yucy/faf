# Working-tree development validation

## Current gap

FAF release validation intentionally accepts only clean committed repositories. `check`, `freeze`,
and `execute` all prepare an immutable Git candidate, so even the source-only check rejects a dirty
working tree. During proof development this forces an agent either to create temporary commits or to
run Isabelle outside FAF. The first adds avoidable friction; the second can drift from the qualified
adapter's source checks, build settings, and theorem-anchor audit.

## Bounded development command

A future `faf7 develop` command should validate the current working tree without producing evidence.
It should:

- load the current manifests and declared source files, including uncommitted declared inputs;
- perform the normal source, module, import, claim, and prohibited-command checks;
- build active Isabelle sessions with proofs enabled and the same qualified adapter restrictions;
- audit the declared theorem anchors through the same trusted child-session mechanism;
- return a conventional success or failure status and retain only explicitly requested local logs; and
- identify every result as development validation that is not release evidence.

The command must not freeze a contract, issue a receipt, build a release bundle, validate a parent
transition, or assign an accepted claim outcome. It must not create a synthetic commit or tree identity.
No output from the development path may be accepted by `faf7 verify`.

## Release boundary

The existing release path remains unchanged: `freeze` and `execute` require clean repositories,
materialize exact Git blobs, bind repository commits and trees, and produce the only admissible
receipts. A successful development run means only that the current working state passes the same
available proof checks; it says nothing about immutable identity, release continuity, producer
authentication, or C refinement.

## Minimum acceptance tests

The implementation is complete when tests establish that:

1. a dirty proof working tree containing a valid change can be checked without a temporary commit;
2. malformed manifests, prohibited Isabelle commands, proof failures, and missing theorem anchors fail
   with a nonzero status;
3. the development path cannot emit a contract, receipt, or bundle accepted by release verification;
4. uncommitted inputs are never mislabeled with the repository's current `HEAD`; and
5. the existing clean-commit release and receipt tests remain unchanged and pass.

This command is a development convenience, not a second assurance workflow or an exception to release
closure.
