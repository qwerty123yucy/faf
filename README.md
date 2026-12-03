# Formal Assurance Framework (FAF) 9

FAF 面向含大量历史特例、跨模块结构体直写与底层并发耦合的系统级 C 软件（如 Hypervisor、内核子系统），支持在通用/轻量 AI Agent 协作下开展渐进式重构与形式化保证。框架将配置收敛为 3 张 TOML 清单（`project.toml`、`modules.toml`、`obligations.toml`）和 2 类合格验证后端（`cbmc.v1` 与固定面向 **`Isabelle2025-2`** 的 `isabelle.v1`）：

1. **C 侧编译期物理封口（`faf_private.h` / `FAF_PRIV`）**：零运行时开销，依靠普通 C 编译器拦截跨模块结构体字段直写，在建模前先收口外部侵入。
2. **演进期无状态差分等价（`faf equiv` + `intended_diff`）**：从 Git 基线提取旧版 `.c` 并自动重命名外部函数与非静态全局变量，在同一 CBMC 进程内核验新旧实现返回值、状态与副作用轨迹一致；有意缺陷修复收敛在显式 `intended_diff(...)` 分支供人工审阅，合入即弃，不向持久清单累积历史包袱。
3. **裸机洁净单源 C 契约、对偶超近似桩与分区可达性见证（`faf_contract.h` + `cbmc.v1`）**：
   - `faf_contract.h` 在 `__CPROVER__` / `FAF_FREESTANDING` 下不引入宿主标准库头文件，可直接与内核裸机头文件组合编译；
   - 同一份无循环 `*_contract.h` 同时承载纯值规格谓词、被测实现断言（`FAF_CHECK`）、不相交结果分区见证（`FAF_WITNESS`）以及 `#ifdef FAF_STUB_<MODULE>` 下的 Assume-Guarantee 对偶调用桩（断言调用方前置条件 + 非确定性覆写输出 + `FAF_ASSUME` 后置关系），消除 `spec/stub` 双文件失步与确定性简化桩造成的欠近似漏检；
   - `cc -M` / `cc -E` / `cc -fsyntax-only` 前置管线机械核验传递头文件封口、宏展开零循环与零自桩、指针/整数严格类型匹配；单趟 `--cover assertion` 同时完成全文件非空洞可达性与结果分区完备性检验；
   - `sources = []` 纯规格模式直接组合 `*_contract.h` 验证初始基例与单步归纳不变量，覆盖任意有限步并发/事件交错。
4. **面向 `Isabelle2025-2` 的内核定理审计与显式跨语系桥接（`isabelle.v1`）**：
   - 固定绑定 `Isabelle2025-2`，默认支持 `HOL` / `HOL-*`（如 `HOL-Library.Word` 定宽机器字）及显式受治理外部会话（如 `AutoCorres2`），同次运行/发布内多条义务自动共享隔离会话堆缓存；
   - 通过 `Isabelle2025-2` 内核 `Theory.defs_of`、剥离 `OFCLASS` 前提后的 `Typedef`/`sort` 保守公理判据、`Logic.unvarify_global` + `Term.aconv` 以及模块边界作用域的 `Proofterm` 证明图遍历，机械验证零 oracle、零非定义公理、契约谓词 $\alpha$-等价与跨模块定义封口；
   - 同模块双语契约与跨模块 `grounding` 对称强制声明 `bridge_note`，并在审计中联动追踪底层 C 变更引发的高阶过期状态。
5. **薄人工治理面、单页诚实审计与工具隔离多子 Agent 协作（`governed_sha256`、`faf audit` & `agents/claude_agents.json`）**：
   - 锚定契约头的义务将 `unwind` 与过程式驱动样板下放至 Agent 自主派生层，人工治理锁仅覆盖意图、契约、跨语系桥接、前置假设、桩清单、硬件 Shim、编译宏与 `disable_checks`；
   - 提供权限物理隔离的 6 角色子 Agent 配置（`agents/claude_agents.json`），分离薄编排器、建模、C 重构、CBMC 验证、Isabelle 证明与只读红队审计，避免轻量模型在单会话内出现上下文稀释与自我妥协。

## 文档索引

1. `docs/DESIGN_OVERVIEW.md` — 面向公开阅读的整体架构设计、问题域分析、多子 Agent 拓扑与实测白皮书。
2. `AGENTS.md` & `agents/claude_agents.json` — 面向通用/轻量 Agent 的工具隔离协作拓扑与机械红线。
3. `docs/CONSTITUTION.md` — 薄治理边界、派生实现层与正交证据层级。
4. `docs/ARCHITECTURE.md` — 单源对偶 C 契约、`faf equiv`、`cbmc.v1` 与 `Isabelle2025-2` 管线。
5. `docs/TRUST.md` — 信任边界、可信计算基与外部运行环境要求。
6. `docs/SCHEMA.md` — `project.toml`、`modules.toml`、`obligations.toml` 字段规范。
7. `docs/WORKFLOW.md` — 存量脏代码渐进收口、差分等价检验与多角色人机分工。

## 常用命令

```bash
# 1. 静态检查清单、C/Isabelle2025-2 契约封口、跨语言桥接与断言规范
python3 -m faf check --project-root PROJECT --repo impl=/path/to/impl

# 2. 重构脏代码期间执行新旧版本差分等价检验（无状态，不改持久清单）
python3 -m faf equiv --project-root PROJECT --repo impl=/path/to/impl \
  --from-obligation OBL-ID --base HEAD --harness scratch/equiv.c --entry check_equiv

# 3. 开发态运行验证（支持叶子 C 模拟、跨模块对偶桩组合、纯规格单步归纳与 Isabelle2025-2）
python3 -m faf run --project-root PROJECT --repo impl=/path/to/impl --adapter cbmc.v1
python3 -m faf run --project-root PROJECT --repo impl=/path/to/impl --adapter isabelle.v1 --isabelle-root /opt/Isabelle2025-2

# 4. 输出单页透明审计报告（传入 --bundle 可核验 ATTESTED 与 C-grounding 状态）
python3 -m faf audit --project-root PROJECT --repo impl=/path/to/impl [--bundle /outside/release.json]

# 5. 度量工具链、签发与离线复核不可变发布 Bundle
python3 -m faf measure-cbmc --id cbmc-host --runtime-id linux-x86_64 --output /outside/cbmc.toml
python3 -m faf measure-isabelle --root /opt/Isabelle2025-2 --id isa-host --runtime-id linux-x86_64 --output /outside/isa.toml
python3 -m faf release --project-root PROJECT --repo impl=/path/to/impl \
  --trust /outside/cbmc.toml --trust /outside/isa.toml --artifacts /outside/artifacts --bundle /outside/release.json
python3 -m faf verify --bundle /outside/release.json --artifacts /outside/artifacts

# 6. 使用工具权限物理隔离的多子 Agent 拓扑运行自动化验证（以 Claude Code 为例）
claude --agent faf-coordinator --agents /path/to/faf/agents/claude_agents.json -p "你的任务描述"
```
