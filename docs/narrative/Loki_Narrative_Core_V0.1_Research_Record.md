# Loki Narrative Core V0.1 — 叙事原语研究记录

记录：2026-12-26。**根据当时已经发生的讨论重建的独立历史记录，不是当时已有的文件，也不是已实现代码。** 后续版本修正见 V0.2、V0.3、V0.4。

## 初始问题
在此前 [Phase II 训练规格](../Loki_Narrative_Director_Training_Spec_V1.0.md) 的基础上，Levy 提议深入研究导演应该学习的故事结构，而非只选择符合协议的 Beat。叙事原语应像语言的基础词法/语义那样，可组成不同故事，并能作为数据结构标注。不能为每个题材编写无限多个专用规则。

早期研究：Plot Units（情节单元的关系图）、Propp 的故事形态学及程序化民间故事生成、Façade 的戏剧节拍、DODM 的导演优化问题、Sabre 的角色信念与行动意图，均提供了先行参考。在 Loki 的固定世界及实际事件基础上，研究可计算叙事和学习式导演的结合，不能宣称这些基本思想首次被提出。

## 本源判断
最小单位并不是“冒险”“背叛”“反转”这类完整叙事标签，它们仍可拆解。

例如背叛：
1. A 对 B 作出承诺；
2. B 因此前的承诺形成信任或期望；
3. A采取与承诺不一致的行动；
4. B 得知或误以为这一行动发生；
5. B 的信念、关系、目标及后续选择变化。

如果 B 还不知道、事先预料到、或只是误以为被背叛，客观世界事件可能不变，叙事意义却不同。这使我们把“世界状态变化及其观察者认知”确定为基础。

## V0.1 的六类要素

| 要素 | 初始计算表示 |
|---|---|
| Fact | 世界中什么是真的 |
| Goal | 每个角色希望改变什么 |
| Value | 角色对不同结果的重视程度 |
| Belief | 角色认为世界是什么样 |
| Commitment | 角色之间建立的责任、承诺与期待 |
| Action | 可以改变状态、信息或关系的操作 |

可复用的叙事原语是这些要素及关系的变化，而非预设文本：
- 冲突：不同目标无法同时满足或行动计划相互阻碍。
- 牺牲：达成一个目标必须失去另一份价值。
- 背叛：行动违背既有承诺。
- 误会：角色信念与现实不同。
- 揭示：新信息改变原有信念。
- 成长：角色价值、目标或能力的变化影响后续选择。

故事可分 Event / Motif / Arc / Composition 四个尺度。单事件可以参与多个故事单元，一个 Arc 可包含重叠、开放、失败的 motif，多条 Arc 的关联组成复杂结构。英雄之旅、悬疑、悲剧是偏好的组合，不是互斥的固定类型。

## 世界事实与观众认知必须分离
同一组客观事件 “A 为保护 B 隐瞒真相” 可以因信息顺序而成为不同体验：观众提前知道是悬念，与 B 一起寻找是解谜，最后知道是反转。导演不必改写客观世界就能改变叙事结构。

由此区分两项职责：
- 事件导演：协调可发生的事件与角色行为；
- 信息导演：决定何时、通过何人呈现已存在信息。

宿主仍拥有权威状态，导演选择方向。信息导演可先实验以降低擅自改写世界的风险。模型需要证据化的选择理由，而不是内部思维文本。

## 当时未解决的问题
六类要素只是概念性的第一版，尚未测试多角色社会规范、隐瞒与公开表述、长期价值、偶然、主观时间及开放结局。下一轮计划：使用不同体裁的经典短故事手工编码与反事实压力测试，不以能复述故事作为完备证据。

## 先行研究
- [Lehnert, Plot Units and Narrative Summarization (1981)](https://doi.org/10.1016/S0364-0213(81)80016-X)
- [Gervás, Computational Drafting of Plot Structures for Russian Folk Tales (2016)](https://pmc.ncbi.nlm.nih.gov/articles/PMC5005406/)
- [Façade (2005)](https://users.soe.ucsc.edu/~michaelm/tenurereview/publications/mateas-aiide2005.pdf)
- [DODM reinforcement learning (2006)](https://www.kmjn.org/publications/DODM_AAMAS06-abstract.html)
- [Sabre Narrative Planner](https://cs.uky.edu/~sgware/projects/sabre/)
- [Causal Necessity as a Narrative Planning Step Cost Function (Ware et al., 2023)](https://cs.uky.edu/~sgware/reading/papers/ware2023causal.pdf)
