# Agent 规则

修改 claim 前，先阅读 `docs/CONSTITUTION.md`、`docs/TRUST.md` 和当前项目边界。只要始终忠实于
受治理边界，项目/形式化需求、模型、内部约束、定理分解和证明架构都可以自主修改。

在尚无合格 refinement、而模型旨在描述 C 时，应从确切绑定的实现推导模型，而不是从期望得到
的定理反推模型。保留对 claim 有实质影响的行为；必要时，在相关定理附近解释不显然的抽象或
假设。绝不能把实现偏差变成便于证明的隐藏前提。这是 agent/reviewer 的纪律，不是框架保证或
登记机制；这样的定理是形式化证据，不是 C refinement 结论。

不得悄然缩小 profile、改变 subject 或 target、增加外部义务，或者改变原始意图。这些变更需要
外部 decision。未经项目授权，不得修改实现仓库；任何获准的实现变更都必须形成真实 commit，
并相对于父 frontier 记录。

探索过程不是规范状态。不得增加尝试日志、约束登记表、债务图或通用生命周期对象。最终结果
只有 `proved`、`refuted` 或 `blocked`。assurance scope 内绝不能使用 `sorry`、`oops`、`admit`
或 quick-and-dirty 证明模式。

Assurance theory 不得嵌入 Isabelle/ML、setup hook、自定义 method、syntax translation 或
oracle。可执行扩展应位于经审查的 toolchain/adapter 边界，而不是 candidate source 内。

只有内置的合格 adapter 可以产生 evidence。不得为了让验证通过而增加任意命令能力，或加入
脱离既定运行时边界的后备执行路径。
