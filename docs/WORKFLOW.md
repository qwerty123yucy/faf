# 工作流（面向含历史特例与侵入改动的系统代码）

## 1. 人工与 Agent 分工

- **人工 / 架构师把关面（薄且集中，与执行角色分离）**：
  1. 审阅重构阶段 `faf equiv` 驱动中的显式差异条件 `intended_diff(...)`（确认改动的是真缺陷而非未文档化的硬件/时序保命特例）；
  2. 锁定每个模块的公开纯 C 契约 `contracts/*_spec.h`（及可复用契约桩 `*_stub.h`）与关键业务故障变异 `mutations`（纳入 `governed_sha256`，防止执行 Agent 自拟凑数变异）；
  3. 查看 `faf audit` 单页报告（确认 `ATTESTED`/`UNATTESTED` 状态、`contract_stubs` 与 `adhoc_stubs` 比例、`shims`、`disable_checks`、`__CPROVER_assume` 清单与 `open` 缺口）。
- **通用 / 轻量 Agent 执行面（小步闭环）**：
  每次只推进一个独立小步，依赖编译器、`faf check`、`faf equiv`、`faf run` 的即时确定性报错与 `[fix: ...]` 指引修正代码或驱动。

## 2. 脏模块纳管四步法

1. **物理收口外部侵入**：引入 `FAF_PRIV` 宏保护目标模块结构体内部字段，把全库编译报错暴露出的跨文件直接读写逐一收口为目标模块的显式入口函数（此步保持特例逻辑原样不变）。
2. **局部解耦与差分等价检验**：将脏函数拆分为“锁内纯状态决策 + 锁外副作用执行”，用 `faf equiv --from-obligation <ID> --base HEAD ...` 验证工作树实现与基线提交在函数返回值、非静态全局变量与外部调用序列上一致；重构合入后丢弃临时等价驱动。
3. **验证叶子模块并导出契约桩**：针对锁定的 `contracts/<mod>_spec.h` 与 `mutations` 编写前向模拟驱动（把函数调用返回值先赋给局部变量再做 `assert`），运行 `faf run` 通过安全性、全文件非桩断言可达性与变异门禁，并沉淀基于 `*_spec.h` 的 `contracts/<mod>_stub.h`。
4. **跨模块组合与发布**：上层 C 模块直接 `#include "<dep>_stub.h"` 复用已验下层契约桩；有限状态并发交错用 `cbmc.v1`（`sources = []`）在 `*_spec.h` 上做单步归纳验证；无界归纳性质按需挂载 `isabelle.v1`。各仓库提交干净后运行 `faf release` 生成发布包，并用 `faf audit --bundle release.json` 复核 `ATTESTED` 状态。
