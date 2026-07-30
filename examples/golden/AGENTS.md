# Assurance agent 规则

开始 assurance 工作前，先根据 `assurance/baseline.toml` 确认所选 FAF 的确切 release。阅读
该 release 的 `AGENTS.md`、`README.md`，并按 README 的“首先阅读”顺序读完全部文档。之后，
在修改 requirement、model、proof、claim、implementation binding 或 release 前，先阅读
active profile、subject boundary 和完整 requirement lineage。

对于 implementation-informed 工作，应先检查确切绑定的 implementation，再建立模型。模型
必须从有实质影响的 implementation semantics 推导，而不是从期望 theorem 反推；reviewed
projection 与 qualified implementation refinement 必须保持区分。

使用 `faf7 develop` 做非证据 working-tree check。只有干净、已提交的 release execution
才能产生 receipt 和 accepted checkpoint。
