# Working-tree 开发验证

## 目的

FAF release validation 刻意只接受干净、已提交的 repository。`check`、`freeze` 和 `execute`
都会准备 immutable Git candidate，因此即使只做 source check，也会拒绝 dirty working tree。
在证明开发期间，这会迫使 agent 创建临时 commit，或者在 FAF 之外运行 Isabelle。前者增加
无谓摩擦；后者可能偏离 qualified adapter 的 source check、build setting 和 theorem-anchor
audit。

## 克制的 development command

`faf7 develop` 验证当前 working tree，但不产生 evidence。它会：

- 加载当前 manifest 和声明的 source file，包括尚未提交的已声明 input；
- 执行通常的 source、module、import、claim 和 prohibited-command check；
- 在 proofs enabled 的情况下构建 active Isabelle session，并沿用 qualified adapter 的限制；
- 通过相同的受信任 child-session mechanism 审计声明的 theorem anchor；
- 返回常规 success/failure status，并且只保留明确请求的本地 log；
- 明确标识所有结果都是 development validation，而不是 release evidence。

该命令不冻结 contract、不签发 receipt、不构建 release bundle、不验证 parent transition，也
不赋予 accepted claim outcome。它不得创建 synthetic commit 或 tree identity。development
路径的任何 output 都不能被 `faf7 verify` 接受。它会检查配置的 Isabelle version，但跳过
release 路径的完整 toolchain tree measurement。

## Release 边界

现有 release 路径保持不变：`freeze` 和 `execute` 要求 repository 干净，物化确切 Git blob，
绑定 repository commit/tree，并产生唯一可接受的 receipt。成功的 development run 只表示
当前 working state 通过了同一组可用 proof check；它不说明 immutable identity、release
continuity、producer authentication 或 C refinement。

## 强制执行的 acceptance boundary

测试建立以下事实：

1. 包含有效修改的 dirty proof working tree 无需临时 commit 即可检查；
2. malformed manifest、prohibited Isabelle command、proof failure 和 missing theorem
   anchor 都会以非零状态失败；
3. development 路径无法产生可被 release verification 接受的 contract、receipt 或 bundle；
4. uncommitted input 永远不会被错误标记为 repository 当前 `HEAD`；以及
5. 现有 clean-commit release 和 receipt test 保持不变并通过。

此命令是开发便利，不是第二套 assurance workflow，也不是 release closure 的例外。

## Checkpoint 节奏

项目可以在两次 release 之间积累多个经过检查的 proof 或 implementation commit。不会为每个
commit 产生 receipt：每次成功的 `develop` 只验证当时的 working state，而下一次 release
会相对于直接 parent 验证并绑定完整 candidate。

Release 的频率应使 parent-to-candidate 的 Git/contract delta 仍可审查、可恢复，但不必机械
地在每个 property 后 release。这个节奏由项目决定。Git 记录中间 source commit；parent 和
candidate contract 记录两个 accepted checkpoint 上确切的 repository、input、claim、
anchor 和 governed boundary。
