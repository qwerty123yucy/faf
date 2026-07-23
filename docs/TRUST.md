# Trust model

## What FAF establishes

FAF validates candidate Git identity, active governed scope, typed claim/evidence closure, exact theorem
anchors, module import discipline, adapter-policy binding, receipt coverage, and immediate bundle
continuity. It rejects candidate-selected commands and capability declarations.

FAF does not decide natural-language adequacy, premise reasonableness, C/model fidelity, tool
correctness, organizational permission, or artifact authorship. In 7.0 it makes no positive C-semantics
claim.

Assurance theories are declarative inputs: embedded ML/setup/translation commands and oracle declarations
are rejected. Executable extensions must be reviewed as part of the accepted toolchain or adapter.

## Trusted computing base

The trusted core is the installed `faf7` code package named by release and SHA-256. Git object access,
bubblewrap, the accepted Isabelle distribution, Isabelle/Pure kernel and theorem-dependency interfaces,
and the externally reviewed host runtime are also in the operational TCB. A malicious host OS, root
user, kernel, or accepted tool is outside this threat model.

`measure-isabelle` measures an Isabelle tree, version, and the selected bubblewrap binary. It does not
approve them. The resulting policy must be supplied and accepted outside the proof repository. Loading
the policy checks the toolchain tree, version, bubblewrap version and binary hash; execution remeasures
the toolchain before issuing a receipt. The runtime ID identifies the separately reviewed system
libraries and host policy.

## Execution boundary

Execution receives exact materialized repository trees read-only, the accepted toolchain read-only, a
fresh HOME/cache, fixed locale and timezone, typed adapter arguments, explicit CPU/memory/file limits,
and a private writable artifact directory. Environment variables are constructed, output capture is
bounded, network and other namespaces are unshared, and ambient workspace and shell state are not
mounted.

The process address-space, CPU, file-size, and descriptor limits are derived from the job envelope.
Because JVM and Poly/ML reserve more virtual space than resident memory, hard resident-memory accounting
remains part of the externally reviewed runtime (for example, a cgroup).

System libraries, `/etc`, fontconfig, the Linux kernel, and resource-accounting behavior belong to the
external runtime identity; they are not falsely included in the Isabelle-tree digest. Stronger OCI,
Nix, or remote-attestation execution can replace that external runtime without changing the source
domain model.

## Evidence and acceptance

The trusted child-session audit over kernel theorem metadata is the Isabelle evidence check. Lexical
theory parsing is only preflight. A valid receipt covers every contract anchor and the required local
import closure, contains no accepted oracle dependency, and is bound to the contract, accepted tool
policy, runner, sources, and artifact hashes.

Canonical hashes detect mutation and link objects; they are not signatures and do not prove who ran the
tool. External acceptance must authenticate the producer or storage channel and retain the bundle chain.
The core verifies the immediate parent supplied to it; an external ledger supplies complete historical
availability and policy approval.
