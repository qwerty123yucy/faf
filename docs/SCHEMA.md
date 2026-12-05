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
  - `entry` 或 `entries`：单一驱动入口函数名 `entry = "verify_foo"`，或多场景切片入口列表 `entries = ["scen_a", "scen_b", ...]`（绑定 `contract_header` 后均属派生层；配置 `entries` 时，`cbmc.v1` 对每个入口独立执行 `--function <ep> --drop-unused-functions` 并行校验安全性，随后跨全部入口聚合核验非空洞性与全部 `witnesses` 可达性，消除大编译单元多场景串联引发的全局 SSA 爆炸；开发期可通过 `faf run --obligation <ID> --entry <scen_a>` 单片增量调通后再全量聚合）。
  - `contract_header`：可选，所属模块的受控契约头 `proof:contracts/...h`；绑定后驱动实现与 `unwind` 归入派生层，工具强制校验驱动执行了该契约头中的断言。
  - `sources`：可选，被测实现 `.c` 列表；设为空数组 `[]` 时作为纯契约单步归纳检查运行。
  - `includes`、`defines`、`unwind`、`unwindset`、`stubs`：头文件目录、编译宏（如启用下层对偶桩 `FAF_STUB_<DEP>=1`）、默认失败闭合循环展开界、可选按循环精准限界列表 `unwindset = ["<loop_id>:<bound>", ...]`（与 `unwind` 同属派生层，由 `--unwinding-assertions` 保证健全性；可通过 `cbmc --show-loops` 查看循环 ID，用于消除多层嵌套循环或常量上界外循环的乘积爆炸）与显式声明的外部桩函数名（若证明仓父目录存在 `faf-workspace.toml`，工具自动加载仓库路径绑定）。
  - `witnesses`：可选，必须独立可达的 `FAF_WITNESS("<id>", ...)` 结果分区标识列表。
  - `disable_checks`：可选，按需关闭 `bounds | pointer | signed-overflow | unsigned-overflow | div-by-zero`（默认全开，关闭项计入 `governed_sha256` 并在审计中披露）。
- `[obligations.isabelle]`（`tier = "formal-proof"`，面向 `Isabelle2025-2`）：
  - `session_root`、`session`、`theory`、`theorem` 及可选 `contract_predicate = "<ContractTheory>.<def>"`。同一证明仓内新增多个会话时，每个会话应使用各自独立的 `session_root` 子目录（含各自 `ROOT` 文件，避免 Isabelle 目录重复冲突）；子会话 `ROOT` 可直接继承本项目的父会话（`session Child = Parent +`），理论通过 `Parent.Contract_Theory` 导入且仍受 `modules.toml` 依赖与 `exports` 封口检查。
  - `grounding`：可选，支撑该高阶证明契约假设的底层 `bounded-c` 义务 ID 列表（`faf audit` 自动追踪其联动接地状态）。

## 4. `faf equiv` 无状态差分等价命令

用于重构或受控修补 `impl:` C 源码后验证相对 Git 基线（默认 `HEAD`）的语义保持：

```bash
faf equiv --project-root <proof_dir> --repo impl=<impl_dir> \
  --from-obligation <CBMC_OBL_ID> --base HEAD \
  --harness /tmp/equiv_driver.c \
  --unwind 4 --unwindset helper_loop.0:3 \
  --entry equiv_group_a --entry equiv_group_b
```

- `--from-obligation <ID>` 自动继承目标义务的 `--source`、`--include`、`--define`、`--unwind`、`--unwindset` 与 `--disable-check`（也可命令行单独覆盖）；工具自动将基线编译单元定义的外部函数与全局变量重命名为 `faf_old_<name>`（自动透传同模块新增 `FAF_PRIV_*` 拥有者宏）。
- `--entry <fn>` 与 `--unwindset <loop_id>:<bound>`：支持按函数族拆分多个入口切片运行，并对嵌套循环或常量上界循环按循环 ID 单独设界；每个入口均须同时实际调用至少一个 `faf_old_*` 与新版函数并包含可达断言（若有确认缺陷修复，放入显式 `intended_diff(...)` 分支并配双向 `FAF_WITNESS`）。
