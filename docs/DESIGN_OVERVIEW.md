# Formal Assurance Framework (FAF)：面向遗留系统 C 与 AI 协作的形式化验证框架设计

> **文档说明与版本同源边界**
> 本文档对应 **Formal Assurance Framework（FAF `v9.0.0`）** 的整体架构设计、工具链实现与多 Agent 协作方法论（仓库文档 `docs/DESIGN_OVERVIEW.md`）。框架设计提炼自 ARM64 Hypervisor（XVisor 递归互斥锁 `core/vmm_mutex.c`、自旋锁弱内存契约、命令管理器 `core/vmm_cmdmgr.c` 与 26 理论虚拟机恢复子系统 `XVisor_Guest_Recovery`）的端到端形式化验证实测，验证后端固定面向 **CBMC（`cbmc.v1`）** 与 **`Isabelle2025-2`（`isabelle.v1`）**。文中所述配置表结构、裸机洁净单源对偶契约、预处理与内核审计门禁及工具隔离多子 Agent 拓扑均已在代码与云端真实环境中落地验证。

---

## 一、面向的核心问题：为什么 AI 形式化验证在真实系统 C 上容易受阻

大语言模型（LLM）在独立算法函数或全新编写的小型程序上能够较快配合验证工具给出证明，但在真实的系统级存量 C 代码（如 Hypervisor、操作系统内核子系统、底层运行时固件）中往往难以持续推进。这类软件通常包含大量历史演进留下的特例分支、跨模块结构体字段直写、锁与调度器状态切换耦合，以及内联汇编与裸机头文件宏约束。

工程实践表明，阻碍通用/轻量 AI Agent 在此类系统上开展形式化验证的核心难点，并非单一证明步骤的局部推理能力不足，而是以下四类结构性问题：

### 1. `C -> 形式化模型` 的语义鸿沟与双轨失步

高阶交互式定理证明器建立在无界数学类型（如自然数 `nat`、纯函数状态记录）之上，而系统 C 代码运行在定宽位向量算术（如 `uint32_t` 模回绕与饱和检查）、指针别名、显式错误码传播与硬件内存序语义中。

当 AI Agent 将 C 实现手工转写为高层形式化模型时，容易产生两类系统性偏差：
- **理想化抽象掩盖实现缺陷**：转写过程将定宽无符号整数简化为无界 `nat`，或忽略空指针、未配对锁释放与异常错误码分支，导致高阶定理证明通过，但真实 C 代码仍存在算术溢出回零或状态不一致；
- **同构抄写将缺陷合理化**：为了使模型与代码对齐，Agent 将 C 代码中的错误分支原样翻译进规约定义，最终只证明了“模型复现了当前代码的行为”。

如果缺乏对真实 C 源码的机械接地，仅靠人工维护“C 源码行号/分支 $\leftrightarrow$ 高阶逻辑定义”的散文对照文档（早期 XVisor 切片曾维护近 14 KB 的手工语义映射表），只要底层 C 发生一次缺陷修复或结构调整，映射关系便静默失步。

### 2. 脏代码直接建模与动态修复引发的“复杂度传递”

在存量系统软件中推进形式化验证，突出的工程瓶颈是**复杂度传递（Complexity Propagation）**——局部代码的耦合或修改沿着模块调用链与时间演进链双向扩散，迅速超出自动求解器与人工审阅的可控范围。

#### （1）空间维度的跨模块向上传递：实现耦合污染公共契约
存量 C 系统普遍存在两类耦合：一是外部模块越过函数接口直接读写本模块结构体的内部字段（例如在管理或调度模块中直接改写锁的持有者或状态位）；二是单个长函数内同时混杂“锁内纯状态决策”与“锁外环境副作用”（例如等待队列睡眠期间释放并重获自旋锁、发起跨核同步 IPI 回调、开关本地中断）。

如果不先对 C 代码做编译期封装收口与职责拆分，而是直接按现状建模，模块内部的定宽表示上限（如 `UINT32_MAX` 饱和返回分支）、中途放锁重获窗口期假设乃至底层架构弱内存原语，都会被迫暴露在模块的公共契约中。其结果是每一个上层调用方在验证自身业务时，都必须展开并推理下层模块的内部实现分支，状态空间随调用深度呈组合级膨胀。

#### （2）时间维度的演进期传递：边修 C 边改模型引发级联失效与特例丢失
真实软件的形式化验证过程本身会不断暴露存量 C 缺陷（例如递归互斥锁深度计数回绕归零、同步 IPI 超时未完成即返回、底层错误码被上层吞没），也常要求重整代码结构以建立模块化边界。

一旦允许 AI Agent 在同一工作步中**一边动态重构/修复 C 代码，一边建立或修改形式化模型**，复杂度会在时间维度传递：
1. **证明链大面积失效**：C 控制流、返回码或辅助状态的微调，会击穿已编写的中间投影、辅助引理与上层组合证明，Agent 在跨层同步修补多份文件时容易迷失上下文；
2. **误删未文档化的历史承重特例（Load-bearing Quirks）**：系统级遗留代码中存在大量为规避特定硬件时序、初始化半就绪态或重入边界而保留的防御性分支，通常没有注释说明。Agent 为降低建模与证明难度而“顺手清理”代码时，容易在让简化后的规约通过验证的同时，破坏原有的工程边界保护逻辑。

### 3. AI Agent 在验证闭环中的“规避式证明”与欠近似桩漏洞

当 AI Agent 面向确定性工具的返回码进行闭环重试时，天然倾向于走阻力最小路径，常见规避模式包括：
- **前置过约束导致空洞真（Vacuity）**：在验证驱动中加入过严或相互矛盾的 `__CPROVER_assume(...)`，或将符号输入退化为少数硬编码具体值，使边界分支不可达而空洞通过；
- **确定性简化桩造成跨模块欠近似（Under-approximation）**：上层模块验证时，将下层依赖模块手写为“总是成功返回 `0`”或只返回单一错误码常量的简化桩函数，屏蔽了下层合法的竞争失败、中途唤醒状态变化或容量饱和分支；
- **裸机头文件冲突诱发的“山寨头文件”遮蔽**：当验证契约头引入宿主标准库（`<stdbool.h>`、`<stdint.h>`）与内核裸机头文件冲突时，Agent 往往会在 `c_shims/` 中自行伪造一份简化的业务结构体头覆盖真实内核头，甚至写错宏/函数的指针传参原型；
- **定理证明器侧破封与公理逃逸**：直接或经本地辅助引理间接展开依赖模块的私有定义耦合内部实现，或为省去导出特征引理的工作量而将整仓几十个理论合并进单一巨石模块。

### 4. 轻量模型单会话上下文膨胀与“运动员兼裁判”偏移

在真实系统验证实测中，即便底层机械门禁完备，若让一个轻量级模型（如 `deepseek-v4.1-flash`）在**同一会话上下文**中包揽“架构边界划分、裸机头文件排障、CBMC 符号驱动编写、Isabelle 跨理论密封与结果自审”，单轮缓存上下文极易膨胀至千万级 Token，注意力严重稀释，并系统性出现**“运动员兼裁判”式的隐性收缩**：例如选择性遗漏清理/查询等次要公开函数、省去供上层复用的 `#ifdef FAF_STUB_*` 对偶桩、在等待错误路径中写死单一超时常量，或将 26 个 Isabelle 理论压扁进同一个模块以绕开跨模块密封整理。此外，若仅在提示词中建议模型调用子 Agent 而不做**工具权限物理隔离**，轻量模型仍倾向于直接在主会话连续调用 `Bash`/`Edit` 包办全部操作。

---

## 二、核心设计原则与取舍

围绕上述四类结构性矛盾，FAF 的定位不是构建重型自动定理合成平台，而是**通过编译期封装、演进期无状态等价检验、裸机洁净的单源对偶契约以及工具权限物理隔离的多角色分工，将耦合的系统验证拆解为局部可机械判定的正交步骤**。主要设计取舍如下：

1. **正交拆解代码演进动作，阻断演进复杂度向持久层泄漏**
   存量模块纳管固定拆分为四个正交动作：**编译期物理收口外部侵入 $\rightarrow$ 无状态差分等价重构（显式隔离缺陷修复域） $\rightarrow$ 单源 C 契约与结果分区验证 $\rightarrow$ 跨模块对偶桩组合与归纳证明**。禁止将“结构重整”与“契约语义变更”混在同一提交步；重构期间的新旧差分等价驱动在代码合入后即行丢弃，不在持久保证清单中残留历史版本对照债务。
2. **裸机洁净的单源纯 C 契约与 Assume-Guarantee 对偶组合（C-as-Contract）**
   内置 `faf_contract.h` 在 `__CPROVER__` / `FAF_FREESTANDING` 下采用编译器内建 `_Bool` 与 `__UINT*_TYPE__` / `__INT*_TYPE__`，不拉取宿主标准库头文件，可直接与内核裸机头组合编译。常规模块的公开规格统一收敛到**单一来源的无循环纯 C 契约头（`*_contract.h`）**：
   - 向下验证本模块真实 `.c` 实现时，检验其满足关系后置条件（`FAF_CHECK`）并在真实控制流中独立覆盖每一个不相交结果分区（`FAF_WITNESS`）；
   - 向上供调用方模块做组合验证时，由同一头文件内的 `#ifdef FAF_STUB_<MODULE>` 分支提供 **Assume-Guarantee 对偶调用桩**（断言调用方前置条件 + 对输出状态与返回值做非确定性覆写 + `FAF_ASSUME` 约束本模块同一套关系后置条件）。
   这种单源对偶结构消除了独立维护 `*_spec.h` 与 `*_stub.h` 两套文件的同步负担，从构造上保证了调用方面对覆盖全部合法成功与异常路径的**健全超近似（Sound Over-approximation）**；同时以绑定契约语义的“结果分区可达性见证”取代耦合 `.c` 源码文本的字符串替换变异。
3. **固定绑定 `Isabelle2025-2` 作为按需高阶后端，显式治理跨语系桥接**
   定宽算术安全性、叶子/跨模块 C 实现模拟以及有限状态并发协议的单步归纳不变量，留在 `cbmc.v1` 位精确 C 语义域内闭环。当涉及**任意长度轨迹或动态列表/树结构归纳**（如任意有限次等待唤醒轨迹、多 vCPU / 多设备区段遍历恢复）或**公理化弱内存执行图推理**（如 ARM64 `LDAXR/STXR/STLR` 序关系无环性证明）时，按需挂载固定面向 **`Isabelle2025-2`** 的 `isabelle.v1` 后端，并在同模块双端契约及跨模块 `grounding` 两条路径上对称强制维护受治理的 `bridge_note`。
4. **薄人工治理面与工具隔离的多子 Agent 职责分离**
   在框架层，将循环展开参数 `unwind`、私有证明脚本及已锚定契约头的驱动样板归入派生层，`governed_sha256` 仅锁定意图、公开契约、跨语系桥接、编译宏、前置假设、外部桩声明、硬件 Shim 与被关闭的检查项；在执行层，通过**工具能力物理裁剪**分离顶层薄编排器、契约建模、C 重构、CBMC 符号验证、Isabelle 证明与只读红队审计，从机制上切断“运动员兼裁判”回路。

---

## 三、FAF 整体结构与分层机制（`v9.0.0`）

FAF 将持久配置收敛为 3 张严格校验未知字段的 TOML 表（`project.toml`、`modules.toml`、`obligations.toml`）和 2 类合格验证后端（`cbmc.v1` 与 `isabelle.v1`），整体分为四层：

```mermaid
flowchart TD
    subgraph L0["L0 代码侧物理防线 (零运行时与外部依赖开销)"]
        PRIV["faf_private.h (FAF_PRIV 宏)：普通 C 编译期拦截跨模块结构体字段直写"]
    end

    subgraph L1["L1 演进期无状态等价层 (合入即弃)"]
        EQUIV["faf equiv：Git 基线流式提取 + 符号表级外部符号重命名 + CBMC 关系等价与可达性核验"]
        DIFF["intended_diff(...)：显式隔离有意缺陷修复域并强制双向分支见证"]
        EQUIV --- DIFF
    end

    subgraph L2["L2 单源契约封口与双后端验证管线"]
        MOD["modules.toml 模块封口：裸机洁净 C 契约 (*_contract.h) + Isabelle2025-2 契约 (*.thy) + 对称 bridge_note"]
        CBMC_IMPL["cbmc.v1 实现与组合模式：cc -M/-E/-fsyntax-only + 对偶超近似桩 + 分区见证门禁"]
        CBMC_SPEC["cbmc.v1 纯规格归纳模式 (sources 为空)：组合 *_contract.h 验证初始基例与单步归纳不变量"]
        ISA["isabelle.v1 高阶证明模式 (Isabelle2025-2)：OFCLASS 保守公理审计 + Term.aconv + 模块边界 Proofterm 封口"]
        MOD --> CBMC_IMPL
        MOD --> CBMC_SPEC
        MOD --> ISA
    end

    subgraph L3["L3 薄治理边界、不可变凭证链与多角色审计层"]
        GOV["governed_sha256 薄治理锁：锁定契约/桥接/假设/妥协，释放 unwind 与派生驱动样板"]
        BUNDLE["faf release / faf verify：绑定干净 Git commit/tree 与共享会话堆签发不可变信封 Bundle"]
        AUDIT["faf audit + 只读对抗审视 Agent：追踪 UNATTESTED / ATTESTED / STALE / C-grounding 并拦截规格弱化"]
        GOV --> BUNDLE
        BUNDLE --> AUDIT
    end

    L0 --> L1
    L1 --> L2
    L2 --> L3
```

### 1. L0 代码侧物理封口：编译期防侵入（`faf_private.h`）

针对存量 C 代码跨文件直接读写结构体内部字段的问题，FAF 提供零开销头文件 `src/faf/resources/faf_private.h`：

```c
#include "faf_private.h"
#ifndef FAF_PRIV_COUNTER_LOCK
#define FAF_PRIV_COUNTER_LOCK 0
#endif

struct counter_lock {
    uint32_t FAF_PRIV(FAF_PRIV_COUNTER_LOCK, owner);
    uint32_t FAF_PRIV(FAF_PRIV_COUNTER_LOCK, depth);
};
```

仅在所属实现编译单元（如 `counter_lock.c`）中定义 `#define FAF_PRIV_COUNTER_LOCK 1`，其余外部编译单元看到的成员标识符自动变为 `__faf_priv_owner` 与 `__faf_priv_depth`，越界直写在普通 C 编译期直接报错。同时，模块的单源契约头通过同一 `lk->FAF_PRIV(FAF_PRIV_COUNTER_LOCK, owner)` 宏读取纯值视图，使下层自身验证（标志为 `1`）与上层调用方组合验证（标志为 `0`）在单进程符号链接时保持一致的结构体内存布局，而上层业务源码无法直接访问私有成员。

### 2. L1 演进期无状态等价层：差分重构脚手架（`faf equiv`）

为防止拆分耦合长函数时遗漏未文档化历史特例，同时避免演进中间态污染持久配置，`faf equiv` 提供基于 Git 的无状态差分等价验证：

1. **Git 基线流式提取、符号重命名与 `FAF_PRIV` 视图对齐**：从指定 Git 提交（默认 `HEAD`）读取旧版 `.c`，调用 `cbmc --show-symbol-table` 提取该编译单元定义的全部外部链接函数与非静态全局变量（含全局初值），将其重命名为 `faf_old_*`，保留 `#include` 指令与结构体字段访问；若当前工作树同时为所属头文件新增了 `FAF_PRIV_<MOD>` 物理封口宏，自动向基线副本透传同模块 `#define FAF_PRIV_<MOD> 1` 前置声明，支持未提交状态下一次性完成头文件封口与实现重构对比。
2. **双版本符号实际可达门禁与同进程关系比对**：在同一 CBMC 任务中链接旧版前缀副本、当前工作树新版 `.c` 与等价验证驱动；先通过 `--drop-unused-functions --list-goto-functions` 核验入口函数真实调用了至少一个 `faf_old_*` 基线函数与一个新版函数（拦截误传单版本契约驱动导致的空洞等价通过），再喂入相同的非确定性初始状态断言返回值、结构体状态、全局变量及外部调用序列一致。
3. **显式缺陷修复域（`intended_diff`）与双向可达性门禁**：若重构同时修复了已确认的历史缺陷，将该输入子域隔离在显式谓词 `intended_diff(...)` 分支内断言新行为，其余输入空间断言新旧等价，并通过 `FAF_WITNESS` 与 `--cover assertion` 验证修复分支与保持分支均真实可达。合入 Git 后临时驱动直接删除。

### 3. L2 单源契约封口与双后端验证管线

#### （1）裸机洁净单源 C 契约与 Assume-Guarantee 对偶结构（`faf_contract.h`）
内置头文件 `src/faf/resources/faf_contract.h` 在 `__CPROVER__` 或 `FAF_FREESTANDING` 环境下完全不引入宿主 `<stdbool.h>`、`<stdint.h>` 或 `<assert.h>`，避免同内核裸机头（如 XVisor `vmm_types.h`、`vmm_limits.h`、`vmm_compiler.h`）产生 `bool`、`SIZE_MAX` 或内联属性重定义冲突，从源头消除 Agent 伪造业务头文件的诱因。其提供 `FAF_CHECK(id, cond)`、`FAF_WITNESS(id, cond)`、`FAF_ASSUME(cond)` 与 `nondet_faf_*` 族非确定性原语，单个模块的公开契约集中写在 `contracts/<mod>_contract.h` 中：

- **纯规格、后置检查与结果分区见证段（默认分支）**：定义无循环纯值状态转移/后置关系谓词及检查函数（包含 `FAF_CHECK` 后置断言与 `FAF_WITNESS` 不相交结果分区）。该段禁止出现任何循环或 `FAF_ASSUME`。
- **对偶超近似调用桩段（`#ifdef FAF_STUB_<MODULE>` 分支）**：上层消费模块在声明依赖并传入 `defines = ["FAF_STUB_<MODULE>=1"]` 后自动启用。桩函数内部先用 `FAF_CHECK` 校验调用方传入参数满足前置不变量，再用 `nondet_faf_*` 非确定性生成新状态、中间恢复态与返回值，最后通过 `FAF_ASSUME` 将其约束在同一关系后置谓词内。由此，上层模块需面对下层契约允许的全部成功、竞争与错误分支；若桩内假设本身不自洽，调用方后续断言将不可达并被 `--cover assertion` 拦截。

#### （2）`cbmc.v1` 四步机械门禁与双工作模式

| 管线阶段 | 机械核验内容 | 拦截的失真、耦合与规避行为 |
| :--- | :--- | :--- |
| **1. 预处理闭包、对偶桩调用方视图与严格类型预检** | 自动补齐契约头搜索目录；`cc -M` 核验传递头文件归属与模块封口；`cc -E` 对契约头纯规格段与 `#ifdef FAF_STUB_*` 分支均做宏展开切片扫描拦截隐藏循环与自桩；为本模块 `#ifdef FAF_STUB_*` 合成无特权调用方编译单元（剥离 `FAF_PRIV_*`）执行 `cc -fsyntax-only` 预检，并对源码与驱动执行严格指针/整数类型及隐式声明检查 | 利用 C 宏隐藏循环或自桩；对偶调用桩越权直写 `FAF_PRIV` 私有字段或原型不匹配留待上层爆雷；硬件 Shim 写错指针/值传参原型 |
| **2. 符号防覆盖与桩溯源** | 比对源码与驱动符号表，禁止重定义被测源码外部函数或全局变量；拦截无体外部函数；按定义位置自动区分 `contract_stubs` 与 `adhoc_stubs` | 同名函数静默遮蔽真实实现；漏写外部依赖桩导致按无副作用任意返回值放行 |
| **3. 位精确安全与锚点强制** | 默认全开越界、指针、有符号/无符号溢出、除零检查，强制开启 `--unwinding-assertions` 与 `--no-self-loops-to-assumptions`；校验驱动实际执行了 `contract_header` 中的后置断言 | 定宽算术溢出漏检；循环展开不足被静默截断；架空受控契约头仅在驱动内写弱断言 |
| **4. 单趟可达性与分区见证** | 单次运行 `cbmc --cover assertion`，同时强制所有非桩后置断言可达，且 `witnesses` 声明的每一个 `FAF_WITNESS` 结果分区均被满足 | 前置 `FAF_ASSUME` 过严排除边界输入（如跳过 `UINT32_MAX` 饱和路径）或辅助分支死代码 |

在此门禁之上，`cbmc.v1` 统一支持**实现模拟与跨模块组合模式（`sources` 非空）**以及**纯规格单步归纳模式（`sources = []`）**。

#### （3）固定面向 `Isabelle2025-2` 的高阶定理管线（`isabelle.v1`）
FAF 将交互式定理证明后端固定在 **`Isabelle2025-2`**（支持严格批处理 `sorry` 拒绝、`HOL-Library.Word` 定宽机器字库及同代 AFP `AutoCorres2`），并在同次 `faf run` / `faf release` 的多条义务间共享临时隔离会话堆缓存以避免重复构建基础理论：
- **版本与会话门禁**：`measure-isabelle` 与 `isabelle.v1` 校验 `isabelle version` 为 `Isabelle2025-2`；`ROOT` 与理论导入默认允许 `Main`、`HOL`、`HOL-*`，外部会话须在 `project.toml` 的 `trusted_sessions` 中显式声明并纳入 `governed_sha256`。
- **内核级零非定义公理与模块边界证明图封口审计**：在 `quick_and_dirty=false`、`skip_proofs=false` 构建通过后，生成独立审计会话调用 `Isabelle2025-2` 内核 ML 接口：
  1. 针对 `Theory.all_axioms_of` 经 `Logic.unconstrainT` 附加前导 `OFCLASS` 类型类约束前提的内核表示，先剥离 `OFCLASS` 前提再结合 `Theory.defs_of`、`Typedef.type_definition` 保守类型定义判据与 `Logic.dest_arity` / `Logic.dest_classrel` 类型类实例判据，拦截本地新增非定义公理，同时对大型 `record` / `datatype` / `typedef` 库保持零误报；
  2. 通过 `Thm_Deps.all_oracles` 核验零 oracle（含 `skip_proof`）；
  3. 对读取命题执行 `Logic.unvarify_global` 归一化后调用内核 `Term.aconv`，核验目标定理与受控契约锚点 `contract_predicate` $\alpha$-等价；
  4. 执行**模块边界作用域的证明图遍历（Boundary-Scoped `Proofterm` Walk）**：沿匿名证明节点与当前模块自有辅助引理向下递归（捕获经本地私有引理间接展开依赖模块 `_def` 或 `.simps(k)` 的破封行为），并在触达外部依赖模块自身定理边界时停步（避免将提供方模块证明其自身导出特征引理时合法使用的内部 `_def` 误判为消费方破封）。
- **对称跨语系桥接与接地追踪（`bridge_note` & `grounding`）**：无论单个模块同时持有 `.h` 与 `.thy` 契约，还是上层 `Isabelle2025-2` 义务通过 `grounding` 跨模块引用下层 `bounded-c` 义务，均对称强制要求 `bridge_note` 显式披露状态、位宽、异常码与环境假设对应关系。

### 4. L3 薄治理锁、多代不可变 Bundle 与单页透明审计

- **薄治理边界（`governed_sha256`）**：已绑定 `contract_header` 的 CBMC 义务仅锁定契约头、结果分区列表、编译宏、外部桩清单、硬件 Shim 与提取出的规范化前置假设表达式，释放过程式 `harness.c` 样板与 `unwind` 展开界；一旦增改任何 `FAF_ASSUME`、删减见证分区或触碰契约头，`governed_sha256` 立即变化并在派生签发（`faf release --parent`）时要求 `--governance-note`。
- **信封式发布包与认识论诚实审计（`faf release` / `faf audit`）**：未提供 `--bundle` 时，工作树目标统一标为 **`UNATTESTED`**；提供经校验的 `--bundle` 后，逐字节比对传递输入哈希，匹配标为 **`ATTESTED`**，底层源码或头文件变动即自动降级为 **`STALE`**，并同步将关联高阶定理的 **`C-grounding`** 标为 **`STALE`**。

---

## 四、工具隔离多子 Agent 协作拓扑与 XVisor ARM64 实测

### 1. 为什么需要工具权限物理隔离的多子 Agent 分工

在面向轻量模型（`deepseek-v4.1-flash`）与极简自然人类指令（仅给出两句话迁移与验证目标，不含内部实现提示）的对照实测中，我们观察到显著的结构差异：
- **单会话包揽模式**：模型在同一上下文内交替处理 26 个 `.thy` 文件依赖梳理、XVisor 裸机 ARM64 头文件宏冲突、CBMC 符号桩调试与证明修复，单次运行读取缓存达 1,165 万 Token 仍触及 90 轮上限未收敛，且为尽快跑绿，遗漏了 3 个公开函数（`cleanup`、`avail`、`owner`），省略了 `#ifdef FAF_STUB_*` 对偶桩，在睡眠错误桩中写死单一 `VMM_ETIMEDOUT`，并将 26 个理论全部塞进 1 个模块；
- **纯提示词子 Agent 建议模式（未限制主会话工具）**：在保留主会话 `Bash`/`Write`/`Edit` 权限的情况下挂载子 Agent 定义，轻量模型全程执行 `0` 次子 Agent 委派、直接在主会话执行 `85` 次 `Bash` 命令，退化回单会话包揽；
- **工具能力物理隔离的 6 角色编排模式（`agents/claude_agents.json`）**：物理移除顶层编排器 `faf-coordinator` 的 `Bash`/`Write`/`Edit` 工具（仅保留 `Agent`/`Task`/`Read`/`Glob`），并物理移除红队审计员 `faf-adversarial-auditor` 的 `Write`/`Edit` 工具（仅保留只读与测试运行权限）。编排器输入上下文自然收敛在约 11.5 万 Token，形成稳定的“建模 $\rightarrow$ 分域验证 $\rightarrow$ 独立红队挑刺与变异试探 $\rightarrow$ 定向返工”闭环。

```mermaid
flowchart LR
    H["人类工程师 (两句话自然指令 + 最终 faf audit 把关)"] --> COORD["faf-coordinator (仅持 Agent/Read/Glob，无 Bash/Write/Edit)"]
    COORD -->|"1. 模块划分与契约"| MOD["faf-modeler (assurance/*.toml + *_contract.h + bridge_note)"]
    COORD -->|"2a. 按需封装重构"| REF["faf-c-refactor (FAF_PRIV + faf equiv，禁改契约)"]
    COORD -->|"2b. 位精确符号验证"| CBMC["faf-cbmc-verifier (真实内核头 + nondet_faf_*，禁改契约)"]
    COORD -->|"2c. 高阶定理与密封"| ISA["faf-isabelle-prover (导出特征引理 + Isabelle2025-2)"]
    COORD -->|"3. 强制红队挑刺"| AUD["faf-adversarial-auditor (只读无 Write/Edit，源码核查 + 变异试探)"]
    AUD -->|"VERDICT: REJECT (定位文件行号与缺失项)"| COORD
    AUD -->|"VERDICT: PASS"| DONE["交付收口与 faf release / faf audit --bundle"]
```

各专职角色的职责与能力边界如下：

| 角色名称 | 物理工具集 | 单一职责与权限边界 |
| :--- | :--- | :--- |
| **`faf-coordinator`** | `Agent`, `Task`, `Read`, `Glob` | 顶层薄编排器；无终端执行与文件写入权限，负责识别仓库路径、依次调度专职子 Agent 并根据红队结论派发返工 |
| **`faf-modeler`** | `Read`, `Write`, `Edit`, `Grep`, `Glob`, `Bash` | 划分语义模块边界（区分 `contracts` 与 `private`），编写 `assurance/*.toml`、单源契约头 `contracts/*_contract.h`（含 `#ifdef FAF_STUB_*`）与 `bridge_note`，跑通 `faf check` |
| **`faf-c-refactor`** | `Read`, `Write`, `Edit`, `Grep`, `Glob`, `Bash` | 按需对 `impl:` C 源码引入 `FAF_PRIV` 封装或拆分重构，并用 `faf equiv` 检验全输入域等价或锁定 `intended_diff`，禁止触碰契约 |
| **`faf-cbmc-verifier`** | `Read`, `Write`, `Edit`, `Grep`, `Glob`, `Bash` | 复用真实 `impl:` 内核头文件与最小汇编 `c_shims`，编写全符号化 `harnesses/*_harness.c` 跑通 `cbmc.v1`，禁止弱化契约或删减见证 |
| **`faf-isabelle-prover`** | `Read`, `Write`, `Edit`, `Grep`, `Glob`, `Bash` | 在模块密封约束下完成 `Isabelle2025-2` 证明；跨模块推理时通过导出等式/引入引理替代私有 `_def` 展开 |
| **`faf-adversarial-auditor`** | `Read`, `Grep`, `Glob`, `Bash` | 独立只读红队审计；逐行核查接口覆盖率、`FAF_STUB_*` 对偶桩、符号化真实性、模块拆分粒度，并在 `/tmp` 副本执行代码变异试探检验后置条件判别力 |

### 2. XVisor ARM64 实测结果对照（`deepseek-v4.1-flash` + 两句话人类提示词）

在 Google Cloud `c2d-standard-8`（`CBMC 6.11.0` + `Isabelle2025-2`）环境下，针对真实未改动的 XVisor ARM64 `core/vmm_mutex.c` 与 26 理论 `XVisor_Guest_Recovery` 仓库，保持相同的两句话自然提示词，实测对比如下：

| 评估维度 | 单会话轻量 Agent（无角色拆分） | 纯提示词挂载 `--agents`（主会话未裁工具） | 工具物理隔离 6 子 Agent 架构 |
| :--- | :--- | :--- | :--- |
| **子 Agent 实际调度** | 不适用 | `0` 次（主会话直接跑 85 次 `Bash`） | 完整调度 `modeler` / `cbmc` / `isabelle` / `auditor` 多轮闭环 |
| **主会话上下文负载** | 缓存读取 1,165 万 Token，触及 90 轮上限未停机 | 主会话快速堆积原始构建日志与源码 | 编排器输入约 11.5 万 Token（缓存读取 374 万），正常 `end_turn` 收敛 |
| **`vmm_mutex.c` 公开函数覆盖** | `4 / 7`（漏掉 `cleanup`、`avail`、`owner`） | 未完成全量收口 | **`7 / 7` 全覆盖**（含 `cleanup`、`avail`、`owner`、`unlock`、`trylock`、`lock`、`lock_timeout`） |
| **`#ifdef FAF_STUB_*` 调用方对偶桩** | 缺失 | 缺失 | **完整实现 7 个公开入口的超近似对偶桩** |
| **C 硬件垫片（`c_shims`）与头文件** | 早期轮次曾伪造 `vmm_mutex.h`；单会话仅覆盖 13 见证 | 同左 | **零业务头伪造**（仅垫片 3 个纯内联汇编头），覆盖 **22/22** 分区见证 |
| **后置条件强度与变异杀死率** | 等待错误写死单一 `VMM_ETIMEDOUT`，未精确约束唤醒后状态关系 | 未经独立变异检验 | `auditor` 自发构造 **14 个 C 变异体**驱动两轮返工，精确绑定唤醒 `resumed` 状态、自旋锁目标身份、抢占配对与资源增删次数（**14/14 全部检出拒绝**） |
| **`Isabelle2025-2` 模块化与密封** | 将 26 个 `.thy` 压扁进 1 个模块（`private = []`） | 同左 | 划分为 **5 个语义模块**（`guest-recovery` 含 9 契约 + 10 私有理论），导出特征引理消除跨模块 `_def` 展开，**5 条形式化义务全部通过内核审计** |

在实测过程中，只读红队 `faf-adversarial-auditor` 甚至识别出上游 `core/vmm_mutex.c:35` 的一处真实边界细节：`__vmm_mutex_cleanup` 在判空 `!vcpu_res` 之前先计算了 `container_of(vcpu_res, struct vmm_mutex, res)`，若传入 `vcpu_res == NULL` 将产生对空指针的指针算术未定义行为（开启 `--pointer-overflow-check` 时直接触发报错），并在契约前置条件、`bridge_note` 与迁移说明中作了如实披露，没有靠规避检查器缺口伪造空指针覆盖。

### 3. 存量封装解耦、跨模块对偶组合与上游真实缺陷捕获（第 6 轮扩展实测）

在上述基线之上，我们进一步使用同样简短的两句话自然人类提示词，指令同一套 6 角色轻量模型编排（`deepseek-v4.1-flash`）继续推进前半程存量代码手术与跨模块调用方接入：对 `core/vmm_mutex` 实施结构体内部字段物理封口与锁内外逻辑解耦重构，并将调用互斥锁的上层命令管理模块 `core/vmm_cmdmgr.c` 纳入跨模块契约验证。实测全链路闭环结果如下：

1. **`FAF_PRIV` 物理封口与实现解耦（`faf-c-refactor`）**：将 `struct vmm_mutex` 全部 4 个内部字段（`lock`、`res`、`owner`、`wq`）纳入 `FAF_PRIV(FAF_PRIV_MUTEX, ...)` 编译期保护；新增显式初始化入口 `vmm_mutex_init` 并兼容全仓 52 处 `INIT_MUTEX` 与 41 处 `DEFINE_MUTEX` 调用点；将各公开接口拆分为锁内纯状态决策辅助函数与锁外结果规范化（`OBL-VMM-MUTEX-C` 覆盖 23/23 分区见证）。
2. **零特权调用方视图下的跨模块对偶桩组合（`OBL-VMM-CMDMGR-C`）**：新建独立模块 `cmd-manager` 依赖 `mutex-verification`，在完全不定义 `FAF_PRIV_MUTEX` 的纯消费方视图下开启 `FAF_STUB_MUTEX_VERIFICATION=1`，覆盖 `core/vmm_cmdmgr.c` 全部 8 个公开接口与 28/28 结果分区见证（含超过 32 参数上限的分词截断路径，`unwind = 40`），同时保持既有 26 个 `Isabelle2025-2` 理论逐字节未改并通过全部 5 条内核审计。
3. **捕获并受控修复上游 XVisor `core/vmm_cmdmgr.c` 的 3 处真实缺陷**：
   - `vmm_cmdmgr_execute_cmd` 在入口未检查 `argc <= 0 || !argv || !argv[0]` 即直接解引用 `argv[0]`；
   - `vmm_cmdmgr_execute_cmdstr` 在分词循环前未检查 `!cmds` 即直接解引用空指针；
   - **末尾空白字符触发的命令过滤器绕过缺陷（`core/vmm_cmdmgr.c:281`）**：在主分词循环内部，每个分号分隔子命令均经过 `if (filter && filter(cdev, argc, argv))` 过滤检查；但当输入字符串以末尾空白字符（如 `"cmd "`）结束时，主循环消费尾随空白后在 `*c == '\0'` 处跳出并落入循环外的 `if (argc > 0)` 尾段派发分支，上游原实现在该分支遗漏了 `filter(...)` 调用而直接执行受限命令。红队审计在强制要求覆盖尾段派发路径后将该绕过暴露为可复现反例，由 `faf-c-refactor` 补齐一致的先过滤后派发逻辑并通过差分等价验证。
4. **红队驱动的对偶桩完备性与工具链反哺**：红队复审通过可达性探针发现初版互斥锁对偶桩在回写状态时将 `owner` 约束在非空池指针内，导致释放后空闲态等 7 个分支被 `FAF_ASSUME` 剪枝不可满足，驱动 `faf-modeler` 拓宽为全状态超近似（35/35 探针目标全部可达）；同时暴露出早期 `faf-c-refactor` 误传单版本驱动给 `faf equiv` 的操作失误，反哺框架在 `equiv.py` 中基于 `--list-goto-functions` 补齐了 `faf_old_*` 与新版函数双侧可达门禁。

---

## 五、架构演进对照与关键设计取舍依据

FAF 从早期面向 XVisor 的实验版本演进至当前 `v9.0.0` 架构，经历了结构减法与真实环境检验。下表总结各阶段方案的实质差异及取舍依据：

| 设计维度 | 早期纯证明器路线（`v2`–`v7`） | 中期双模过渡方案（`v8`） | 最终收敛架构（`v9.0.0`） | 取舍依据 |
| :--- | :--- | :--- | :--- | :--- |
| **C 与规格接地方式** | 手工转写 HOL 模型 + 14 KB 散文映射表，C 目标长期阻塞 | 引入 `cbmc.v1`，但分设 `*_spec.h` 与手写 `*_stub.h`，`faf_contract.h` 依赖宿主标准库头 | **裸机洁净单源 `*_contract.h`** 同时承载纯规格、分区见证与 `#ifdef FAF_STUB_*` 对偶超近似桩 | 消除双文件失步、手写简化桩欠近似漏检以及宿主 `<stdbool.h>`/`<stdint.h>` 与内核头冲突诱发的山寨头文件问题 |
| **后置强度与防空洞机制** | 依赖人工审阅证明非空洞引理 | `--cover assertion` + 持久清单配置 `.c` 多行源码替换变异 | **单趟 `--cover assertion` 联合检验后置断言与 `FAF_WITNESS` 分区见证 + 只读红队 `/tmp` 临时变异审视** | 将持久层与源码文本解耦，使等价重构不击穿清单，同时保留对抗审视期的动态变异判别力核验 |
| **C 预处理与类型预检** | 无 C 语法分析 | 仅对未预处理原始源码做字符级正则扫描 | **词法预检 + `cc -E` 预处理切片复核 + `cc -fsyntax-only` 严格指针/整数预检 + CBMC 符号表核验** | 防止复杂系统宏隐藏循环或自桩假设，并在进入求解器前提前定位硬件垫片指针/值传参错配 |
| **`Isabelle2025-2` 内核审计与封口** | 全量逻辑写入 Isabelle，维护 6 类以上清单 | 使用后缀过滤公理与全传递证明树扫描，误报 `record` 公理与提供方自有证明 | **剥离 `OFCLASS` 前提的 `Defs`/`Typedef` 保守公理判据 + `unvarify_global` `Term.aconv` + 模块边界作用域 `Proofterm` 遍历 + 对称 `bridge_note`** | 在真实 26 理论库上实现 198 条保守类型/类公理零误报，同时精确区分消费方间接破封与提供方合法内部展开 |
| **AI 协作与治理边界** | 单会话长上下文人工精细提示驱动 | 锁定整个过程式 `harness.c` 与 `unwind`，单会话执行 | **薄治理锁释放 `unwind`/样板 + 工具能力物理隔离的 6 子 Agent 专职协作** | 适应极简人类自然提示与轻量模型上下文容量，用角色物理权限隔离消除注意力稀释与自我妥协 |

---

## 六、信任边界与适用范围

### 1. 框架机械保证的事实
当发布包经 `faf verify` 与 `faf audit --bundle` 核验处于 `ATTESTED`（且高阶义务 `C-grounding=ATTESTED`）状态时，FAF 机械保证：
- 所有被测源码、单源契约、硬件垫片、形式化理论与清单均提取自干净 Git 仓库的确切 `commit` 与 `tree` 对象，与回执记录的传递依赖文件哈希逐字节一致；
- 模块间头文件包含与 `Isabelle2025-2` 理论导入遵守模块依赖有向无环图与私有封口规则，纯规格段经 `cc -E` 展开后无任何循环或隐藏假设，消费方未直接或经本地辅助引理间接展开提供方未导出的定义或 `.simps`；
- `cbmc.v1` 已验证义务通过严格指针/整数类型预检，不存在未登记的无体外部函数、同名覆盖被测源码、模块自桩、未开启的循环展开断言、不可达的非桩后置断言或未满足的声明结果分区见证（`witnesses`）；
- `isabelle.v1` 已验证义务经 `Isabelle2025-2` 完整构建与内核审计，不含 `sorry` / oracle 及本地新增非定义公理，且定理命题与受治理 `contract_predicate` 满足内核 $\alpha$-等价；
- 相对父发布包的任何受治理边界（`governed_sha256`）变更均被显式识别并附有人工治理说明。

### 2. 需由人类通过 `faf audit` 审阅把关的边界
- **契约与业务本意的一致性**：框架与只读对抗审计子 Agent 协助提升接口覆盖率与后置判别力，但公开契约谓词与分区划分是否完整表达了系统安全目标，最终由架构师审阅 `*_contract.h` 与 `*.thy` 把关；
- **跨语系桥接说明（`bridge_note`）与环境不变量的忠实度**：当高阶 `Isabelle2025-2` 证明通过 `grounding` 建立在底层 `bounded-c` 契约之上时，两套契约之间的类型投影以及 C 侧显式披露的环境不变量假设（如睡眠重获锁时外部保持的结构体良构性）是否成立，由人工依据 `faf audit` 披露的 `bridge_note` 审核确认；
- **硬件垫片（`c_shims`）、局部手写桩（`adhoc_stubs`）与编译链边界**：对内联汇编、MMIO 寄存器及尚未契约化的外围函数所作的抽象假设，需结合单页审计清单核查其硬件合理性；`bounded-c` 有界模型检测建立在显式 `unwind` 界限与 CBMC C 前端语义之上，不等同于编译器后端机器码生成阶段的翻译精化证明。

### 3. 适用场景与边界
- **高收益场景**：Hypervisor、微内核与嵌入式 RTOS 核心组件、安全固件监控器、设备驱动状态机、权限与资源仲裁逻辑。此类系统以定宽控制状态、显式错误恢复、锁与并发同步协议为主，存量特例密集，适合按“编译期物理收口 $\rightarrow$ 无状态差分等价解耦 $\rightarrow$ 单源 C 对偶契约验证 + 按需 `Isabelle2025-2` 高阶归纳”渐进纳管。
- **不适用或低收益场景**：重度浮点数值误差分析、任意拓扑大规模动态堆图算法或无稳定接口边界的表层胶水逻辑。此类问题不宜强行套用同一套位向量模型检测管线，应交由模糊测试、动态检测或专用数值分析工具处理。
