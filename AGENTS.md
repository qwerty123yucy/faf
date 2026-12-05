# FAF Agent 操作卡（面向多角色职责分离与跨模型兼容工作流）

单一会话上下文同时承担“模块建模、裸机头文件适配、CBMC 符号驱动、Isabelle 证明与自我复核”时，容易因上下文膨胀与角色混同出现漏测接口或弱化规格迁就代码的问题。

## 多子 Agent 工具隔离编排（推荐，`agents/claude_agents.json`）

当运行环境支持子 Agent 配置（如 Claude Code `--agent faf-coordinator --agents agents/claude_agents.json`）时，通过**工具权限物理隔离**将形式化验证工作流拆分为 6 个单一职责角色：

1. **`faf-coordinator`（顶层薄编排器，仅持 `Agent`/`Task`/`Read`/`Glob`，无 `Bash`/`Write`/`Edit` 权限）**：不在主上下文通读大段源码或手写验证文件，按“契约建模 $\rightarrow$ 分域验证（含契约/实现冲突回退）$\rightarrow$ 独立只读审计”状态机纯前台调度各阶段（禁用 `run_in_background: true`），并在返工时复用对应执行子 Agent 会话。
2. **`faf-modeler`（建模与契约）**：按语义子系统划分模块边界（区分 `contracts` 与 `private`，不压扁为单一巨石模块；同仓多 Isabelle 会话分设独立 `session_root`），对照公开头文件全集编写 `assurance/*.toml`、单源无循环契约头 `contracts/*_contract.h` 与公开契约 `.thy` 声明，如实填写 `bridge_note` 与 `grounding`，跑通 `faf check`（不编写过程散文台账，不越界编写复杂私有证明）。
3. **`faf-c-refactor`（C 封装与差分重构，按需调用）**：仅在需修改 `impl:` C 源码时调用，用 `FAF_PRIV` 封口结构体内部成员、分离纯状态决策与外部副作用，按函数族指定可重复 `--entry` 与 `--unwindset` 运行真实调用 `faf_old_*` 的 `faf equiv`（及经确认的 `intended_diff`）验证行为保持或精确圈定缺陷修复域，禁止触碰 `assurance/` 与 `contracts/`。
4. **`faf-cbmc-verifier`（CBMC 符号验证）**：在不修改受治理契约的前提下，直接复用 `impl:` 真实业务头文件，按接口细粒度配置 `entries` 与 `unwindset` 编写基于 `nondet_faf_*` 全域符号输入与外部副作用检查的 `harnesses/*_harness.c`，通过 `faf run --adapter cbmc.v1 --obligation <ID> [--entry <slice>]` 跑通验证。
5. **`faf-isabelle-prover`（`Isabelle2025-2` 形式化验证）**：维护模块密封边界（`contracts` / `private` / `exports`），通过公开导出特征引理而非跨模块展开私有 `_def` 完成证明，通过受管命令 `faf run --adapter isabelle.v1 --obligation <ID>`（自动传递多会话 `-d`、会话堆增量缓存与优雅超时回收）跑通证明与内核审计。
6. **`faf-auditor`（独立只读审计，仅持 `Read`/`Grep`/`Glob`/`Bash`，无 `Write`/`Edit` 权限）**：每次以独立新实例对照真实源码、契约与 `faf audit` 输出，审查接口完备性、对偶桩分支剪枝、非原子窗口与错误码过约束、控制流尾段覆盖，并通过 `mktemp -d` 创建隔离临时副本执行变异充分性核验（Mutation Adequacy Check）检验后置断言判别力；返回 `VERDICT: REJECT` 时由编排器派回对应子 Agent 闭环修正，直至 `VERDICT: PASS`。

（若在无子 Agent 支持的单会话环境中执行，仍须按上述阶段顺序分步推进并逐项自检；清单字段规范与最小样例见 `docs/SCHEMA.md` 与 `examples/golden/`，遇到报错按末尾 `[fix: ...]` 修正。）

## 工具链可用性与跨模型兼容测试原则

以常规或轻量编码模型配合简明自然工程需求开展端到端集成测试、检验工具链易用性并改进框架时，须遵守三项工程边界：
- **禁止被测项目耦合**：本文件与 `agents/*.json` 仅描述跨项目通用的形式化建模、等价重构与独立审查规范，不得写入任何特定被测项目的函数名、结构体名、错误码常数或业务特例；
- **禁止表层启发式补丁**：不得将个别用例报错堆砌为词法正则扫描或魔数阈值，须定位并消除底层头文件耦合、补齐编译器/证明内核级语义不变量或收紧角色物理工具权限；
- **人工治理把关**：自动化角色承担派生验证与变异充分性核查；`governed_sha256` 锁定的公开契约语义、跨语系 `bridge_note` 与最终 `faf audit` 放行由人类架构师复核签发。

---

## 硬性红线（工具机械拦截）

- **职责分离（未经授权不改受治理边界）**：`intents`、`contracts`、`bridge_note`、`witnesses`、驱动前置 `FAF_ASSUME`、`stubs`、`defines`、`c_shims` 与 `disable_checks` 锁定在 `governed_sha256` 中；执行层可调整 `entries`、`unwind`/`unwindset`、私有理论与已锚定驱动的机械样板，但不得擅自弱化契约、删减见证或增改前置假设。
- **禁止跨模块破封、自桩与无主头文件**：禁止 `#include`/`imports` 他模块 `private`；模块自验时禁止启用自身 `FAF_STUB_*`（工具自动在无特权调用方视图下对 `#ifdef FAF_STUB_*` 执行编译与类型预检）；`proof:` 内所有 `.h` 须归属 `modules.toml` 或位于 `proof:c_shims/`；`Isabelle2025-2` 证明禁止直接或经本地辅助引理间接展开依赖模块未导出的定义或 `.simps`。
- **禁止覆盖被测符号、空洞差分、类型错配与断言内嵌副作用**：Harness 禁止重定义被测 `.c` 的外部符号；`faf equiv` 强制核验 `faf_old_*` 与新版函数双侧真实可达；`cc -fsyntax-only` 前置类型检查拦截指针/整数隐式错配与隐式函数声明；带副作用的非纯函数返回值须先赋给局部变量再传入 `assert`/`FAF_CHECK`/`FAF_WITNESS`。
- **禁止隐性逃逸**：被测源码与契约纯规格段禁止包含 `__CPROVER_assume`/`FAF_ASSUME`；契约头经 `cc -E` 后禁止出现循环；`Isabelle2025-2` 理论禁止含 `sorry`/`oops`/`admit`/`axiomatization`/`oracle`/`ML`。未闭环义务如实设为 `status = "open"` 并写明 `blocker` 与 `reason`。
