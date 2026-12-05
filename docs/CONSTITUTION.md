# 宪章

## 1. 薄人工治理边界与自主派生层

FAF 将需要人类架构师语义把关的契约与妥协边界，同可由 AI Agent 自主演进的机械实现分离：

- **受治理边界（Governed Boundary，计入 `governed_sha256`）**：
  - 活动架构 Profile、允许的 `Isabelle2025-2` 外部会话列表（`trusted_sessions`）、意图与系统边界文档（`intents`）；
  - 每个模块的公开契约文件（单源纯 C `contracts/*_contract.h` 与 `Isabelle2025-2` `*.thy`）、导出引理列表（`exports`）及双语投影说明（`bridge_note`）；
  - 每条义务的验证目标、被测源码列表（`sources`）、编译宏（`defines`）、契约锚点（`contract_header` 或 `contract_predicate`）、结果分区见证列表（`witnesses`）、C 接地链接（`grounding`）、硬件垫片（`c_shims`）、外部桩声明（`stubs`）、被关闭的检查项（`disable_checks`）以及全部前置假设表达式（`assumptions`）。
- **派生实现（Derived Realization，不改变 `governed_sha256`）**：
  - 模块内部的等价 C 重构、私有 `Isabelle2025-2` 理论（`private`）、中间引理与证明策略；
  - 已绑定 `contract_header` 的 CBMC 验证驱动内部机械样板、多场景分片入口（`entries`），以及由于 `--unwinding-assertions` 严格失败闭合而不会产生假阳性的循环展开参数（`unwind` 与 `unwindset`）。

修改实现或证明仓库代码需要真实 Git 提交；`faf release` 绑定所有关联仓库干净 Git `commit` 与 `tree` 摘要。若新发布包相对父发布包改变了 `governed_sha256`，必须显式提供 `--governance-note` 说明理由。

## 2. 正交的证据层级、目标状态与跨层接地

每条验证义务分别声明**证据层级（`tier`）**与**目标状态（`status`）**：

- `tier`：
  - `bounded-c`（由 `cbmc.v1` 产生）：针对真实 C 源码或无循环纯 C 契约，在显式声明的编译宏、硬件 Shim、外部桩与失败闭合展开界下完成的位精确安全性、契约后置一致性、全断言可达性与结果分区见证检查。
  - `formal-proof`（由面向 `Isabelle2025-2` 的 `isabelle.v1` 产生）：在零 oracle、零本地新增非定义公理和跨模块契约封口约束下，经 `Isabelle2025-2` 内核检查的形式化定理证明，并可通过 `grounding` 显式追踪底层 `bounded-c` 契约的实测凭证状态。
- `status`：
  - `verified`：对应后端建立了所声明层级的正面机械证据；
  - `refuted`：对应后端建立了可复现反例或反驳证明；
  - `open`：尚未闭环，显式记录 `blocker` 类别与原因，不计入已验证结论。

## 3. 缺口透明原则

框架允许工程验证中的显式边界妥协（如固定循环展开上界、将内联汇编抽象为 `proof:c_shims/` 垫片头文件、登记尚未契约化的 `adhoc_stubs` 或为合法模回绕配置 `disable_checks`），但所有妥协均被纳入 `governed_sha256` 并由 `faf audit` 单页集中展示。任何局部隐藏假设（未登记无体函数、死分支空洞断言、欠近似自桩、宏内隐藏循环、非定义公理或跨模块展开私有定义）均由工具机械拒绝。
