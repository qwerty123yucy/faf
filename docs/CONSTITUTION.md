# 宪章

## 权威与自由度

获准的原始意图约束所有下层。不得通过悄然加强调用者义务、缩小支持范围、改变 target，或把
implementation-informed model 当作 implementation 本身来获得证明。

受治理边界是以下内容的派生投影：原始需求源、active profile、active subject 及其
implementation repository，以及由 `(original, profile, subject, target)` 确定的义务。改变
这一投影需要外部 decision evidence。decision artifact 是 transition evidence，不是持久的
governed state。

受治理边界与 C implementation 之间的所有内容，都是由 agent 维护的派生工作。项目需求和
形式化需求、假设、状态模型、接口、引理、locale 和证明结构都可以修正或重构，无需记录其编辑
历史；但它们必须始终忠实于受治理意图。框架无法机械判断某个 premise 是否合理，也无法机械
判断某个 model 是否忠实。

修改 implementation 需要外部许可、真实 repository commit，以及绑定 repository 和理由的
transition record。框架记录权威，但不授予权威。

## 结果

每个 active formal requirement 恰有一个最终 claim：

- `proved`：接受的 evidence 建立了所声明的 formal target；
- `refuted`：接受的 evidence 建立了矛盾或可重放的 counterexample theorem；
- `blocked`：以上两种结论都未建立。

运行错误和 timeout 不是 refutation。blocked claim 不包含 target evidence，但可以单独列出
已经证明的 `established` theorem 及其 supporting evidence。未证明的 target 永远不能作为
下游事实；条件性知识必须保持为带有显式 premises 的 theorem。

## Formal target 与 C target

`formal` target 只表示：对于确切的已提交输入和接受的 tool policy，命名的 Isabelle theorem
已经过检查。

`c` target 绑定相关 implementation repository commit。FAF 7.1 没有合格的 C
semantics/refinement adapter，因此 C target 不能是 `proved` 或 `refuted`，只能保持
`blocked`。implementation-informed Isabelle theorem 仍可记录为 `established` formal fact。

Agent 在建模 C 时，应遵循与属性相关的实际 C 语义，包括数据宽度、溢出、内存与并发行为、
控制流和环境假设。应在 model 或 theorem 附近解释不显然的抽象或约束。这是审查指导，不是
机器强制的 C/model 等价 claim。

## Release 闭包

接受的执行从干净的已提交仓库开始，物化确切的 Git tree blob，排除 ignored 和 untracked
状态，执行每个 active evidence job，并验证完整 contract、receipt 和直接父 transition。
完整 release 是正确性规则；手工 impact selection 不是。

内容哈希提供 identity 和 mutation detection，不提供 producer authentication。签名、授权
和 append-only storage 属于外部 acceptance boundary。
