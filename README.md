# Formal Assurance Framework (FAF) 9

FAF 面向含大量历史特例、跨模块结构体直写与底层并发耦合的系统级存量 C 软件（如 Hypervisor、微内核子系统、安全固件），提供一套**确定性形式化验证底座 + 工具权限物理隔离的多角色分权工作流 + 跨模型兼容与架构师分级把关**体系。

框架核心为纯 Python 标准库实现（零第三方依赖），持久配置收敛为 3 张严格禁止未知字段的 TOML 清单（`project.toml`、`modules.toml`、`obligations.toml`）和 2 类合格验证后端（位精确模型检测 `cbmc.v1` 与固定面向 **`Isabelle2025-2`** 的 `isabelle.v1`）。

---

## 一、针对的核心问题与方案设计

在真实系统级存量 C 代码上推进 AI 自动化形式化验证，主要受阻于六项结构性问题。FAF 针对每一项问题给出了正交的工程方案：

| 真实工程问题 | 朴素做法的失效原因 | FAF 采用的结构方案 |
| :--- | :--- | :--- |
| **1. 跨模块字段直写与“边改脏代码边建规约”的复杂度传递** | 内部字段暴露进公开契约导致调用方状态空间组合爆炸；重构与建模混做极易击穿证明链并误删未文档化的历史承重特例 | **`FAF_PRIV` 编译期零开销物理封口**收口外部侵入 + **`faf equiv` 合入即弃的无状态双版本差分等价检验**（强制 `faf_old_*` 与新版双侧符号可达，用显式 `intended_diff` 隔离缺陷修复域） |
| **2. `spec/stub` 双文件失步、手写简化桩欠近似与裸机头冲突** | 双文件易失步；固定返回 `0` 或单一错误码的简化桩掩盖异常路径；引入宿主 `<stdbool.h>`/`<stdint.h>` 与内核头冲突诱发伪造业务头 | **裸机洁净 `faf_contract.h`**（`__CPROVER__` 下零宿主标准库依赖）+ **单源无循环契约头 `*_contract.h`**（同时承载纯规格、`FAF_WITNESS` 分区见证与 `#ifdef FAF_STUB_*` 超近似对偶桩，并在叶子自验时做零特权调用方 `cc -fsyntax-only` 预检） |
| **3. `C <-> 高阶逻辑` 双轨失步、保守公理误报与跨模块破封** | 全量手工转写负担重且易失步；粗糙证明树扫描误报 `record` 类型公理或提供方自有引理内部证明 | 位宽状态机留 `cbmc.v1`，无界归纳与弱内存按需挂 **`Isabelle2025-2`**（共享隔离会话堆）；内核剥离前导 `OFCLASS` 校验保守公理、模块边界作用域 `Proofterm` 遍历、对称 `bridge_note` 与 `C-grounding` 过期联动 |
| **4. 治理锁过粗阻碍演进 vs 放开后规格被静默弱化** | 锁死整个 `harness.c` 与 `unwind` 会因等价重构频繁阻塞；完全放开则纵容加严假设或删减边界见证 | **薄受控治理面 `governed_sha256` 与派生层分离**：依托 `--unwinding-assertions` 失败闭合释放 `unwind` 与驱动样板，仅锁定意图、契约、桥接、见证、桩、Shim 与前置假设表达式 |
| **5. 单会话上下文稀释、自我复核偏移与委派失效** | 单会话包揽导致千万 Token 上下文发散、漏接口、省对偶桩、合巨石模块；主会话保留写/执行权时提示词委派建议形同虚设（`0` 次委派） | **工具权限物理隔离的 6 角色分权工作流**（`agents/claude_agents.json`）：剥夺编排器 `Bash`/`Write`/`Edit` 迫使纯调度；建模/重构/CBMC/Isabelle 物理分权；剥夺独立只读审计 `Write`/`Edit` 并以 `/tmp` 变异充分性核验驱动返工 |
| **6. 长提示词掩盖工具缺陷 vs 项目特例耦合** | 靠长篇个案提示词硬绕工具暗坑无法检验真实易用性；写入项目特定函数名或词法正则会破坏跨项目通用性 | **工具链可用性兼容测试与架构师分级把关**：通过无预设上下文的端到端集成测试检验常规/轻量编码模型兼容性，坚持“零项目耦合、零词法/魔数补丁、只收紧底层不变量与物理权限边界”；公开契约与 `faf audit` 由架构师复核 |

---

## 二、三层核心架构

### 1. 确定性验证底座（对 AI 与提示词完全零感知）
- **L0 编译期物理封口（`faf_private.h`）**：普通 C 编译期改写外部编译单元可见的结构体成员名，零运行时开销定位跨模块直写。
- **L1 无状态差分等价重构（`faf equiv`）**：流式提取 Git 基线源码并按符号表自动重命名外部符号（自动对齐未提交的同模块 `FAF_PRIV_*` 宏），支持按函数族可重复 `--entry` 分片与 `--unwindset` 循环精准设界，经 `--list-goto-functions` 核验新旧函数双侧可达后检验全输入域关系等价，合入即删。
- **L2 单源对偶契约与双后端验证（`cbmc.v1` + `isabelle.v1`）**：`cc -M/-E/-fsyntax-only` 预检传递头封口、无特权对偶桩编译与严格指针/整数类型；支持 `entries` 多场景并行分片、`unwindset` 循环限界与 `--cover assertion` 分区见证聚合门禁；`sources = []` 模式支持纯规格单步并发归纳；`Isabelle2025-2` 支持多 `session_root` 子会话继承与按会话批量内核审计（零 oracle、零新增非定义公理、`Term.aconv`/$\beta\eta$ 契约校验与模块边界证明图封口）。
- **L3 薄治理锁与单页诚实审计（`faf release` / `faf verify` / `faf audit`）**：绑定干净 Git `commit`/`tree` 与工具链哈希签发自包含信封 Bundle，严格区分 `ATTESTED` / `STALE` / `UNATTESTED` / `OPEN` 并联动追踪高阶定理的 `C-grounding` 接地新鲜度。

### 2. 工具权限物理隔离的 6 角色专职工作流（`agents/claude_agents.json`）
- **`faf-coordinator`**（仅持 `Agent`/`Task`/`Read`/`Glob`，无 `Bash`/`Write`/`Edit`）：顶层薄编排器，纯前台调度各阶段（含阶段二契约矛盾/实现缺陷回退）并在返工时按 `agentId` 复用执行会话；
- **`faf-modeler`**：按子系统划分密封模块，对照公开 `.h` 全集编写 `assurance/*.toml`、单源契约头 `*_contract.h` 与 `bridge_note`；
- **`faf-c-refactor`**：仅修改 `impl:` C/H 源码，执行 `FAF_PRIV` 封口与函数解耦并通过双版本 `faf equiv` 核验，物理禁止触碰契约；
- **`faf-cbmc-verifier`**：复用真实内核头与最小汇编 `c_shims`，按接口细粒度分片配置 `entries`/`unwindset` 并以全域 `nondet_faf_*` 编写驱动跑通 `cbmc.v1`，禁止弱化契约；
- **`faf-isabelle-prover`**：通过导出特征引理而非跨模块展开私有 `_def` 完成 `Isabelle2025-2` 密封证明；
- **`faf-auditor`**（仅持 `Read`/`Grep`/`Glob`/`Bash`，无 `Write`/`Edit`）：独立只读规约与变异充分性审计员，核查接口与对偶桩分支完备性、非原子窗口与错误码过约束，并在 `/tmp` 副本执行变异充分性核验，输出 `VERDICT: REJECT / PASS`。

### 3. 跨模型兼容测试与架构师分级把关
- **工具链兼容测试**：以无预设上下文的简明工程需求在真实存量代码上运行端到端集成测试，暴露头文件兼容、诊断表达或门禁缺口，在不引入项目特例耦合或词法启发式补丁的前提下下沉为编译器/证明内核不变量或角色物理权限约束。
- **架构师治理把关**：高频机械派生工作由自动化专职角色推进；`governed_sha256` 覆盖的公开契约语义、`bridge_note` 跨语系投影与单页 `faf audit` 放行由人类架构师复核把关。

---

## 三、端到端集成验证摘要（XVisor ARM64）

在 `CBMC 6.11.0` + `Isabelle2025-2` 环境下，使用简明工程指令在轻量编码模型 `deepseek-v4.1-flash`（全库零项目特定提示词耦合、零预设历史上下文）上对 XVisor ARM64 开展端到端集成测试：
- 相比单会话模式（1,165 万缓存 Token 触及轮数上限、漏测 3 个接口、省去对偶桩、将 26 个 `.thy` 压扁为 1 个模块）与未裁主会话工具的纯提示词模式（`0` 次委派），6 角色物理隔离架构稳定收敛为 **6 个密封模块**（含 26 个 `Isabelle2025-2` 理论、5 条内核审计通过的形式化义务 + 2 条位精确 C 义务，共 `attested=7`）；
- 完成 `struct vmm_mutex` 全四字段 `FAF_PRIV` 物理封口、52 处 `INIT_MUTEX` 兼容收敛与 23 个分区见证验证，并在零特权调用方视图下启用 `FAF_STUB_MUTEX_VERIFICATION=1` 完成上层 `core/vmm_cmdmgr.c` 全部 8 个接口（28 个分区见证，`unwind=40`）跨模块契约验证；
- 在契约验证与三轮独立变异充分性审查中捕获并受控修复了命令管理模块的 **3 处真实实现缺陷**（含 2 处异常参数空指针解引用及 1 处循环外尾段分支遗漏回调检查导致的过滤绕过；在向相关上游完成负责任披露前，公开文档隐去具体触发输入与行号细节），同时识别出互斥锁模块 `container_of` 先于判空的指针算术边界。

---

## 四、文档索引

1. [`docs/DESIGN_OVERVIEW.md`](docs/DESIGN_OVERVIEW.md) — 完整设计说明（六大问题分析、方案取舍、四层底座、分权核验工作流与 XVisor 实测详述）。
2. [`AGENTS.md`](AGENTS.md) & [`agents/claude_agents.json`](agents/claude_agents.json) — 6 角色工具隔离操作卡、跨模型兼容原则与子 Agent 配置。
3. [`docs/WORKFLOW.md`](docs/WORKFLOW.md) — 三层职责分工与存量代码渐进纳管四步法。
4. [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — 单源对偶 C 契约、`faf equiv`、`cbmc.v1` 与 `Isabelle2025-2` 管线细节。
5. [`docs/CONSTITUTION.md`](docs/CONSTITUTION.md) — 薄受控治理边界（`governed_sha256`）、自主派生层与正交证据层级。
6. [`docs/TRUST.md`](docs/TRUST.md) — 信任边界、机械保证范围与可信计算基。
7. [`docs/SCHEMA.md`](docs/SCHEMA.md) — `project.toml`、`modules.toml`、`obligations.toml` 字段规范。

---

## 五、常用命令

```bash
# 1. 静态检查清单、C/Isabelle2025-2 契约封口、跨语系桥接与断言规范（父目录含 faf-workspace.toml 时自动绑定仓库）
python3 -m faf check --project-root PROJECT --repo impl=/path/to/impl

# 2. 演进期执行新旧版本无状态差分等价检验（支持多 --entry 分片与 --unwindset 循环限界）
python3 -m faf equiv --project-root PROJECT --repo impl=/path/to/impl \
  --from-obligation OBL-ID --base HEAD --harness /tmp/equiv.c --entry equiv_slice_a --entry equiv_slice_b

# 3. 开发态运行验证（支持 --obligation <ID> [--entry <slice>] 单义务/单分片隔离调通与全量回归）
python3 -m faf run --project-root PROJECT --repo impl=/path/to/impl --adapter cbmc.v1 [--obligation OBL-ID] [--entry scen_a]
python3 -m faf run --project-root PROJECT --repo impl=/path/to/impl --adapter isabelle.v1 [--obligation OBL-ID] --isabelle-root /opt/Isabelle2025-2

# 4. 输出单页透明审计报告（传入 --bundle 核验 ATTESTED / STALE 与 C-grounding 联动状态）
python3 -m faf audit --project-root PROJECT --repo impl=/path/to/impl [--bundle /outside/release.json]

# 5. 度量工具链、签发与离线复核不可变信封 Bundle
python3 -m faf measure-cbmc --id cbmc-host --runtime-id linux-x86_64 --output /outside/cbmc.toml
python3 -m faf measure-isabelle --root /opt/Isabelle2025-2 --id isa-host --runtime-id linux-x86_64 --output /outside/isa.toml
python3 -m faf release --project-root PROJECT --repo impl=/path/to/impl \
  --trust /outside/cbmc.toml --trust /outside/isa.toml --artifacts /outside/artifacts --bundle /outside/release.json
python3 -m faf verify --bundle /outside/release.json --artifacts /outside/artifacts

# 6. 启动工具权限物理隔离的 6 角色多子 Agent 自动验证闭环（以 Claude Code 为例）
claude --agent faf-coordinator --agents /path/to/faf/agents/claude_agents.json -p "你的工程任务描述"
```
