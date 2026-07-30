# 信任模型

## FAF 建立什么

FAF 验证 candidate Git identity、active governed scope、typed claim/evidence closure、确切
theorem anchor、module import 纪律、adapter-policy binding、receipt coverage 和直接 bundle
连续性。它拒绝由 candidate 选择的命令和 capability declaration。

FAF 不判断自然语言是否充分、premise 是否合理、C/model 是否忠实、工具是否正确、组织许可
是否有效或 artifact 由谁产生。7.1 不作任何正面的 C-semantics claim。

Assurance theory 是声明式输入：嵌入式 ML/setup/translation command 和 oracle declaration
会被拒绝。可执行扩展必须作为接受的 toolchain 或 adapter 的一部分接受审查。

## Trusted computing base

Trusted core 是由 release 和 SHA-256 标识的已安装 `faf7` code package。Git object access、
接受的 Isabelle distribution、Isabelle/Pure kernel 及 theorem-dependency interface，以及
外部审查的 runtime，也属于 operational TCB。恶意 host OS、root user、kernel 或已接受工具
不在此 threat model 内。

`measure-isabelle` 测量 Isabelle tree 和 version；它不批准 toolchain 或 runtime。生成的
policy 必须在 proof repository 外提供并接受。加载 policy 时会检查 toolchain version，并在
release 路径检查其 tree；执行在签发 receipt 前再次测量 toolchain。runtime ID 标识另行审查
的 host、system library、resource policy，以及任何 container 或 virtual-machine boundary。

## 执行边界

FAF 物化确切的 repository tree，并在不经过 shell 的情况下直接调用固定 adapter command。
它提供全新的 HOME/cache、固定 locale 和 timezone、typed adapter argument、显式的
address-space/CPU/file limit、受限的输出捕获和 process-group timeout 清理。签发 receipt
前，它会复核物化 repository tree、实际使用的本地 theory hash 和接受的 Isabelle tree。

Process runner 不隔离 ambient filesystem 或 network。需要这些属性的部署必须在外部审查的
runtime 中提供它们，例如使用 OCI container、VM、service sandbox，或不依赖 unprivileged
user namespace 的 host policy。runtime ID 是这些属性的 acceptance binding。

进程的 address-space、CPU、file-size 和 descriptor limit 由 job envelope 派生。由于 JVM
和 Poly/ML 预留的虚拟空间显著大于 resident memory，硬 resident-memory accounting 仍属于
外部审查的 runtime，例如 cgroup。

System library、`/etc`、fontconfig、Linux kernel、filesystem/network policy 和
resource-accounting behavior 属于 external runtime identity；它们不会被错误地算入
Isabelle-tree digest。OCI、Nix、VM 或 remote-attestation execution 可以替换这个 runtime，
无需改变 source domain model。

## Evidence 与 acceptance

对 kernel theorem metadata 执行的受信任 child-session audit，是 Isabelle evidence check。
词法 theory parsing 只是 preflight。有效 receipt 覆盖每个 contract anchor 和所需 local
import closure，不含被接受的 oracle dependency，并绑定 contract、接受的 tool/runtime
policy、source 和 artifact hash。

Canonical hash 用于检测变更并连接对象；它不是签名，也不能证明工具由谁运行。外部 acceptance
必须认证 producer 或 storage channel，并保存 bundle chain。core 验证提供给它的直接 parent；
external ledger 负责完整历史的可用性和 policy approval。
