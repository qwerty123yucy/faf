# 配置 Schema

所有 TOML 配置文件均要求 `schema_version = 1`，未知字段一律报错。

## 1. `assurance/project.toml`

声明项目标识、目标架构 Profile 与逻辑仓库槽位（不含本地路径与运行资源参数）：

```toml
schema_version = 1
id = "PROJECT-ID"
modules = "assurance/modules.toml"         # 可选，默认此路径
obligations = "assurance/obligations.toml" # 可选，默认此路径

[profile]
id = "PROFILE-ARM64"
arch = "arm64" # arm64 | arm32 | riscv64 | x86_64 | generic
source = "proof:requirements/PROFILE.md"

[[repositories]]
id = "proof"
role = "proof"

[[repositories]]
id = "impl"
role = "implementation" # proof | implementation | support
revision = "0123456789abcdef0123456789abcdef01234567" # 可选固定 commit
```

## 2. `assurance/modules.toml`

声明架构模块、受治理的公开契约（支持纯 C `*.h` 与 Isabelle `*.thy`）、Isabelle 导出引理及模块私有文件（支持 `*.thy`、`*.h`、`*.c` 及通配符）：

```toml
schema_version = 1

[[modules]]
id = "mutex"
contracts = [
  "proof:contracts/mutex_spec.h",
  "proof:formal/mutex/Mutex_Contract.thy",
]
exports = ["Mutex_Contract.available_mutex_lock_acquires_depth_one"]
private = ["proof:formal/mutex/impl/*.thy"]
dependencies = ["spinlock"]
```

## 3. `assurance/obligations.toml`

声明受治理意图（`intents`）与验证义务（`obligations`）：

- `tier`：`bounded-c` 或 `formal-proof`。
- `status`（目标声明）：`verified`、`refuted` 或 `open`。
  - `open` 须填写 `blocker`（`authority | model | implementation | adapter | tool | resources`）与 `reason`。
  - `refuted` 须填写 `reason`。
- `[obligations.cbmc]`（`tier = "bounded-c"`）：
  - `harness`：`proof:.../*.c` 验证驱动路径。
  - `entry`：驱动入口函数名（内部 `assert(...)` 不得直接嵌套函数调用）。
  - `sources`：可选，被测实现 `.c` 列表；省略或设为空数组 `[]` 时作为纯契约/协议单步归纳检查运行。
  - `includes`、`defines`、`unwind`、`stubs`：编译参数、循环展开界与显式声明的外部桩函数名。
  - `disable_checks`：可选，允许按需关闭 `bounds | pointer | signed-overflow | unsigned-overflow | div-by-zero`（默认全开，关闭项会在 `faf audit` 中高亮披露）。
  - `[[obligations.cbmc.mutations]]`：可选故障变异门禁（`id`、`target`、`replace`、`with`）。
- `[obligations.isabelle]`（`tier = "formal-proof"`）：包含 `session_root`、`session`、`theory`、`theorem` 及可选 `contract_predicate = "<ContractTheory>.<def>"`。
