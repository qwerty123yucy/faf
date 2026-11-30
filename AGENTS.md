# FAF 8 Agent 操作卡（面向通用 / 轻量 Agent）

每次开始工作先运行 `faf audit --project-root <PROOF> --repo <ID>=<PATH>` 查看当前模块契约、未验缺口与受控边界。遇到报错时优先按报错末尾 `[fix: ...]` 提示逐项修正，不要猜测绕过。

## 1. 四步标准流程（严禁把“重构结构”与“改语义/证契约”混在一步）

1. **物理收口外部侵入（改 C 结构体）**：用 `src/faf/resources/faf_private.h` 中的 `FAF_PRIV(ALLOW_FLAG, field)` 保护模块内部字段，顺着编译器报错把外部文件直接读写字段的代码收口为本模块的显式函数。
2. **小步重构并锁死特例（跑 `faf equiv`）**：拆分脏函数（锁内纯状态计算、锁外副作用执行）后，必须运行 `faf equiv --from-obligation <ID> --harness <eq.c> --entry <fn>` 对比 `HEAD` 与当前工作树。除人工批准的显式 `intended_diff(...)` 缺陷修复域外，禁止改变旧代码在任何特例分支上的返回值、状态与外部调用序列。
3. **纯 C 契约、契约桩与叶子模拟（跑 `faf check` + `faf run`）**：
   - 将模块的公开契约写成无循环、无 `__CPROVER_assume` 的纯值头文件 `contracts/<mod>_spec.h`，必要时配套提供基于 `*_spec.h` 的可复用受控契约桩 `contracts/<mod>_stub.h`，一并登记到 `modules.toml` 的 `contracts`；
   - 在 `harnesses/<mod>_harness.c` 中 `#include "<mod>_spec.h"`（上层 C 模块消费下层模块时 `#include "<dep>_stub.h"`），对真实 C 源码执行前向模拟验证与故障变异检出（`sources = ["impl:..."]`）。
4. **上层组合**：
   - 跨模块 C 实现验证：直接包含下层已验模块的 `*_stub.h`（`faf audit` 自动区分 `contract_stubs` 与局部 `adhoc_stubs`）；
   - 有限状态机与多核并发交错：用 `cbmc.v1`（`sources = []`）组合各依赖模块的 `*_spec.h` 执行单步归纳不变量检查（`__CPROVER_assume(inv(s)); s' = step(s, ev); assert(inv(s'));`）；
   - 无界列表/树归纳或硬件弱内存模型：按需使用 `isabelle.v1`（`formal-proof`）。

## 2. 硬性红线（工具自动拦截）

- **职责分离（未经授权不改契约与门禁）**：`intents`、`contracts`（`*_spec.h` / `*_stub.h` / `*.thy`）、`c_shims`、`disable_checks` 与 `mutations` 由任务制定人或审阅人锁定在 `governed_sha256` 中；执行 Agent 不得自行弱化契约或挑选凑数变异。
- **禁止跨模块破封与无主头文件**：禁止 `#include` 或 `imports` 其他模块的 `private` 文件；`proof:` 仓库内所有 `.h` 必须归属 `modules.toml`（`contracts` 或 `private`）或位于硬件汇编垫片目录 `proof:c_shims/`；Isabelle 证明禁止展开依赖模块未导出的 `*_def` / `*.simps`。
- **禁止覆盖被测实现与 `assert(...)` 内嵌函数调用**：Harness 严禁重定义被测 `.c` 的外部函数或全局变量；所有非桩函数内必须先写 `rc = fn(...); assert(rc == 0);`，严禁直接写 `assert(fn(...) == 0);`，且每条非桩 `assert` 均须通过 `--cover assertion` 可达性门禁。
- **禁止隐性逃逸**：被测实现源码与纯 C 契约头严禁包含 `__CPROVER_assume`；Isabelle 理论严禁包含 `sorry`、`oops`、`admit`、`axiomatization`、`oracle` 或 `ML`。做不到的部分如实设为 `status = "open"` 并写明 `blocker` 与 `reason`。
