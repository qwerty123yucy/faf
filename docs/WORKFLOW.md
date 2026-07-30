# 工作流

1. 固定 original intent、active profile、subject、target 和 externally visible obligation。
2. 检查现有 public theory，选择应当拥有该结果的最小 semantic module。
3. 对 implementation-informed 工作，先检查确切的 implementation commit，再建立模型。
4. 建模、质疑、加入有依据的假设、寻找 counterexample，并重构 derived layer。
5. proof tree 尚未提交时使用 `faf7 develop`；其结果永远不是 release evidence。
6. 将每个 active requirement 完成为 `proved`、`refuted` 或 `blocked`。
7. 用描述性消息提交 proof repository，并将 implementation repository 固定到完整 commit ID。
8. 如果 governed boundary 发生变化，为该 transition 附上 external decision artifact。如果
   implementation commit 发生变化，记录 repository 和 reason。
9. 在外部接受的 trust policy 下冻结一个 immutable contract，执行所有 active job，验证
   receipt 和 parent，并通过 acceptance process 发布生成的 bundle。

第 3 至第 8 步可以跨多个 proof/implementation commit 重复，然后再执行第 9 步。FAF 不要求
每个 theorem 或 commit 都单独 release。用 Git 检查 commit delta，用 parent/candidate
contract 检查确切 assurance delta；不要再增加一套由框架维护的历史或状态模型。

## 建模指南（经审查，不由机器强制）

优先采用小型 public theory 来陈述 vocabulary 和 semantic contract，并把 representation
及 proof machinery 放入依赖模块。复用现有 public concept，不要创建平行的名称或 state
model。明确区分 state、transition、environment 和 guarantee boundary。

Premise 是 theorem 的一部分；开发 middle layer 时可以自由修改，但不得偷渡期望结论，也
不得与 governed scope 冲突。应在 theorem 附近解释不显然的约束。对于 C-informed model，
记录从 C state/event 到 abstract state 的重要映射。FAF 既不检查合理性，也不检查忠实性。

Implementation-informed model 应从确切绑定的 implementation，以及与 claim 相关的
implementation semantics 推导，而不是从目标证明的结论反推。保留有实质影响的行为，并使
每个不显然的抽象都足够明确，能够对照绑定源码审查。

应区分 reviewed implementation projection、proof-internal refinement 和 qualified
implementation refinement。一个忠实 projection，加上关于 abstract execution model 的
证明，本身并不能建立 implementation 对该 model 的 refinement。theorem name、claim
summary 和 release statement 只能描述接受证据实际抵达的最深边界。

对于并发推理，应先独立建立 synchronization primitive 或 API contract，再用它推导受保护
操作的 serialization。明确写出结果所需的 memory、liveness、lifecycle 和 environment
boundary，不要让它们隐式进入证明。

不要登记探索性修改。应维护的记录是最终 theorem、它的 premises、module interface、
committed input 和 evidence。

## Requirement 与 portfolio 组织（经审查，不由机器强制）

### Requirement 分解

自然语言 requirement 不应被假定为一一对应的边界。一个 original requirement 可以有多个
project refinement，一个 project requirement 可以有多个 formal refinement，每个 refinement
也可以引用多个 parent。parent array 是完整的 traceability edge，不是通用关系模型。

当 governed scope、target、outcome 或 change authority 可以独立变化时，才拆分 requirement。
不要仅为映射 lemma、file、proof step 或 internal contract 而创建 requirement；这些属于
proof architecture，可以在不改变 requirement identity 的情况下重构。

### Portfolio 与 contract 所有权

一个 proof repository 通常代表某个 system 或 product lineage 下受治理的 assurance
portfolio，而不是每个 requirement 建一个 repository。同属一套 governance 和 release
lifecycle 的 requirement，通常应作为 sibling semantic domain，共享 repository 中的
requirement、module 和 claim manifest。只有 governed system、authority boundary 或 release
lifecycle 确实独立时，才使用单独的 proof repository。目录名只是项目约定，不是 FAF schema。

Profile、subject 和 release identity 必须彼此区分。profile 陈述 active assurance envelope；
subject 指明被保证的对象及相关 implementation repository；release 绑定确切 commit 和
evidence。不要把这些角色压成一个特定于 requirement 或 release 的文档。

Contract 应随 semantic owner 放置。即使其他 domain import，某个 domain 的 public contract
仍属于该 domain。只有实际的独立 consumer 已经形成稳定共享含义后，才把 contract 提升到
common foundation；文件名后缀或预期复用不足以支持这种提升。除非 proof machinery 本身就是
有意稳定的接口，否则应保持 private。

## 失败路径

如果 counterexample 暴露 implementation defect，应保留针对旧 commit 的可重放诊断。获得
外部授权后，形成最小 implementation commit，并在下一次 release 中记录该 commit 变更、
理由，以及可选的 diagnostic bundle hash。

如果问题是 derived assumption 或 model error，修正 middle layer 并证明最终 claim；探索
历史不是框架实体。

如果没有忠实的修复或有依据的模型可用，应使用 `blocked`，并写明具体 blocker 和 reason。
只能列出经 kernel 检查的 `established` theorem。重要 conjecture 可以留在 comment 或 branch
中，但不能用于解除后续证明义务。
