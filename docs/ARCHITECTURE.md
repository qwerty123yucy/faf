# 架构

FAF 7 使用五类 source manifest：baseline、requirements、modules、claims 和 typed jobs。
生成的 contract、receipt、log 和 bundle 保存在 proof repository 之外。框架没有 legacy
reader、generic entity graph、user-defined executor、model registry 或 workflow state machine。

命令路径刻意保持线性：

1. 从 bootstrap baseline 捕获干净 repository 的 commit 和 tree；
2. 物化确切 Git blob，不应用 archive attribute，也不引入 ambient file；
3. 只从这个 immutable candidate 解析并验证项目；
4. 将 active semantic closure 冻结为 canonical contract；
5. 独立重建并验证 serialized contract；
6. 在外部接受的 runtime 下执行 built-in adapter；
7. 验证 typed receipt 和直接 release transition；
8. 输出 immutable bundle，交由外部 acceptance。

独立的 `develop` 命令读取当前 working tree，复用 source check、proof build 和 theorem-anchor
audit，但不进入 release 路径。它不输出 contract、receipt、bundle 或 accepted outcome；可选
log 也不是 evidence。

Source loader 提供 authoring diagnostic。Pure contract validator 不信任它的结论，而是从
serialized object 重建 active requirement lineage、governed projection、module、claim、job、
anchor 和 trust-policy hash 并再次验证。这是有意保留的 semantic duplication；其他层保持
procedural。

Isabelle adapter 在 proofs enabled 的情况下构建，并保存临时 session heap。它优先依据执行
进程的 CPU affinity 选择 build thread 数量，无法取得时才回退到 host CPU count。实际调用
作为不透明 execution evidence 保留在由 receipt 绑定的 build log 中，不向 receipt schema
加入 tool-parameter 语义。build 的累计 CPU safety envelope 随并行度扩展，而 job timeout
仍是 wall-clock deadline。

Trusted core 只启动固定 adapter argv，并提供全新的 HOME/cache、构造的 environment、
process-group timeout handling，以及 address-space、CPU、file-size 和 descriptor limit。
它不创建 user、mount 或 network namespace。filesystem、network 和硬 resident-memory
isolation 是接受的 external runtime identity 的属性，不是 process runner 声称的属性。

Trusted core 随后生成固定 child session，只 import contract 中的 anchor theory。其 ML audit
取得命名的 kernel theorem，并使用 Isabelle 的 `Thm_Deps` interface 检查 proof body 保留的
transitive dependency 和 oracle metadata。Candidate theory 无法替换该 audit，因为 embedded
ML、setup hook、translation 和 oracle declaration 在执行前即被拒绝。receipt 绑定实际
theorem、proposition、derivation identity、dependency name、oracle status 和 local source
closure。缺失 anchor、存在 oracle、出现未声明 local theory 或 theory hash 变化都会使 job
失败。Isabelle heap、database 和 audit input 是临时工作状态；成功 audit 后会删除，只保留
receipt 列出的 output。

Candidate assurance theory 不得嵌入 Isabelle/ML、setup hook、custom method implementation、
syntax-translation code 或 oracle。这样，可执行扩展会留在经审查的 toolchain 中，而不会把
proof-source code 当作 kernel TCB 的一部分。kernel-metadata audit 仍是第二道防线。

Module 拥有 theory，而不拥有人员或通用 entity。直接跨 module import 需要显式、无环的
dependency，并且被 import 的 provider theory 必须是 public。Isabelle 的 transitive import
不会被隐藏，因此 public theory 应是小型 semantic contract；这一约定是 guidance，不是第二
套 module system。

已安装的 `faf7` Python package 是带版本的 trusted core。运行时会检查其 code manifest，并
将 digest 记录到新 contract。包含文档、example 和 test 的完整 source release 使用独立的
distribution manifest。历史 bundle 应使用其中记录的 FAF release 验证。只有 schema 仍被
接受时，新 release 才能验证直接 parent；不兼容 schema 应开启新的 initial frontier，而
不是增加 legacy reader。

FAF 7.1 刻意不提供 C adapter。C claim 可以绑定 implementation commit，并保留已经证明的
formal fact，但不能凭手写 model 或不可验证的 fidelity declaration 被提升。
