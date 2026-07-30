# 可插拔 repository binding 与 proof-source 复用

## 状态

这是一个延后设计提案。FAF 7.1 未实现它；本文档不改变 source schema、command、adapter、
contract、receipt 或 release behavior。应等待第二个确实需要复用现有 proof repository 的
assurance project 出现后，再考虑实现。

## 问题

当前 baseline 在每个 repository declaration 中混合了三种不同 concern：

- requirement 和 evidence 使用的 logical repository identity；
- 某个 workspace 使用的 local filesystem path；以及
- 某次 release 选择的 exact revision。

FAF 可以绑定多个 implementation/support repository，但恰有一个 proof repository 拥有项目，
且一个 Isabelle job 只有一个 session root。未来的 `xvisor-acrndm-faf` 等项目可以同时绑定
两个 implementation repository，却无法自然地重建并扩展现有 `xvisor-faf` Isabelle session。
实际退路只能是复制或迁移 theory source，这会丢失 repository-level proof reuse，并造成
不必要的分叉。

## 期望模型

Assurance project 应声明 logical repository slot。execution-time binding 再把每个 slot 映射
到一个 local Git repository。正式验证应捕获干净 repository 的 exact commit/tree，并从
evidence semantics 中排除 local path。

例如，项目可以声明：

```toml
[[repositories]]
id = "xvisor"
role = "implementation"

[[repositories]]
id = "acrndm"
role = "implementation"

[[repositories]]
id = "xvisor-proof"
role = "support"
```

在 proof source repository 外提供的 local binding 可以选择：

```toml
[[bindings]]
id = "xvisor"
path = "../xvisor"

[[bindings]]
id = "acrndm"
path = "../acrn-dm"

[[bindings]]
id = "xvisor-proof"
path = "../xvisor-faf"
```

Binding syntax 和 transport 有意保持未定。typed external file 和可重复 CLI option 都可能
合理；在完整边界接受审查之前，不应加入其中任何一种。

## Proof 复用

Proof reuse 应基于 source 和 session。Composite project 应能登记一个确切的 `xvisor-faf`
support commit，在同一次 qualified adapter execution 中重建它导出的 Isabelle session，
并用自己的 theory 扩展该 session：

```text
xvisor-faf@XP
  exports XVisor_Guest_Recovery

xvisor-acrndm-faf@P
  builds XVisor_ACRNDM = XVisor_Guest_Recovery +
```

Adapter 只能发现显式绑定、repository-qualified 的 session root。它必须在接受的 toolchain
下重建 dependency，并审计最终 theorem 的 kernel dependency；不得加载 ambient heap，也
不得把先前 JSON receipt 变成 Isabelle assumption。

Reusable proof module 应导出稳定的 public contract 或 engineering theory。Consumer project
拥有自己的 original/project/formal requirement、combined-system boundary、claim 和
implementation mapping。它复用已经建立的 formal theory，但不继承另一项目的 requirement
authority 或 receipt identity。

## Repository 闭包

Repository binding 应派生得到，而不是在每个 theorem 上重复。

- Claim 通过 formal requirement 和 subject 到达 implementation repository ID。
- Proof job 通过实际声明的 theory 和 Isabelle source closure 到达 proof/support
  repository ID。
- Job receipt 绑定这些 repository 的并集。
- Release bundle 绑定 assurance instance 的完整 repository closure。

因此，一个组合 XVisor/ACRN-DM theorem 的 receipt 可以绑定：

```text
composite-proof@P
xvisor-proof@XP
xvisor@X
acrndm@A
```

每个条目记录 role、commit 和 tree。Local path 是 operational input，不是 evidence identity。

## Release 与 development 边界

正式验证必须继续要求所有绑定 repository 都是干净 Git root。所有 commit/tree 都必须在
materialization 前捕获，所有 normative input 都必须来自捕获的 Git blob。

改变 implementation binding 仍是 implementation transition，需要现有 authority record。
改变 derived proof/support source 会产生新的 contract 和 receipt，但不会创造 implementation
authority。development-only 路径可以使用 uncommitted proof tree，但不能签发 evidence。

FAF 仍无法判断 Isabelle model 是否忠实描述新绑定的 implementation revision。Requirement、
subject boundary、implementation mapping 和 review discipline 继续承担这一责任。

## 非目标

本提案不增加：

- repository cloning、fetching、remote URL identity 或 dependency resolution；
- Git submodule acceptance；
- proof package registry 或 general assurance graph；
- profile inheritance 或 composition；
- 把先前 receipt 当作 theorem premise 的信任；
- 自动 C/model fidelity；
- incompatible source schema 的 compatibility reader。

如果在不兼容 FAF release 中采纳，项目应按照常规 version policy 开启新的 initial frontier。

## 最小 acceptance scenario

只有一个 integration fixture 能建立以下全部事实时，实现才有充分依据：

1. `xvisor-faf` 仍能独立 build 并产生 receipt。
2. `xvisor-acrndm-faf` 不复制 theory，直接 import 并重建导出的 XVisor session。
3. Composite theorem 在一次 qualified adapter execution 中完成 audit。
4. Receipt 绑定 composite proof、XVisor proof、XVisor implementation 和 ACRN-DM
   implementation 的 commit/tree。
5. 改变任何实际使用的 proof 或 implementation repository 都会使 frozen binding 失效。
6. 未声明 repository、session root、theory、ambient heap、dirty official input 或 revision
   mismatch 会被拒绝。
7. Development validation 始终明确为非证据结果。

在这一 scenario 出现之前，保留当前 FAF 7 repository/session model。
