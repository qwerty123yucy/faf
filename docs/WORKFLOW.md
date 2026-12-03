# 工作流（面向含历史特例与侵入改动的系统代码）

## 1. 人工与多角色 Agent 分工

- **人工 / 架构师把关面（薄且集中，与执行角色分离）**：
  1. 审阅重构阶段 `faf equiv` 驱动中的显式差异条件 `intended_diff(...)`（确认修改的是已确认缺陷而非未文档化的历史承重特例）；
  2. 审定每个模块的单源纯 C 契约 `contracts/*_contract.h`（含 `FAF_CHECK` 后置关系、`FAF_WITNESS` 结果分区与 `#ifdef FAF_STUB_<MOD>` 对偶桩）及双语 `bridge_note`；
  3. 查看单页 `faf audit` 报告（核验 `ATTESTED`/`UNATTESTED`/`STALE` 状态、`C-grounding` 跨层联动状态、`contract_stubs` 与 `adhoc_stubs` 构成、`shims`、`disable_checks`、前置假设清单与 `open` 缺口）。
- **工具能力物理隔离的多子 Agent 执行面（`agents/claude_agents.json`）**：
  为避免通用/轻量模型在单一会话内同时处理建模、裸机头文件、CBMC 驱动、Isabelle 证明与自检导致上下文膨胀和规格弱化，执行层按工具权限物理拆分为：
  - `faf-coordinator`（无 `Bash`/`Write`/`Edit` 权限）：纯状态机编排与返工派发；
  - `faf-modeler`：模块边界划分、`assurance/*.toml`、`contracts/*_contract.h` 与 `bridge_note`；
  - `faf-c-refactor`：按需执行 `FAF_PRIV` 封装与 `faf equiv` 差分等价重构（禁止改动契约）；
  - `faf-cbmc-verifier`：复用真实内核头文件编写全符号化 `harnesses/*_harness.c`（禁止改动契约）；
  - `faf-isabelle-prover`：在模块密封边界内完成 `Isabelle2025-2` 定理证明；
  - `faf-adversarial-auditor`（无 `Write`/`Edit` 权限）：只读红队挑刺与变异试探，输出 `VERDICT: PASS / REJECT` 驱动闭环收敛。

## 2. 脏模块渐进纳管四步法

1. **物理收口外部侵入**：引入 `FAF_PRIV` 宏保护目标模块结构体内部字段，把全库编译报错暴露出的跨文件直接读写逐一收口为目标模块的显式入口函数（保持特例逻辑不变）。
2. **局部解耦与差分等价检验**：将耦合函数拆分为“锁内纯状态决策 + 锁外副作用执行”，用 `faf equiv --from-obligation <ID> --base HEAD ...` 验证工作树实现与基线提交在返回值、非静态全局变量与外部调用轨迹上一致；合入后丢弃临时等价驱动。
3. **验证叶子模块单源契约**：针对锁定的 `contracts/<mod>_contract.h` 与 `witnesses` 列表编写全符号化驱动，运行 `faf run` 通过位精确安全检查、全断言可达性与全部结果分区见证门禁，并经 `faf-adversarial-auditor` 对抗审视核验后置强度。
4. **跨模块对偶组合、协议归纳与签发**：上层 C 模块在 `defines` 中启用 `FAF_STUB_<DEP>=1` 直接复用下层超近似对偶契约桩；有限状态并发交错用 `cbmc.v1`（`sources = []`）在 `*_contract.h` 上做初始基例与单步归纳验证；无界归纳或公理化弱内存片段按需挂载 `Isabelle2025-2`（`isabelle.v1`）并通过 `grounding` 绑定底层 C 义务。各仓库提交干净后运行 `faf release` 生成发布包，并用 `faf audit --bundle release.json` 复核 `ATTESTED` 与 `C-grounding` 状态。
