# 宪章

## 1. 受治理边界与派生工作

FAF 8 将需要人工语义把关的接口边界与可由 Agent 自主演进的内部实现分离：

- **受治理边界（Governed Boundary）**：包含活动 Profile、意图与系统边界文档（`intents`）、每个模块的公开形式化契约（`contracts` 及其 `exports`）、每个义务的目标规格（Isabelle 契约锚点或 `contract_predicate`；CBMC 的 `harness`、`c_shims`、`sources`、`unwind`、`stubs` 与 `mutations`）。这些内容共同决定 `governed_sha256`。
- **派生实现（Derived Realization）**：模块内部的 `private` 理论、辅助状态模型、中间引理与证明脚本。只要不修改受治理边界且通过封口与内核门禁，派生层可以任意重写而不改变 `governed_sha256`。

修改实现仓库代码需要真实 Git 提交；`faf release` 会绑定所有相关仓库的干净 Git `commit` 与 `tree` 摘要。若新发布版本相对父 Bundle 修改了 `governed_sha256`，必须显式提供 `governance_note` 说明原因。

## 2. 正交的证据层级与状态

每条验证义务分别声明**证据层级（`tier`）**与**当前状态（`status`）**：

- `tier`：
  - `bounded-c`（由 `cbmc.v1` 产生）：针对绑定实现仓库中的真实 C 源码，在显式声明的编译宏、头文件 Shim、外部桩函数与循环展开界限下完成的位精确安全性、契约一致性与非空洞可达性检查（可选附带故障变异敏感度探针）。
  - `formal-proof`（由 `isabelle.v1` 产生）：在零新增公理、零 oracle 和模块契约封口约束下，经 Isabelle 内核检查的形式化定理证明。
- `status`：
  - `verified`：对应后端建立了所声明层级的正面证据；
  - `refuted`：对应后端建立了可复现反例或矛盾定理；
  - `open`：尚未闭环，显式记录 `blocker` 类别与原因，不计入已验证结论。

## 3. 缺口管理原则

框架允许工程范围与自动化边界上的显式妥协（如固定循环展开上界、将底层内联汇编抽象为受治理的 Shim 头文件、或将外围函数登记为 `stubs`），但所有此类假设必须集中在受治理边界内并由 `faf audit` 单页公开展示。任何局部隐藏假设（未登记的无体外部函数、不可达空洞断言、`axiomatization`、`oracle` 或跨模块私有定义展开）均由工具机械拒绝。
