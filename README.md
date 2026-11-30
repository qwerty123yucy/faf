# Formal Assurance Framework 8

FAF 8 用于支持含大量历史特例与跨模块侵入改动的系统软件（如 Hypervisor）在通用/轻量 AI Agent 协作下开展渐进式重构与形式化验证。框架通过做减法保持自身精简（仅 3 张 TOML 表与 2 类验证后端）：

1. **C 侧内建防侵入、纯 C 契约与契约桩同源**：提供 `src/faf/resources/faf_private.h` 依靠 C 编译器拦截模块外侵入式字段直写；支持无循环纯值头文件 `*_spec.h` 与可复用受控契约桩 `*_stub.h` 直接作为受治理模块契约（`contracts`），消除 C 验证驱动、跨模块桩与上层规格之间的多份转写缝隙。
2. **无状态重构等价脚手架（`faf equiv`）**：在重构脏代码期间临时对比 Git 基线提交与工作树的新旧 C 实现（自动隔离并重命名旧版外部函数与非静态全局变量，不污染结构体成员），保护未文档化的承重特例不丢失，合入后即丢弃，不在持久清单中累积历史版本债务。
3. **统一 `cbmc.v1` 覆盖叶子实现、跨模块组合与有限协议归纳 + 按需证明器兜底**：
   - 叶子/跨模块实现（`sources` 非空）：直接在真实 C 源码上验证对 `*_spec.h` 的前向模拟、防覆盖符号检查、全文件非桩断言可达性（`--cover assertion`）与故障变异检出，并支持上层 C 模块直接包含下层 `*_stub.h`；
   - 协议单步归纳（`sources = []`）：组合多个已封口的 `*_spec.h` 执行无循环单步归纳不变量验证，任意交错步数成立；
   - 无界归纳（`isabelle.v1`）：仅在确需任意长度链表/树归纳或弱内存推理时按需启用。
4. **诚实区分声明目标与实测凭证**：`faf audit` 明确区分 `UNATTESTED`（仅工作树静态检查）、`ATTESTED`（已通过 `--bundle` 核验真实工具链执行 receipt 且输入未过期）与 `STALE`，并显式披露 `contract_stubs`、`adhoc_stubs`、`shims`、`__CPROVER_assume` 与被关闭的检查项（`disable_checks`）。

## 文档索引

1. `AGENTS.md` — 面向通用/轻量 Agent 的四步标准操作卡与红线。
2. `docs/CONSTITUTION.md` — 受治理边界、证据层级与变更规则。
3. `docs/ARCHITECTURE.md` — C/Isabelle 双模契约封口、`faf equiv` 与验证管线。
4. `docs/TRUST.md` — 信任边界、可信计算基与外部运行环境要求。
5. `docs/SCHEMA.md` — `project.toml`、`modules.toml`、`obligations.toml` 字段说明。
6. `docs/WORKFLOW.md` — 脏代码渐进收口、重构等价检验与人工审查分工。

## 常用命令

```bash
# 1. 静态检查清单、C/Isabelle 契约封口与断言规范
python3 tools/faf.py check --project-root PROJECT --repo impl=/path/to/impl

# 2. 重构脏代码期间执行新旧版本差分等价检验（无状态，不改清单）
python3 tools/faf.py equiv --project-root PROJECT --repo impl=/path/to/impl \
  --from-obligation OBL-ID --base HEAD --harness scratch/equiv.c --entry check_equiv

# 3. 开发态运行验证（支持叶子 C 模拟与纯契约单步归纳）
python3 tools/faf.py run --project-root PROJECT --repo impl=/path/to/impl --adapter cbmc.v1

# 4. 输出单页透明审计报告（传入 --bundle 可核验 ATTESTED 状态）
python3 tools/faf.py audit --project-root PROJECT --repo impl=/path/to/impl [--bundle /outside/release.json]

# 5. 生成与离线复核不可变发布 Bundle
python3 tools/faf.py release --project-root PROJECT --repo impl=/path/to/impl \
  --trust /outside/cbmc.toml --artifacts /outside/artifacts --bundle /outside/release.json
python3 tools/faf.py verify --bundle /outside/release.json --artifacts /outside/artifacts
```
