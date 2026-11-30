# 架构

## 1. 三层职责切分（保持内核精简）

1. **代码侧防线（0 框架负担）**：使用 `src/faf/resources/faf_private.h` 的 `FAF_PRIV` 宏在普通 C 编译期阻断跨模块字段野写；使用纯值 C 头文件 `*_spec.h` 统一承载模块契约，避免跨语言二次转写。
2. **演进期无状态等价检查（`faf equiv`）**：从指定 Git 基线提取旧版 `.c`，通过 `cbmc --show-symbol-table` 自动识别并重命名旧版外部符号，在同一 CBMC 进程内对比新旧函数返回值、状态与外部调用轨迹，并运行 `--cover assertion` 防止空真等价。结果不写入持久清单。
3. **持久验证内核（`project.toml` / `modules.toml` / `obligations.toml`）**：仅记录当前系统的契约封口关系与验证证据，不保存历史演化链条。

## 2. 模块与契约封口（支持纯 C `.h` 与 Isabelle `.thy`）

- `contracts` 支持两类受治理契约文件：
  1. **纯 C 契约与契约桩头（`*_spec.h` / `*_stub.h`）**：静态禁止包含 `__CPROVER_assume`、`while`、`for`、`goto`，且禁止 `#include` 任何模块的 `private` 头文件或未声明依赖模块的头文件。`*_stub.h` 基于同模块 `*_spec.h` 实现 C 函数桩，供上层 C 模块验证直接复用，从而将模块契约语义向上传递。
  2. **Isabelle 契约理论（`*.thy`）**：静态禁止包含 `sorry`/`axiomatization`/`ML`，只允许导入 `Main`/`HOL` 及已声明依赖模块的 `contracts` 理论；消费方禁止展开依赖模块未导出的 `*_def` / `*.simps`。
- **本地头文件全归属闭包**：`proof:` 仓库内除 `proof:c_shims/` 硬件内联汇编垫片外，所有 `.h` 必须显式登记在 `modules.toml` 的 `contracts` 或 `private` 中；`cbmc.v1` 还会通过 `gcc -M` 对传递包含的全部头文件复核模块依赖与私有隔离。

## 3. 验证后端执行管线

### `cbmc.v1`
1. **静态断言检查与预处理闭包**：扫描 Harness 全部非桩函数，拦截 `assert(fn())` 内嵌调用写法（避免 glibc `assert` 宏拆分基本块干扰可达性检查）；收集 `gcc -M` 头文件闭包，区分受控契约头（`contract_headers`）与硬件垫片（`shim_headers`），禁止实现源码与契约头出现 `__CPROVER_assume`。
2. **双工作模式与桩溯源审计**：
   - **叶子/跨模块实现模式（`sources` 非空）**：校验入口真实调用了被测 `.c` 函数、拦截 Harness 重定义被测外部函数或全局变量（防 CBMC 同名符号静默覆盖）、要求所有外部桩函数在 `stubs` 登记，并根据符号定义位置自动归类为受控契约桩（`contract_stubs`）或局部手写桩（`adhoc_stubs`）；可选运行 `mutations` 故障变异必败门禁。
   - **纯规格单步归纳模式（`sources = []`）**：直接针对一个或多个 `*_spec.h` 验证状态机单步归纳不变量（`assume(inv(s)) => assert(inv(step(s, ev)))`），无循环单步函数在全状态空间内精确成立。
3. **可审计检查开关**：默认开启 `bounds`、`pointer`、`signed-overflow`、`unsigned-overflow`、`div-by-zero` 全部五项检查；若因合法无符号回绕配置了 `disable_checks`，会同步计入 `governed_sha256` 并在 `faf audit` 中显式列出。
4. **全文件非空真可达性检查**：运行 `cbmc --cover assertion --json-ui`，强制 Harness 内所有非桩函数的每条 `assert(...)` 均可达（消除辅助函数死分支假阳性与过严 `__CPROVER_assume`）。

### `isabelle.v1`
按需用于无界列表/树归纳或硬件弱内存模型：在 `quick_and_dirty=false`、`skip_proofs=false` 下完成会话构建，随后通过内核 ML 审计校验零 oracle、零局部非定义公理、`contract_predicate` $\alpha$-等价与 `Proofterm` 跨模块封口。

## 4. 审计凭证状态区分

`faf audit` 严格区分声明目标（`goal`）与实际证据状态：未传入已验证的 `--bundle` 时一律标记为 `UNATTESTED`；传入 `--bundle` 后逐项比对 receipt 覆盖的输入文件哈希，匹配标为 `ATTESTED`，文件改动后自动降级为 `STALE`。
