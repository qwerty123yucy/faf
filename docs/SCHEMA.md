# 配置 Schema

所有 TOML 配置文件均要求 `schema_version = 1`，未知字段一律报错。

## 1. `assurance/project.toml`

声明项目标识、目标架构 Profile、可选受治理外部 `Isabelle2025-2` 会话与逻辑仓库槽位：

```toml
schema_version = 1
id = "PROJECT-ID"
trusted_sessions = []                      # 可选，例如 ["AutoCorres2"]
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

声明架构模块、单源纯 C 契约（`*.h`）与 `Isabelle2025-2` 契约（`*.thy`）、导出引理、模块私有文件及双语桥接说明：

```toml
schema_version = 1

[[modules]]
id = "lock"
contracts = [
  "proof:contracts/lock_contract.h",
  "proof:formal/Lock_Contract.thy",
]
exports = [
  "Lock_Contract.acquire_establishes_owner",
  "Lock_Contract.final_release_clears_owner",
]
private = []
dependencies = []
bridge_note = "同时包含 .h 与 .thy 契约时必填，说明 C 状态/返回码到 Isabelle2025-2 的投影关系。"
```

## 3. `assurance/obligations.toml`

声明受治理意图（`intents`）与验证义务（`obligations`）：

- `tier`：`bounded-c` 或 `formal-proof`。
- `status`（目标声明）：`verified`、`refuted` 或 `open`。
  - `open` 须填写 `blocker`（`authority | model | implementation | adapter | tool | resources`）与 `reason`。
  - `refuted` 须填写 `reason`。
- `[obligations.cbmc]`（`tier = "bounded-c"`）：
  - `harness`：`proof:.../*.c` 验证驱动路径。
  - `entry`：驱动入口函数名。
  - `contract_header`：可选，所属模块的受控契约头 `proof:contracts/...h`；绑定后驱动实现与 `unwind` 归入派生层，工具强制校验驱动执行了该契约头中的断言。
  - `sources`：可选，被测实现 `.c` 列表；设为空数组 `[]` 时作为纯契约单步归纳检查运行。
  - `includes`、`defines`、`unwind`、`stubs`：头文件目录、编译宏（如启用下层对偶桩 `FAF_STUB_<DEP>=1`）、失败闭合循环展开界与显式声明的外部桩函数名。
  - `witnesses`：可选，必须独立可达的 `FAF_WITNESS("<id>", ...)` 结果分区标识列表。
  - `disable_checks`：可选，按需关闭 `bounds | pointer | signed-overflow | unsigned-overflow | div-by-zero`（默认全开，关闭项计入 `governed_sha256` 并在审计中披露）。
- `[obligations.isabelle]`（`tier = "formal-proof"`，面向 `Isabelle2025-2`）：
  - `session_root`、`session`、`theory`、`theorem` 及可选 `contract_predicate = "<ContractTheory>.<def>"`。
  - `grounding`：可选，支撑该高阶证明契约假设的底层 `bounded-c` 义务 ID 列表（`faf audit` 自动追踪其联动接地状态）。
