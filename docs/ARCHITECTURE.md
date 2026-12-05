# 架构

## 1. 四层职责切分

1. **代码侧物理封口（零框架运行时负担）**：使用 `src/faf/resources/faf_private.h` 的 `FAF_PRIV` 宏在普通 C 编译期拦截跨模块字段直写。
2. **演进期无状态等价检查（`faf equiv`）**：从指定 Git 基线提取旧版 `.c`（自动透传工作树新增的同模块 `FAF_PRIV_*` 拥有者宏），通过 `cbmc --show-symbol-table` 识别并重命名旧版外部函数与非静态全局变量，先通过 `--list-goto-functions` 核验驱动入口真实调用了 `faf_old_*` 基线函数与新版函数（拦截单版本空洞驱动），再在同一 CBMC 进程内对比新旧函数返回值、状态与外部调用轨迹并运行 `--cover assertion` 检验可达性。结果不写入持久清单。
3. **单源模块化契约与双后端验证（`cbmc.v1` + `isabelle.v1`）**：以裸机洁净的单源纯 C 契约头 `*_contract.h` 统一承载规格谓词、实现检查、结果分区见证与 Assume-Guarantee 对偶调用桩；按需挂载面向 `Isabelle2025-2` 的高阶定理证明并显式记录跨语系桥接。
4. **薄治理锁与单页透明审计（`governed_sha256` + `faf audit`）**：分离人工语义把关面与 Agent 自主派生层，通过不可变信封 Bundle 追踪 `ATTESTED`、`STALE`、`UNATTESTED` 与 `C-grounding` 状态。

## 2. 模块封口与单源对偶契约

- `contracts` 支持两类受治理契约文件：
  1. **单源纯 C 契约头（`*_contract.h`）**：
     - 裸机头文件洁净性：内置 `faf_contract.h` 在 `__CPROVER__`（或 `FAF_FREESTANDING`）下不拉取宿主 `<stdbool.h>`、`<stdint.h>` 或 `<assert.h>`，直接采用编译器内建 `_Bool` 与 `__UINT*_TYPE__` / `__INT*_TYPE__`，避免同内核/Hypervisor 裸机头文件发生宏或类型重定义冲突；
     - 纯规格与检查段（默认编译分支）：定义无循环纯值函数、`FAF_CHECK` 后置断言与 `FAF_WITNESS` 不相交结果分区见证，禁止包含 `__CPROVER_assume` / `FAF_ASSUME`；
     - 对偶调用桩段（`#ifdef FAF_STUB_<MODULE>` 分支）：供上层消费模块在声明依赖并开启对应宏后复用，通过 `FAF_CHECK` 检查调用方前置条件、通过 `nondet_faf_*` 覆写修改域、通过 `FAF_ASSUME` 约束关系后置条件，形成健全超近似；
     - `cbmc.v1` 自动将 `contract_header` 所在目录加入头文件搜索路径，对纯规格段与 `#ifdef FAF_STUB_*` 分支均执行 `cc -E` 预处理切片扫描（机械拦截宏内隐藏的 `while`/`for`/`do`/`goto` 循环及模块自桩逃逸），并在叶子模块验证时为每个 `#ifdef FAF_STUB_*` 合成无特权调用方编译单元（剥离 `FAF_PRIV_*`）执行 `cc -fsyntax-only` 编译预检，提前拦截对偶桩越权访问私有字段或原型不匹配。
  2. **`Isabelle2025-2` 契约理论（`*.thy`）**：静态拦截 `sorry`/`axiomatization`/`ML`，默认允许导入 `Main`/`HOL`/`HOL-*`（如 `HOL-Library.Word`）及 `project.toml` 显式声明的 `trusted_sessions`（如 `AutoCorres2`）；消费方禁止直接或间接展开依赖模块未在 `exports` 导出的定义或 `.simps`。
- **双语桥接对称约束**：模块同时声明 `.h` 与 `.thy` 契约，或高阶 `formal-proof` 义务通过 `grounding` 跨模块引用 `bounded-c` 义务时，均须填写 `bridge_note` 说明状态、位宽与返回码对应关系。

## 3. 验证后端执行管线

### `cbmc.v1`
1. **预处理闭包、契约展开复核与前置类型检查**：通过 `cc -M` 收集全部传递头文件并复核模块依赖封口；通过 `cc -E` 验证契约头展开后无循环且无自桩假设；运行 `cc -fsyntax-only`（开启 `-Werror=int-conversion`、`-Werror=incompatible-pointer-types` 及被测 `.c` 上的 `-Werror=implicit-function-declaration`）快速捕获硬件垫片或桩原型的指针/整数错配；拦截被测 `.c` 中的假设与带副作用的非纯嵌套调用（自动放行无副作用纯观测 `static` 辅助函数）。
2. **符号防覆盖与桩溯源审计**：禁止 Harness 重定义被测 `.c` 外部符号，禁止未声明的无体外部函数，并按符号定义位置将外部桩自动划分为受控契约桩（`contract_stubs`）与局部手写桩（`adhoc_stubs`）。
3. **多入口并行分片、按循环精准限界与位精确检查**：支持 `entries = [...]` 多场景入口分片（每片独立 `--function <ep> --drop-unused-functions --sat-solver cadical --slice-formula`，开发期支持 `faf run --obligation <ID> --entry <ep>` 单片增量调优与单义务隔离检查）及 `unwindset` 按循环精准设界；默认全开 `bounds`、`pointer`、`signed-overflow`、`unsigned-overflow`、`div-by-zero` 及 `--unwinding-assertions`、`--no-self-loops-to-assumptions`，强制执行 `contract_header` 后置断言。
4. **非空洞可达性与结果分区见证聚合门禁（`--cover assertion`）**：跨全部分片聚合检验非桩后置断言可达性以及 `witnesses` 中声明的每一个 `FAF_WITNESS` 结果分区可达性。

### `isabelle.v1`（固定面向 `Isabelle2025-2`）
校验工具链版本为 `Isabelle2025-2`，支持同仓多独立 `session_root` 子会话及父子会话 `ROOT` 继承（自动校验无环继承并传递 `-d` 会话目录）；在 `quick_and_dirty=false`、`skip_proofs=false` 下按 `(session_root, session)` 分组单次构建与单趟批量内核 ML 审计（开发态 `faf run` 复用项目级增量会话堆缓存，`faf release` 使用全新隔离目录）：
1. 剥离 `Logic.unconstrainT` 生成的前导 `OFCLASS` 前提后，结合 `Theory.defs_of`、`Typedef.type_definition`（覆盖 `typedef`、`record`、`datatype`）与纯类型类规则校验零本地新增非定义公理；
2. 通过 `Thm_Deps.all_oracles` 校验零 oracle；
3. 通过 `Logic.unvarify_global` 归一化与内核 `Term.aconv` / $\beta\eta$ 规约校验目标定理与零参或全称量化带参 `contract_predicate` 等价（拒绝常量特化）；
4. 沿跨会话与模块边界作用域遍历 `Thm_Deps` 与内核 `Proofterm` 证明图（递归穿透匿名证明节点与本模块内部辅助引理，在外部依赖模块导出定理处停步，并剥离会话前缀与多事实下标），精确拦截跨模块直接或间接展开未导出定义的行为。
