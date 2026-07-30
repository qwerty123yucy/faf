# Source schema

所有 TOML source 都使用 `schema_version = 1`；未知字段一律报错。此 schema 只属于 FAF 7.1，
没有 compatibility 或 migration path。FAF 7.1 移除了 FAF 7.0 的 Bubblewrap policy 和
receipt 字段，因此从 7.0 迁移的项目应开启新的 initial frontier。

## `baseline.toml`

Baseline 声明 framework version、baseline/active-profile ID、manifest path、显式 job
reference、repository 和当前 transition。恰有一个 proof repository 使用 `clean-head`；
implementation 和 support repository 使用完整 Git commit ID。每个 repository 都必须干净。

`change.parent` 是 `initial` 或前一个 accepted bundle 的 SHA-256。Requirement transition
record 包含 `id`、repository-qualified external decision artifact 和 `reason`。
Implementation transition record 包含 `repository`、`reason` 和可选的 diagnostic bundle
SHA-256。旧/新 commit 从 parent/current contract 推导。Decision artifact 是该 transition
的输入，但不属于持久 governed projection。

## `requirements.toml`

Profile 包含 `id` 和受保护的 `source`。Subject 包含 `id`、受保护的 `source` 和
implementation `repositories`。Original requirement 只包含 `id`、`level` 和受保护的
`source`。Project requirement 声明一个非空 `parents` array，指向 original requirement，
并绑定 profile 和 subject。Formal requirement 声明一个非空 `parents` array，指向具有相同
profile/subject 的 project requirement，并增加 `formal` 或 `c` target。这些 array 是完整的
跨层 correspondence；不存在单独的 relationship object 或 relation type。

只有 active profile 的确切 formal/project/original lineage 及其 subject 会进入 contract。
派生的 project/formal source 仍是 proof input，但它们的 identity 和 wording 不是 governed
authority。

## `modules.toml`

每个 module 包含 `id`、非空的 repository-qualified `theories`、以 theory name 表示的
`public`，以及 module `dependencies`。Theory ownership 唯一，dependency 无环；直接的跨
module import 必须指向已声明 dependency 的 public theory。

Theory file 不得使用 proof escape、embedded Isabelle/ML 或 setup command、
syntax-translation code、custom method/simproc setup 或 oracle declaration。

## `claims.toml`

每个 active formal requirement 恰有一个 claim。Source claim 声明 `id`、`module`、
`requirement`、`outcome` 和 `summary`；profile、subject 和 target 从 requirement 派生。

- `proved`：包含 `evidence` job 和 `proof = { theory, theorem }`；
- `refuted`：包含 `evidence`、`reason` 和 `refutation = { theory, theorem }`；
- `blocked`：包含 `reason`、typed `blocker`，以及可选的同 module `established` anchor 和一个
  `supporting_evidence` job。

7.1 只有 `isabelle.v1` 能产生 evidence。因此 C requirement 只能是 `blocked`；其 supporting
Isabelle theorem 仍是 formal fact，不是 C evidence。

## Job 与 trust policy

Isabelle job 只声明 `id`、`adapter = "isabelle.v1"`、repository-qualified `session_root`、
`session`、`timeout_seconds` 和 `memory_mb`。它不能声明 argv、environment、capability、
expected exit code 或任意 command。

External trust policy 绑定 ID、adapter、toolchain path/version/tree SHA-256 和 runtime ID。
本地使用 path，但 contract 会省略它；其余字段和 policy digest 会冻结进每个 active job。
当 filesystem、network 和硬资源隔离是必要属性时，由 runtime ID 覆盖这些经过外部审查的
属性。

## 生成对象

Contract、receipt 和 bundle 是带内部 SHA-256 的严格 canonical JSON。Contract 包含 active
semantic closure、确切 repository commit/tree 和 input hash、派生 governed projection、
job、trust policy、isolation policy 和 transition。Receipt 包含 structured adapter evidence
和 artifact hash。Release bundle 嵌入 contract、receipt、claim、transition、直接 parent、
timestamp 和 verification status。
