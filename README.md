# Formal Assurance Framework 7

FAF 7 将获准意图、已提交源码、内核证据和不可变 release frontier 绑定在一起。它刻意保持为
一个小型编排框架：没有旧 schema、任意 shell evidence、通用 assurance graph、
model-fidelity registry 或隐藏兼容层。

7.1 系列移除了对 Bubblewrap 的依赖，在外部接受的 runtime identity 下直接执行固定的
Isabelle adapter。FAF 仍构造进程环境、施加资源限制、复核物化仓库和 toolchain，并审计定理
anchor；文件系统、网络和硬资源隔离现在明确属于外部 runtime 边界。这次 trust-policy 和
receipt 变更要求从 FAF 7.0 开始新的 initial frontier。

`7.1.1` 使声明的 job timeout 成为实际进程 wall-clock limit，拒绝空的 trust-policy identity，
并拒绝覆盖已有的测量策略。`7.1.2` 将面向人的框架指导统一为中文；命令、schema 标识、
adapter 和 evidence 语义保持不变。

## 首先阅读

1. `docs/CONSTITUTION.md` — 权威、自由度、结果和 target 含义。
2. `docs/WORKFLOW.md` — agent 工作流和不由机器强制的建模指南。
3. `docs/TRUST.md` — 精确保证和 trusted computing base。
4. `docs/ARCHITECTURE.md` — 封闭的执行与验证路径。
5. `docs/SCHEMA.md` — manifest 字段。
6. `docs/DEVELOPMENT.md` — 非证据 working-tree 验证的克制设计。
7. `docs/REPOSITORY_BINDINGS.md` — 可插拔源码绑定和证明复用的延后提案。

`examples/golden` 是源码 fixture；使用前应复制到一个新的 Git 仓库。

## 命令

```bash
python3 tools/assurance.py check --project-root PROJECT
python3 tools/assurance.py develop --project-root PROJECT \
  --trust /outside/project/isabelle.toml --logs /outside/project/development-logs
python3 tools/assurance.py measure-isabelle \
  --root /path/to/Isabelle --id local-isabelle \
  --runtime-id reviewed-host-runtime --output /outside/project/isabelle.toml
python3 tools/assurance.py execute --project-root PROJECT \
  --trust /outside/project/isabelle.toml \
  --artifacts /outside/project/artifacts --bundle /outside/project/release.json
python3 tools/assurance.py verify \
  --bundle /outside/project/release.json --artifacts /outside/project/artifacts
```

Trust policy、contract、receipt、log 和 bundle 均应保存在 proof source repository 之外。

## Release 能力

`isabelle.v1` 在接受的 runtime policy 下启用完整证明进行构建。一个受信任的生成子 session
会在排除 candidate ML 后读取内核定理元数据。release test 覆盖有效定理、已经建立形式化定理
但仍 blocked 的 C claim，以及拒绝隐藏在定理依赖后的 oracle。

FAF 7.1 没有 C semantics/refinement adapter。对于 C-target 工作，它会绑定 implementation
commit，但不声称 Isabelle model 等同于 C program。这样的 claim 保持 `blocked`；忠实的 C
建模和就近解释属于审查义务，不能由一个不可强制的 registry checkbox 代替。
