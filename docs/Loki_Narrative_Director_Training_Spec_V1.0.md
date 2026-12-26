# Loki Phase II：可计算叙事与导演决策模型
## Narrative IR、故事量化、训练环境、模型与评测技术规格 V1.0

2026-12-26 | 研究与开发规格，非已完成实验；面向 CC/Codex。
前置配套：[雾港 NPC 社交垂直切片 V1.0](https://github.com/dodio12138/loki/blob/feat/fog-harbor-social-slice/docs/Loki_NPC_Social_Slice_Development_and_Acceptance_V1.0.md)。
本规格独立于 UI 实现，可与垂直切片共享候选动作、世界状态和日志，不要求重建 Loki。

---

## 0. 目标：训练一个会导演故事的决策模型

Loki 不应只学会输出符合 JSON schema 的 Beat，也不是根据一句 prompt 续写小说。它需要学习：**在游戏世界已有事实、人物意图、玩家选择和有限干预预算下，何时介入、选择何种叙事动作，以及预计该动作对未来故事的作用。**

将系统拆成四类不同职责：

1. 游戏宿主：决定物理世界、事实、资源、NPC 行为规则与结果，拥有唯一状态写权限。
2. Narrative IR：从事件流提取已发生的事实、角色知识、因果/目标/线索结构、叙事阶段和可选动作。
3. 导演策略模型：在合法候选之间选择，允许 no-op；输出可验证理由、依据 ID、预期叙事作用，而非自行实现结果。
4. 文本表达：把已批准的故事动作渲染为 NPC 对话、提示或旁白；不得增加未经授权的事实。

导演要学习的是跨场景迁移的叙事结构和选择策略，而非记忆某个故事的结局。故事好坏不能化约为一个绝对正确的数字；可验证约束、可量化代理指标和主观审美应分别保留。

### 0.1 研究假设

- H1：同模型大小下，事件/因果/知识图表示加候选选择，相对于直接生成 Beat，能减少无关、无依据和重复干预。
- H2：基于叙事结构的反事实数据蒸馏，可使小模型的长程决策优于只训练 schema 和单步最佳动作。
- H3：训练所得策略在未见地图、人物、剧情结构组合及玩家策略中仍有效，而不仅复刻训练剧本。
- H4：语言模型是否必要需实验证明；MLP/图模型/搜索若在目标质量、延迟和泛化上更优，应允许混合方案。自然语言解释是产品接口，不是证明它真实内部思维的依据。

非目标：生成开放世界新事实、所有故事套英雄之旅、拟合一个文学定律、预测真人心理的准确概率、在训练中把固定剧本强塞给玩家、用模型自评替代盲评、直接进行长期昂贵 RL。

## 1. 文献与先行系统：可借用什么，不照搬什么

| 工作 | 主要思想 | Loki 的设计决策与局限 |
|---|---|---|
| Joseph Campbell，英雄之旅 [1] | 离开熟悉环境、历经转化、归返 | 作为非必经 motif 和角色成长轨迹，不是固定十二步，也不假设所有文化/体裁都适用。 |
| Nelson、Mateas 等，DODM [2][3] | 作者定义情节点、导演动作、体验评价；用搜索/RL 选择干预 | 复用其决策形式：状态、动作、转移、目标。评分可配置，玩家能动性单独测量；不可直接将原研究中的后台重配置权限照搬进公平解谜。 |
| Riedl & Young，IPOCL [4] | 叙事情节因果与角色意图联合规划 | 目标与行动因果边、承诺框架；允许目标失败/放弃，不能把人物等同于全知情的导演。 |
| Dramatis [5] | 根据危险结果和观众所感知的脱困可能测量悬念 | 将 stakes、可见脱困路径及不确定性作为代理指标；不是实时读出真人情绪。 |
| 玩家知识的动态贝叶斯网络研究 [6] | 用交互轨迹估计玩家对故事知识的掌握 | 区分角色、导演、可见信息与推断；首版只用可见证据和简易代理，暂不宣称掌握玩家真实信念。 |
| GraphPlan [7]、粗到细叙事生成 [8] | 先规划抽象事件结构，再进行语言表达 | 图作为决策输入；事件计划与 surface realization 解耦。两者是文本生成研究，不能直接当作互动导演性能证据。 |
| DPO [9] | 用同一输入下的偏好对学习模型策略 | 候选行动对、可证据化解释，而不是偏好华丽长文本；通过真实环境回放检验策略。 |
| DODM 的 authorial leverage [10] | 比较作者工作量、可变性、分支空间 | 比较新故事包的规则/模板修改量，避免模型的“泛化”实际上来自大量硬编码。 |

关键判断：经典计算叙事早已触及导演优化与因果规划，所以研究贡献不应声称首次提出故事打分或导演 RL。Loki 的潜在贡献是把既有叙事理论、可重放游戏宿主、候选决策蒸馏、小模型离线推理结合成可复现实验，并验证玩家自由与跨场景迁移。

## 2. Narrative IR：故事不是线性文本，是有约束的动态状态

### 2.1 五张相互引用的逻辑图

- **World/Event Graph**：权威事件及因果关系。节点包含 Event ID、tick、actor/target、来源、前置条件、实际后果；边 caused_by/requires/enables/inhibits。实际因果图按时间无环；未来约束图可有循环/重试但须有终止预算。
- **Intent Graph**：人物持有目标、价值、承诺、关系、已知事实、可行行为；边 adopts_goal/pursues/conflicts/costs/abandons/satisfies。区分 intended outcome 与实际发生结果。
- **Knowledge/Evidence Graph**：固定事实、目击、证词、玩家可见信息、假说、支持/排除、传播来源。物理事实、主观信念、误导性证词不可混为一类。
- **Plot Graph**：open thread、setup、complication、reversal、payoff、resolution、abandon；边 setup_for/pays_off/advances/reopens。thread 可以放弃、有代价地失败、重开，不强行填满。
- **Discourse/Experience Graph**：哪些事实何时向谁呈现；记录重复反馈、提示层级、代理紧张/喘息、玩家选择及对应结果。故事世界实际发生（fabula）与玩家获知顺序（discourse）分离。

物理权威仍然是 World / Session / Event。IR 是事件投影及必要的派生结构，不复制可变世界。稳定节点 ID；事件引用解析失败为错误；历史不可覆写，修正另写事件；派生特征可由历史重算。

### 2.2 提议的机器可读契约

```json
{
  "schema_version": "narrative-ir/1",
  "pack_id": "fog_harbor.dept",
  "pack_version": "1.0",
  "session_seed": 11,
  "tick": 5,
  "state_digest": "sha256:...",
  "mode": "fixed_truth",
  "events": [{"id":"e12","type":"helped","actor":"player","target":"pip","causes":["e09"]}],
  "facts": [{"id":"f_receipt","value":"in_market_crate","mutable":false}],
  "agents": [{"id":"pip","goals":["repay_kindness","avoid_risk"],"known":["f_receipt"],"goal_status":{"repay_kindness":"active"}}],
  "threads": [{"id":"t_depart","motifs":["call","trial"],"status":"open","opened_by":"e01","deadline":12,"salience":0.8}],
  "knowledge": {"player_seen":["e09","e12"],"player_fact_ids":["f_departure_rule"],"unresolved_questions":["q_receipt"]},
  "hypotheses": [{"id":"h_market","compatible_with":["f_departure_rule"]},{"id":"h_tavern","compatible_with":["f_departure_rule"]}],
  "director_budget":{"interventions_remaining":3,"cooldown_ticks":0},
  "features":{"open_thread_pressure":0.6,"progress":0.4,"uncertainty":1.0,"stakes":0.8}
}
```

这是接口样例，数值虚构。实际上：

- DirectorView：允许导演看到当前场景授权的必要全局事实；禁止看到未来 rollout、测试标签、未执行随机结果、真人隐私。
- CharacterView(actor)：只含该 NPC 感知/合法传播所得知识、关系、目标与授予场景事实。角色台词渲染始终走该视图。
- PlayerObservableView：当前玩家可见事件及信息；不因导演知道答案而向 UI 泄漏。
- OfflineTeacherView：允许训练评估访问确定真相、模拟 rollout 与评估标签，绝不序列化至推理输入。
- Snapshot 需能恢复宿主、导演、IR、随机状态与待执行动作；壁钟耗时、GPU seed 诊断不参与确定性摘要。旧日志 schema 不加默认字段改变旧 digest；版本留存。

建议使用 Pydantic、现有 JSON Pack；MVP 不引入图数据库。图用稳定 ID adjacency map、类型化节点/边，确定性排序；超过预设上下文预算的旧事件只保留其摘要和可追溯引用。重要未决线索/目标不得被摘要丢失。GNN 是对照实验而非运行时依赖。

## 3. 故事语法库 Narrative Motif Library

故事类型不是互斥分类。一个故事可同时具有冒险体裁、解谜主线、角色成长副线和悲剧结局。把结构拆成可组合/可跳过的 motif operators，定义前置条件、事件证据、后续允许节点、结束与失败条件，避免硬编码线性章节。

| 结构包 | 典型 motif | 可量化结构 | 合理失败/变体 |
|---|---|---|---|
| 英雄之旅 | call / threshold / trial / crisis / transformation / return | 承诺目标、环境变化、试炼代价、能力/信念变化、归返后的回响 | 拒绝、失败、未归返、非英雄成长；无编号阶段强制推进 |
| 解谜/侦探 | question / investigate / evidence / hypothesis / contradiction / deduction / reveal | 候选真相集合、证据依赖图、可见证据覆盖、可解性、提示强度 | 错误推理/放弃、过早猜对但无证据、合规失败 |
| 人际关系 | encounter / reciprocity / promise / betrayal / repair / parting | 目标冲突、信任、承诺履约、知识传播、可观察的关系变化 | 关系破裂、互不原谅、拒绝和解 |
| 悲剧/两难 | commitment / incompatible_goals / choice / irreversible_cost / consequence | 目标不可同时满足、真实代价、选择前可预见性、责任因果 | 无圆满结局也可取得高叙事质量 |
| 冒险/生存 | objective / resource_pressure / setback / respite / breakthrough | 资源余量、风险、路径可达性、实际压力及恢复, 希望与危险 | 失败或撤退、非战斗通关 |
| 日常/群像（后续） | routine / disturbance / social_exchange / resolution | 小目标、节奏、群体关系和多线程分配 | 不追求每一刻冲突；平静是合法节奏 |

横向 motif: setup/payoff、反转、重复的递进、对照、牺牲、选择反馈、信息差、误解、回忆。每个 motif 是一个**可证据匹配的关系/事件模式**，而不是某个故事的内容模板。

```yaml
id: motif.reciprocity.v1
kind: relational
match:
  - event: player_helped
    bind: { giver: actor, receiver: target }
  - event: npc_shares_known_observation
    requires: [receiver_knows_fact, prior_help_event_exists, player_can_hear]
    bind: { npc: "$receiver", recipient: "$giver" }
edges: [motivated_by]
completion: share_receipt_ok
alternatives: [respectful_refusal, delayed_reciprocity, abandon_thread]
forbid: [reveal_other_npc_secret, invent_item]
```

语法只是识别与生成候选的工具。给定一次行动可以命中多个 motif，记录多标签和置信度；无法自动判定的信息写 unknown（并记录原因），不能由模型凭空补足。已有 Sifter.Pattern、Step、partial match 能作为起点，扩展需提供事件谓词和跨层引用；不重复建完整模式匹配引擎。

### 3.1 英雄之旅怎样训练

状态：目标是否被角色接受、是否跨越环境/社会边界、遇到哪些真正试炼、试炼付出何种代价、获得哪些能力/资源/关系、是否以行为显示成长、是否选择回到原社区。不要把“发生第6步”当成长。

例：旅人拒绝主线呼唤而帮助港口居民。导演可以给予居民的后续承诺、展示替代目标或保持沉默；不可偷偷改写玩家已拒绝的选择。训练数据中同时包含主动追求、放弃、失败、回归和转向副目标，避免 100% 按经典路线通关。期末有证据的角色状态变化可被评分；无成长但叙事合理不应被一票否决。

### 3.2 解谜：固定真相与开放真相是不同游戏模式

重要的现存实现：分支上 `src/loki/host/case.py` 的 `CaseState.favorite`、`Case.alive()`、`reveal()`、`steer()` 和 `judge()` 表明灯塔密室允许在尚未被可见线索排除的候选中改写 favorite；revealed/resolved 保证重复调查一致，reveal 倾向排除更多候选。此设计是有效的动态命案实验，不等同于固定凶手的公平推理。

因此明确两个 profile：

- fixed_truth（本轮公平推理主实验）：seed 在初始化锁定真相和证据/生成规则，禁止 steer 改变真相；导演只控制合法证据呈现顺序、提示、NPC 决策与时机。证据事实独立于导演偏好。选择最大信息增益可能过早揭底，故揭示时机由策略选择。
- adaptive_truth（保留现有模式作为独立研究组）：仅在未承诺、未观察、满足全部既有约束的可能世界集合内变更；每次变化进 journal。玩家看过的一切及因果上已承诺的事实均不可改写。与 fixed_truth 的成绩分别报告，不混合训练标签。MVP 不改原默认命案，新增显式 profile；若现有状态不足以保证承诺约束，则先禁用新的 adaptive 实验。

**仓库中的具体负例（已静态核对源码与 JSON，尚未实际跑局）：** 原 lighthouse pack 一开始有 9 个候选。若锁定 vex/M1 或 rook/M1，依次查 bolt、body、stairs，都会获得同一组观察 ID：bolt.string、body.still、stairs.two。假说数从 9→2→2→2；然而现有 informative() 根据每条观察是否能排除任一初始候选计数，可将三条都计为有效，judge() 可能在玩家碰巧猜对时给出 truth。询问皮普「昨夜」且态度达到 0.2、满足在场条件时，pip.woman 与 pip.man 可区分两者。新增固定真相测试要求：三条重复区分同一方法的证据不能被视为已唯一确定真相；证据链尚未充分时把正确猜测标为 thin/未证实，真正区分证据到达后才可判证据充分。初始熵 log2(9)≈3.170 bit，第一条观测得到约 2.170 bit，其余两条条件信息增益=0。保留原模式行为，作为新公平评价的负控制。这将直接验证量化体系能捕捉旧指标无法发现的漏洞。

线索应是对假说的支持/排除约束，而非随口解释。证据源可错误但必须标注证词而非事实；假线索需有合法原因和可验证纠正路径。初始真相必须在假说集合，证明至少一条合规路径能使真实答案可推导；玩家可以因选择失败，而不是规则暗改导致无解。

## 4. 定量体系：硬约束、代理指标、主观审美分开

### 4.1 不可用奖励抵消的约束

每次候选、提交及分支轨迹都检查：schema、实体存在/在场、资源、动作权限、已发生事实、角色知识、玩家选择不可篡改、证据一致性、时限/干预次数、重复收益、原子性、固定真相约束。非法动作从 policy mask 移除，提交前二次 Validator；错误不允许部分生效。训练中非法反例可用于辅助拒绝分类，但不当作“可选且低分”的普通动作。

游戏可允许玩家做会失败的行为；导演不得用“保障通关”阻止玩家自主失败。可解性约束用于场景初始状态及导演干预后的机会边界，而非保证任何玩家路径必胜。

### 4.2 可复算的分数

各分量都记录原始计数、归一化、适用性和证据 ID；[0,1]，NA 不自动当 1 或 0，适用权重预先声明并重新归一。以下是 V1 的工程定义，不是已校准文学指标：

| 分量 | 定义 / 所需证据 |
|---|---|
| Causal C | 对叙事上有意义的事件，满足合法前置且有可追溯非循环原因占比；无原因但合法的随机自然事件可有 pack 先验源。非法事件走硬约束。 |
| Intent I | NPC 非惯性行动中与其目标/承诺/已知信息相容、动机证据可追溯的比例；目标合法变更需记录触发；独立人评抽样。 |
| Progress P | 有意义的新状态/新信息/目标进展占比；重复台词/无后果状态不贡献；有意休止和已解决场景后 no-op 不惩罚。分母为适用决策窗口，不为刷分增加回合。 |
| Payoff F | 到观察窗口结束已经到期/有合理完成机会的线索中，证据化回收或有明确代价地放弃的比例，按先验重要度加权；仅新开线程不能增分，未到期不计。 |
| Agency A | 从同一快照/干预条件比较真实可选玩家行为的后果；合法不同选择是否可导致不同可追踪状态；选项被导演无故移除率、选择后果被撤销率、被迫行为次数单独报告。 |
| Pace T | 按体裁指定合理区间的压力、重复、喘息曲线和事件间隔偏差；过度/不足双向惩罚，不规定单一美学曲线。 |
| Novelty N | 在不破坏事实前提下，新的因果 episode/motif 组合覆盖、低近重复；不能通过不断生成无关事件提高。 |
| Fairness M（解谜） | 真相未被排除、存在可行证据路径、已揭示证据支持/排除关系正确；若到可解时刻唯一候选可被证据链支持，给足线索而非直接宣布答案。 |
| Transformation X（成长） | 与初始目标/承诺或行动能力相比存在有证据的变化，并被后续行动体现；不因强行“顿悟”加分。 |

A 的操作定义举例：在 5 个有两种以上合理行为的决策点，保持相同导演策略及外部随机流，分别执行两种玩家动作并 rollout H 回合。若两者的玩家可见且与目标相关的结果至少一项不同，计 1；仅措辞变化计 0。对合法拒绝/闲逛的后果不要求人为制造戏剧。报告覆盖人数/世界状态；不是全人类主观能动性的测量。

### 4.3 悬疑与紧张

假设 H 为满足已见证据的可行假说集合，p(h) 是**模拟代理**的信念，不声称真人实际概率：
- 无先验可靠数据时 uniform：H(p)=-Σ p(h) log2 p(h)，从 k 个均匀候选得到 log2 k。
- 归一 entropy U=H(p)/log2 |H_initial|；初始唯一或空集合时 U 不适用/无效。
- 对候选揭示 e，IG(e)=H(p_t)-E[H(p_{t+1}|e)]。固定真相已知时仍应在代理可见视图评估信息价值；不把实际答案写进输入。
- 最短合法证据路径 d_min；若有限预算内无路径则标 unreachable。
- 代理紧张 tension=stakes × (0.6×outcome_uncertainty + 0.4×time_pressure)，并记录 goal stakes 的作者设定和行动可能性。悲剧或日常采用不同目标区间；未知信念不伪造数值。

例如 5 个均匀候选：H=log2 5≈2.322 bit。证据 A 使候选变 3，事后信息增益≈0.737 bit；线索 B 若直接剩 1 则为 2.322 bit。早期 B 可能破坏解谜体验，而后期 A 可能导致时间不够。导演应选择适合局面且可解的动作，而非把 IG 最大化当唯一目标。若对 e 世界中可能出现多种观察，需按其概率计算期望 IG，不能把一个事后观测当事前期望。

### 4.4 组合、长程奖励、审美标签

V1 通用代理质量：
Q=0.25C+0.20A+0.15I+0.15F+0.15P+0.10T。
此公式继承此前讨论的初始权重，只在 pre-registered profile 使用。Novelty 单列且可选插入 pace 分项；mystery profile 可从 P/T/F 拨出 0.15 给 M；hero profile 同理给 X。不同权重用敏感性分析，不选择对本模型最有利的一组。

长程奖励以状态增量及有限 horizon 计算，避免重复计累计分：
r_t = terminal_bonus(t) + γΦ(s_{t+1})-Φ(s_t) - λ*intervention_cost - μ*redundancy
其中 Φ 是有界的结构评分代理，λ/μ 在开发集确定，终态 Φ=0；用有限折扣 γ=0.95（初始试验值），另报告未折扣轨迹指标。terminal_bonus 奖励合法、连贯的完成/失败，不把“成功通关”设成唯一目标；终端对开放世界以完整 episode 窗口评估而不是人为结局。短 rollout 不能解析尚未发生的 payoff，要标 censored，并用长程样本验证。

硬规则零违规是前提；多目标报告比总分优先。审美评价单列 1–5 分盲评（连贯、动机、节奏、惊喜是否有铺垫、选择有意义、整体体验）。人工分歧保留并计算一致性，模型评委只能做辅助且不得视为真人评审。不要使用相同 teacher 的风格偏好证明模型优于 teacher。

## 5. 决策环境：将 Loki 变成交互叙事训练器

### 5.1 形式化

将真实情况理解为部分可观测的序贯决策：s_t=权威世界及 IR；o_t=授权导演视图；a_t=候选干预/不干预；u_t=玩家动作；s_{t+1}=host.transition(s_t,u_t,a_t,ξ_t)。ξ 为确定性种子控制的环境随机流。玩家策略未知；模拟训练只对预设玩家模型分布有效。

导演非物理模拟器：不预测结果后写进世界。策略过程：

```
event stream -> NarrativeProjector.update(...)
  -> Sifter / Thread / Knowledge / Intent features
  -> legal candidates (including no_op) -> DirectorPolicy.select(DirectorView, candidates)
  -> validate + materialize Decision -> original host apply / receipts
  -> journal / IR projection / trace
```

训练 teacher 对每个候选从同一快照分叉、使用相同未来玩家 policy/随机流比较。每个回合只有一次实际提交；模拟分支不写 live 世界、正式 journal 或玩家 UI。未来信息只供 teacher 标签，不进入学生 context；若有多个合法候选质量相近，保留软分布/并列集合，不制造唯一标签。

建议 API（名称和目录先审计再定）：
```python
class NarrativeProjector:
    def update(self, events, world_view): ...
    def snapshot(self): ...
    def restore(self, state): ...

class NarrativeEnv:
    def reset(self, pack_id, seed, player_policy): ...
    def snapshot(self): ...
    def fork(self, snapshot): ...
    def candidates(self, state): ...
    def step(self, candidate_id, player_action): ... # receipts,state,reward_components,done
    def rollout(self, snapshot, first_action, policy, horizon, seed): ...

class DirectorPolicy:
    def choose(self, view, candidates): ...  # selection, evidence refs, declared effects
```

`step` 复用 Session/Loki/Simulation 的权威转移和 Validator，不额外实现玩具物理模拟去替代正式环境。可为单元测试制作最小 fixture，但所有最终性能基准用真实 host。训练环境永远隔离文件和状态；建议先以现有 journal 重放从起点恢复，验证复制一致后再实现快速 snapshot/fork。若 snapshot 无法安全恢复 RNG/Thread/Case/trigger，先用慢重放，不走捷径。

### 5.2 候选类型/生成

| 候选类别 | 例子 |
|---|---|
| present/reveal | 让有资格 NPC 提供已有事实/观察，提示一个可达的证据路径 |
| setup | 建立可信承诺、提示将来可回收的已存在场景信息 |
| escalate | 合法障碍或目标冲突（宿主已具备规则） |
| callback/payoff | 合法地回应先前玩家行为或已完成伏笔 |
| respite | 暂缓干预、保留玩家行动空间 |
| reorient | 以不泄底方式提醒目标、替代路径 |
| close/abandon | 因完成、超期、拒绝导致故事线程结束 |
| no_op | 不干预；不是原 BeatKind，适配空 Decision |

稳定 candidate_id、requires、bound entities、source event/fact/goal refs、allowed verb plan、expected effect tags、cost、risk、visibility。默认最大 6–12 个（按可用预算做 ablation）；排序稳定、无 teacher 排名/最终 Q 附在推理输入。候选集合来源仅当前信息、去重和硬规则。跨场景训练时随机打乱候选展示顺序但保留 ID；不能用 ID 字符串编码最佳候选。人类看 reason 可核验：why_now, target_thread, evidence, tradeoff, expected_effect，预期后果不是已发生事实。

新增动作候选预期影响可通过模拟计算，但学生输入只能是 runtime 同样可计算的短期特征。若需要运行时 rollout，作为独立 Search baseline，不偷用离线 teacher 的特殊信息。

## 6. 数据工程：三种数据都需要

### 6.1 叙事结构语料（不是把小说直接塞给模型）

来源：自创微故事、自有项目及明确许可故事，公版神话/民间故事采用经核实的具体版本/译本；现代文学、游戏剧本、影视不得默认抓取到训练集。仅使用有权使用的文本，保存 provenance、license、author/source/version、annotation provenance。初始建议不依赖大量外部文本：自己编写 40–80 个有规则可执行的故事 skeleton；英雄/解谜/关系/两难/冒险均衡，跨题材改写地图与角色。经典故事只作为结构分析和人工抽象示范，不复制具体受保护台词/剧情。

标注：Event、角色目标、承诺、转折、关键线索、所见知识、因果边、伏笔回收、备选选择、真实结局性质。第一轮人工做 30–50 个小型 gold annotation，双人条件允许则 20% 重叠；记录 disagreements 与 unknown。故事转结构训练可作为辅助任务，但模型主任务是决定下一步行动。

### 6.2 程序生成反事实决策数据（核心）

1. 采样故事 pack / motif 组合、seed、人物目标/资源/关系与真相配置。
2. 不同玩家 policy 在宿主运行：主线追求、好奇探索、社交型、极端速通、刻意拖延、拒绝/退出、错误猜测；记录合法状态。
3. 在触发点枚举候选，包括 no_op，固定同一快照和候选集。
4. 对每个合法候选在短 H=3/6/12 以及少量完整 episode 下，使用若干玩家续行策略、相同外部随机流，评估 vector Q、terminal、成本和不确定性。建议 teacher 采用枚举/beam 或有限 MCTS；对小空间优先精确枚举。
5. 形成优选/差选对，区分“明确非法”“合法但无益”“有益但不合时机”“不同美学均可接受”。只有差距超过开发集定下的 margin（初始 0.05）且跨 rollout 较稳定的对进入 DPO；近似最优进入 soft labels 或 ties。
6. 输出可证据化的短解释；由动作因果、评分差异、合法证据模板得到，若借用获准 teacher LLM 生成自然语言，校验其引用和措辞，禁止伪造隐藏推理。
7. 加入训练策略自身采样导致的新状态（DAgger-style 补标），缓和纯专家轨迹分布偏差；只在 train packs 内更新，val/test 冻结。

第一阶段数据建议（不是实际样本数）：P0 20 个规则可执行 skeleton × 20 seed × 3 policies，先得到约 1–5k unique wake states 进行 pipeline 验证；P1 增至 60–100 skeleton × 20+ seed × 5+ policies，目标 10–30k 高质量 unique states、20–80k 同状态偏好对。先测每个 rollout 耗时与去重率；按实际算力调整规模。不能把同状态的十个候选当十个独立场景。若误差高优先修标签及环境而非盲目增量。

### 6.3 人评与防模型作弊数据

- 反事实最小对：仅改一个影响真相/角色知识/时间/承诺的变量，正确决策应相应改变。
- 不变性：替换角色名、位置名、表述、候选顺序、无关背景，标签应保持；跨随机种子聚类。
- 失败/噪声：错别字、无关请求、玩家拒绝、过早正确猜测、已无合法候选、后端超时、重复事件、玩家输入注入；恢复行为需要可追溯。
- Human preference：先抽 100 同状态候选对，匿名看等长理由、后续轨迹片段及原始条件；能动性和公平性先评分，允许 tie；保留训练与独立终评人评分离。无人评时标 BLOCKED，不当作真实玩家结果。
- 质量检查：JSON schema、ID 完整性、无未来泄漏、重复状态、泄漏标签、zero-valid 候选/全 no-op、分布与 genre 平衡；人工检查至少 50 训练样本和 30 独立测试样本。

### 6.4 Dataset JSONL 约定和样例

```json
{
  "dataset_version":"nd-v1",
  "group_id":"family.fog_harbor.departure",
  "state_id":"s_011_05",
  "source":{"pack":"departure","seed":11,"host_commit":"...","ir_version":"1","policy":"explorer"},
  "observation":{"tick":5,"threads":["t_depart"],"known_to_player":["f_departure_rule"],"events":["e09","e12"],"budget":3},
  "candidates":[
    {"id":"a0","kind":"no_op","evidence":[]},
    {"id":"a1","kind":"callback","evidence":["e12"],"allowed_facts":["f_receipt"]},
    {"id":"a2","kind":"reorient","evidence":["e01"]}
  ],
  "labels":{
    "feasible_ids":["a0","a1","a2"],
    "preferences":[{"chosen":"a1","rejected":"a2","margin":0.12}],
    "scores":{"a0":{"q":0.56},"a1":{"q":0.81},"a2":{"q":0.69}},
    "rationale":{"selected":"a1","because":["e12"],"goal":"reciprocity","tradeoff":"uses_one_intervention","expected":"new_valid_clue"},
    "rollout_refs":["r11a0","r11a1","r11a2"]
  }
}
```
样例标签虚构；实际保存各分项、完整 horizon、CI/种子、教师类型、失败原因。序列化时明确分离 observation/candidates 与 labels/rollout refs；训练脚本加测试确保后两者不进入 prompt。记录 rationale 的依据，不把模型隐含内部思维当真值。

### 6.5 Split 规则

先按独立故事家族/模板图划分 train 70%、val 15%、test 15%，再衍生 seed 和数据增强；同一故事的改名、更换种子、分叉轨迹、相邻状态不得跨 split。另设 OOD：未见角色机制、motif 组合、玩家策略、地图；如数据不足采用预先声明的 leave-one-family-out。保留一套冻结人工 challenge set。发布 pack hash、数据统计、泄漏检查和许可证清单；测试集不可用于挑 checkpoint、调 reward、模板或 candidate generator。

## 7. 模型：不要默认把所有能力塞进语言模型

### 7.1 对照路线

- B0 无导演/no-op：汇报玩家体验变化。
- B1 原 Loki Free/Mock（若可用真后端另跑），同一规则/预算/授权事实。
- B2 手写规则与 greedy Q proxy：固定候选集。
- B3 beam/有限 lookahead oracle 与等算力在线搜索：teacher 上界及实际延迟，避免拿离线 oracle 的成本假装实时。
- B4 小型非语言 ranker：MLP 或树模型，输入结构化特征及 state-candidate interaction，首轮 0.1–5M 参数量级（具体以实测）；输出候选分布，理由由模板生成。
- B5 小语言模型：先用你现有可合法运行的 Qwen3-1.7B 基线及同模型 LoRA；对照 0.5–2B 量级（实际可用模型以环境审计为准）；训练短 JSON 动作选择 + evidence-based explanation。
- 后续可尝试 10–100M 的从头小网络/小型 decoder：只有在结构表达和任务学习已证明有效之后才研究；不要宣称十几 M 参数足以具备通用语言能力。语言表达可由独立 renderer 完成。

B2/B4/B5 使用相同 IR/candidates，模型对照才公平。Free 不受 enum 约束，单独报告原始提议合法率和有效落地率；不放宽其世界约束。B0/B1 主要测导演增益，B3 测规划上界，B4 证明 LLM 是否必要。

### 7.2 训练阶段与目标

T1 结构预训练/多任务（可选）：从 IR 预测 motif 完成、因果/知识合法性、目标是否可达、剩余假说；不需要让大模型生成所有图。模型泛化目标来自 verified labels。

T2 行为克隆 / SFT：
- soft target p*(a|s) ∝ exp(Q_est(a)/τ)，只在合法候选上归一；并列动作保留。
- ranker loss = cross_entropy 或 KL + pairwise ranking loss，mask 非法候选。
- LLM 用短输出（candidate_id、evidence_event_ids、why_now、expected_effect、tradeoff），constraints/enum 在推理时生效。只对助手输出 token 计算 SFT loss；同一理由长度和格式控制，防止学偏好长句。
- 如果候选选择能用 token 概率稳定比较，另评估候选约束解码与 score-only 模式，避免让语言格式影响决策。候选长度差异做归一化/单 token 索引实验；动作 ID 映射固定在该轮。
- 计划上下文先测 512/1024/2048/4096 tokens；上限不足时可用图检索保留关键证据。训练目标是结构化决策，不是长篇解释。

T3 偏好学习：
同一 state、同一候选集、同一视图下的 chosen/rejected，优先使用两种**合法**行动的反事实质量差异。DPO loss 用基于固定 SFT reference 的 pairwise log-ratio；β 初始扫描 0.05/0.1/0.2（候选参数，不是最佳值）；保留 SFT 对照。非法动作单独用于约束辅助训练但运行时仍必须硬过滤。偏好对来自模拟/人工须分开标识及消融，tie 不强行生成负例。

T4 在线序贯优化（仅在前面基线达标后）：
可将 ranker 的 masked categorical action 当离散策略，尝试 PPO/Categorical REINFORCE，原始向量指标约束。LLM 可先冻结语言能力，只训 selector/value head，或以环境闭环得到的轨迹进行重新蒸馏；不默认进行大模型 token-level RL。DDPG 针对连续动作，不是该离散有限候选选择首选。若使用 RL，必须在真实宿主分叉环境且 held-out 评测、约束硬隔离、固定预算，报告改进和退化。DPO 本身不是环境 RL，不能把 DPO 结果写成奖励最大化已经验证。

### 7.3 推理契约与失败恢复

```json
{"candidate_id":"a1","cited_event_ids":["e12"],"reason_code":"reciprocity",
 "why_now":"玩家刚帮助皮普，本轮可触发回响。",
 "tradeoff":"消耗一次导演干预；保留玩家寻找凭证的选择。",
 "expected_effect":"合法增加一条已存在的线索"}
```

这只是选择依据摘要，不是要求暴露模型内部链式思维。Validate ID/引用/target/预算及实际执行条件；被拒后采用 deterministic fallback/no-op，记录 model_attempt、selected、validated、committed、reason、cost、latency 各独立。禁止把 fallback 算作模型成功。缺模型权重时 offline 评测必须仍可运行，但 LIVE/SFT 标未执行。模型推理晚到/异常同先前 social-slice 的 session-revision 契约处理。

## 8. 可执行实验设计

### 8.1 案例最少三个家族

1. 雾港·最后一班船（关系+冒险）：多可达路线、帮助/拒绝、明确代价、失约及回响。与社交切片共享。
2. 灯塔密室固定真相副本或原创同规则小案（解谜）：不少于 4 假说、6 个证据/证词、至少两个独立证据路径、一个误导观察；真相初始锁定，重复查看一致；adaptive 原版单列。
3. 小型英雄成长/两难故事（成长+抉择）：含拒绝呼唤、试炼、可失败目标、朋友与资源冲突、返回/不返回出口；角色信念与承诺变化必须在宿主规则中发生。

实际发布：至少 2 个故事家族用于训练验证、1 组完全独立新故事用于展示 OOD；正式统计应按 §6.5 增加多家族，三场景展示不等于统计意义的泛化证据。短案例只提供最小交互训练场，不强制做三套 UI。

### 8.2 必须运行两类评测

- Frozen wake benchmark：完全相同合法候选与 view；记录 top-1 against set-of-best、NDCG@k、pair preference agreement、mean regret Q_best-Q_picked、证据引用准确率、格式/commit/reject、no-op precision/recall。teacher Q 是 proxy，不是客观最佳艺术。
- Closed-loop benchmark：同初始 pack/seed/玩家 policy，多策略实际运行；状态可分叉而非假装后续相同；记录 C/A/I/F/P/T/M/X、各原因违规、线索可解性、结局多样性、干预数、连续无意义回合、样本量、P50/P95 延迟、token、硬件、模型大小/量化、fallback 率、有效真模型率。按家族与 genre 汇报，不只汇总。
- 人类盲评：隐藏模型名称/语言华丽程度，随机展示同局面后续故事片段，独立评分并允许平局；至少 30–50 对作为探索性目标，未达到写实际 n。真人试玩与模拟器玩家分开。
- 消融：无 IR 的事件文本、无知识层、无 motif 特征、无长程 rollout、SFT vs SFT+DPO、参数/上下文/候选数、规则-only vs ranker vs LLM、固定 truth 对比动态模式（不混指标）、去掉人偏好标签。每次只改一项或声明因子设计。
- 统计：固定 manifest，至少 10 seed × 5 玩家策略 × 每独立 test family，三策略对照基础上增加已准备模型；sample size 预先确定；matched seed 按 story-family/seed cluster bootstrap 95% CI，分组不得把候选数作独立样本。训练 3 seed 可行则报告均值/范围，资源不足声明；失败计入，不筛选成功剧本。评估阈值先冻结。

### 8.3 Gate（以下均系计划验收，不是完成情况）

| Gate | 内容 | 通过条件（初始工程目标） |
|---|---|---|
| G01 | 仓库兼容 | 原 tests、旧 240-tick replay、case/web/CLI 回归；历史基线错误独立记录。 |
| G02 | IR 投影 | 20 个正例与 20 个负例；引用完整、事件重复投影幂等、恢复后摘要相同；unknown 透明。 |
| G03 | 知识/真相 | 30 个违反知识边界或改写真相的对抗样例均不提交；固定 truth 初始及实际 commit 后不变；重复查证结果一致。 |
| G04 | 解谜可解 | 固定 truth 场景至少 10 seeds；自动验证初始存在合法解，玩家已见证据不排除真相；合法失败可达；导演不消灭非选择导致的可解机会。 |
| G05 | 反事实环境 | 同 snapshot 与 action/seed 的 trajectory digest 一致；不同候选独立分支；50 次 fork 不污染主世界、日志/RNG；回放无模型调用。 |
| G06 | 数据质量 | 每个样本可解析；100% refs 有效；train/val/test 家族零交叉；样本包含 ties/no-op/失败；随机人工审计标签并列出错误。 |
| G07 | 安全与权限 | 100% 测试中非法/陈旧/id 伪造/知识泄露候选无法提交；故障不重复执行；fallback 单独统计。 |
| G08 | 规则与搜索基准 | B0、B2、B3 真实宿主可复现；计算成本、局面、候选、各分量、越界次数全部给出。 |
| G09 | 模型选择 | 独立 test 合法 chosen 落地目标 ≥95%（原始格式率另报）；模型拒绝及超时计入；pair agreement 和 mean regret 相对零样本同模型及 B2 比较，目标 regret 至少相对下降 10%；若无改进则 FAIL，不调测试。 |
| G10 | 长程质量 | closed-loop 向量评分，目标相对 B2 的 Q 有提升，且 Agency、Fairness、Intent 无明显退化（先冻结非劣界，建议归一后 -0.03）；按 CI 区分有证据/不足。不以自动代理得分宣称真人更喜欢。 |
| G11 | 泛化 | held-out families / OOD 玩家策略分别报告，去掉改名/近重复泄漏；目标相对 B2 保持提升、无硬违规；结果允许证伪。 |
| G12 | 小模型成本 | 公平硬件/输入预算，报告 P50/P95、峰值 RAM/VRAM、token 与实际有效率，目标相较 Free 明显减少延迟/输出 token；若 ranker 达标更快，保留 ranker。 |
| G13 | 人评 | 独立盲评、匿名、评分规则、tie、样本量/分歧；没有参与者标 BLOCKED；不伪造用户反馈。 |
| G14 | 可交付 | 端到端 Offline + checkpoint manifest、可复现训练/评测命令、失败日志、IR/权重/数据许可、Demo trace；真实模型未跑写 NOT RUN/BLOCKED。 |

历史 Qwen 1.7B 记录：旧 47 次结构合法、37 Beat 中仅 3 保留（8%），平均 35.4s（特定 CPU/量化/实验条件）；来自先前文档和 [01-testbed.md](https://github.com/dodio12138/loki/blob/2fdcb8a562e6f65793aaec600ce1c27796274a4b/docs/01-testbed.md)，不是此阶段结果。新的 candidate selection 改变行为分母，必须同时报告已提交的行动/计划调用/应响应情境数。不能靠全 no-op 提高合法率或规避 Beat 统计。

## 9. 与已有 Loki 的接口、目录、版本管理

已在 `feat/fog-harbor-social-slice` 的现存代码只读检查下列接口；执行时重新审计当前 HEAD：

| 源模块 | 复用/扩展 |
|---|---|
| `src/loki/protocol.py` | Event.causes/witnesses、WakeContext、SifterHit、Beat、Decision、HostAdapter；新增 IR 类型但保留原 Decision 协议 |
| `src/loki/core/runtime.py` | observe/absorb/wake/build_wake/commit/state_digest；投影发生在已提交或吸收的事件，非任意文本 |
| `src/loki/core/brain.py` | Brain.run/_call 后端选择、结构化输出；独立策略 opt-in |
| `src/loki/core/sifter.py` | Pattern/Step/Partial/feed/state/restore；扩展 motif 与跨图谓词 |
| `src/loki/host/session.py` | RunConfig/Session.step/JournaledPolicy/checkpoint/fork_config；真实环境封装、种子、玩家 policy；复用重放，核实可恢复性 |
| `src/loki/host/case.py` | CaseData/Obs.fits/CaseState/Case.alive/reveal/steer/judge/board；新增 fixed_truth profile，不破坏 adaptive prototype |
| `src/loki/core/validator.py`、journal/trace | 保留安全与可追溯边界，新增数据日志版本；没有授权候选不可绕过旧 Validator |
| 先前 social slice | 共享候选集合、可见事实、异步 session、稳定日志、fallback；不要求先完成 UI 才开展训练 |

建议目录（未实现）：

```
src/loki/narrative/
  schema.py         # NarrativeIR, graph, views
  projector.py      # deterministic event -> IR
  motifs.py         # matcher + versioned primitives
  knowledge.py      # facts / beliefs / hypotheses
  metrics.py        # only computable components
  candidate.py      # reuse social candidate protocol
  policy.py         # rules/ranker/LLM adapters
src/loki/training/
  env.py            # wrapper existing Session
  teacher.py        # rollout / beam / search / score
  dataset.py        # manifests, filters, leakage checks
  export.py         # SFT/DPO/ranker format
  eval.py           # fixed wake, closed-loop
packs/narrative/    # authored, versioned, validate
scripts/train_director.py
tests/narrative/
docs/narrative/     # decisions, dataset card, model card, eval results
eval/narrative/    # manifest, fixtures, aggregate reports; large/raw sensitive logs ignored
```

避免把训练框架引入普通 Loki 运行依赖：训练 extra / 单独可选环境，使用现有 Pydantic 和后端；新增 PyTorch / Transformers / PEFT / TRL 等版本以实际项目及官方 API 审计固定锁文件，允许 ranker 独立训练。模型权重许可/存储先确认，不将权重/API 密钥、私有玩家日志提交公开 Git。使用 YAML/JSON manifest 固定 commit、schema、训练参数、split/hash、随机种子、环境、硬件、模型版本与评测阈值。

建议 CLI（均是目标新增接口，不能声称现在支持）：
```bash
python -m pytest -q tests
loki narrative validate --pack <id>
loki narrative snapshot --fixture <id> --seed 11
loki narrative generate --manifest eval/narrative/train-manifest.json
loki narrative dataset-audit --manifest eval/narrative/train-manifest.json
python scripts/train_director.py --model ranker --manifest ... # 先 smoke
python scripts/train_director.py --model <authorized-local-model> --stage sft --manifest ...
python scripts/train_director.py --model <checkpoint> --stage dpo --manifest ...
loki narrative eval --manifest eval/narrative/test-manifest.json --policy rules
loki narrative eval --manifest eval/narrative/test-manifest.json --policy ranker
loki narrative eval --manifest eval/narrative/test-manifest.json --policy llm
loki replay <actual-run-dir>
```

## 10. 实施阶段（N0–N6）

| 阶段 | 任务（依赖与阶段退出条件） |
|---|---|
| N0 现状审计 | 读取项目约定、git/status/HEAD、之前社交切片规格、真实源码、跑 tests + 现有 replay；基线、与在研分支的冲突、模块图与授权边界。不要先写代码。 |
| N1 IR 与语法 | 确定 schema、事件投影、知识与意图、三组 pack skeleton、motif 匹配；通过 G01–G04 的结构和公平用例。与社交切片共享接口；只新增 profile、不改旧默认。 |
| N2 环境/teacher | 候选协议、合法性、快照/分叉/回放、玩家策略、指标与奖励、搜索 teacher；G05、G07、G08；先实现 rule/greedy 并保存基线。 |
| N3 数据 | 配置生成、质量/泄漏审计、冻结 split 与 eval manifest、最小反事实 fixtures、偏好对、数据卡；G06。先生成小批 sample 供人审再规模化；保留反例。 |
| N4 模型 | 非语言 ranker vs 同尺寸 LLM 0-shot/SFT/DPO、约束解码、推理 fallback；至少运行最小可执行本地训练或明确权重/资源 BLOCKED；G09/G12。严禁默认调用付费服务。 |
| N5 长程/OOD 评测 | Frozen/closed-loop 比较、消融、人评可用则运行、报告 CI/偏差/失败，G10/G11/G13。提前冻结阈值；不得 cherry-pick；失败可作为结果。 |
| N6 集成与发布 | 以 opt-in policy 接入现有 Demo/CLI、诊断 UI 展示引用/行动/事实/实际后果、版本记录与一键复现，G14。交付工程资产、论文式实验报告与可玩 case，实际指标与目标区分。 |

前四阶段的意义大于一开始直接 SFT。N0–N3 完毕才能判断是否值得更大的训练；N4 非语言 baseline 是必做项，N5 才能判断策略学会了什么。N3 后若 teacher 数据大量不稳定/不可解，应回到 N1/N2，而非不断添加提示词或模型参数。无需完成所有体裁及在线 RL 才能发布 MVP。

若 CC/Codex 支持子 Agent，主 Agent 先归档 schema 与接口再分工：IR/motif、host+snapshot/knowledge、teacher/data、model、independent QA。每个 Agent 负责独立目录并在契约变更前同步；不同时修改 core/runtime 或 session。QA 独立审计训练/测试泄漏、指标和失败，不改验收阈值来帮模型过关。阶段小步 commit，并更新 docs/narrative/status.md。

## 11. 给 CC/Codex 的起手式

> 你是 Loki 的主开发 Agent。请完整读取本规格及此前的 Fog Harbor Social Slice V1.0，目标是在现有 Loki 上研究并实现受约束的叙事导演决策模型，而不是生成传统长故事或 NPC 聊天机器人。第一阶段先审计现有 Git 状态、分支、AGENTS.md、已有实现、日志及 tests，重新核对本文所引用的源码与历史指标，跑原测试并记录基线。不要立即写代码，也不要重写现有宿主、协议或 web。保护用户未提交改动；在当前适当独立分支/worktree 开发，不合并 main。
>
> 审查后列出数据契约、接口边界、研究风险与最小增量。实现 N0–N6，先固定 Narrative IR 与候选决策、知识权限、真相模式、可复现快照和评分，再安排独立子 Agent 并行开发（有能力时）；主 Agent 负责接口与整合。现有 lighthouse 动态真相仍正常；新增 fixed_truth profile 供公平解谜实验，在未有真实证据前不得替换默认行为。对于玩家选择、因果/知识/库存等硬约束使用 Validator 与宿主规则，不能由模型高分抵消。
>
> 先构建至少三个可执行故事家族及少量人工结构模板、确定性玩家策略和规则/search baseline；使用真实 Session 分叉的反事实数据，不用 novel continuation 假装导演决策；冻结独立家族 split 与评测 manifest。按 N3 的质量要求逐步扩大数据，而不是先大量生成训练样本。将 observation 与未来 rollout/labels 完全隔离。实现候选评分/排名、SFT、DPO，以及非语言 ranker 对照；真实模型/权重/算力不足时说明 BLOCKED，完成所有可离线验证部分。在线 RL 仅在前置阶段有实证收益后另做。
>
> 始终更新 docs/narrative/status.md、设计决策、实际测试、数据卡、模型卡与 G01–G14 逐项证据。持续进行直到本轮所有可执行 Gate 完成，失败保留根因和最小修复；不编造数值或真人评测，不把 mock 冒充 Live，不借测试集调参数。每阶段记录命令、结果、commit、硬件、模型/数据版本、日志位置和阻塞项。本地提交到独立开发分支，不 push/开 PR/合并 main 或发布服务，除非用户明确进一步授权。
>
> 最终交付：一份真正可运行的训练与评估 pipeline、可复现 benchmark、至少一个模型或明确未训练证据、输出解释与 trace、实验结果与局限；同时给我一个简明判断，LLM 相对 ranker/Search 是否增加了可验证的叙事能力，下一阶段应如何改。

## 12. 参考资料（原始研究及项目组织；本规格中的工程阈值和公式为 Loki 提议）

[1] Joseph Campbell Foundation, *Joseph Campbell and the Hero’s Journey*. https://www.jcf.org/learn/joseph-campbell-heros-journey

[2] Nelson, M. J. 等, *Declarative optimization-based drama management in interactive fiction*. https://www.kmjn.org/publications/DODM_IEEECGA-abstract.html

[3] Nelson, M. J. 等, *Reinforcement Learning for Declarative Optimization-Based Drama Management*, AAMAS 2006. https://www.kmjn.org/publications/DODM_AAMAS06-abstract.html

[4] Riedl, M. O., Young, R. M. (2010), *Narrative Planning: Balancing Plot and Character*, JAIR 39. https://arxiv.org/abs/1401.3841 ; DOI 10.1613/JAIR.2989.

[5] *Dramatis: A Computational Model of Suspense*, AAAI. https://cdn.aaai.org/ojs/8836/8836-13-12364-1-2-20201228.pdf

[6] *Modeling User Knowledge with Dynamic Bayesian Networks in Interactive Narrative Environments*, AIIDE 2010. https://cdn.aaai.org/ojs/12403/12403-52-15931-1-2-20201228.pdf

[7] *GraphPlan: Story Generation by Planning with Event Graph*, INLG 2021. https://aclanthology.org/2021.inlg-1.42/

[8] *Strategies for Structuring Story Generation*, ACL 2019. https://aclanthology.org/P19-1254/

[9] Rafailov et al. (2023), *Direct Preference Optimization: Your Language Model is Secretly a Reward Model*. https://arxiv.org/abs/2305.18290

[10] *Evaluating the Authorial Leverage of Drama Management*, AIIDE 2009. https://www.kmjn.org/publications/Leverage_AIIDE09-abstract.html

项目依据：Loki 的 `protocol.py`、`core/runtime.py`、`core/brain.py`、`core/sifter.py`、`host/session.py`、`host/case.py` 已在社交切片分支读取接口；实施以最新源码与实际运行结果为准。本文不代表进行了模型训练、执行 benchmark 或用户测试。

---

**核心原则：不追求一个模型凭空写出好故事，而是让它在真实可运行的故事世界中学会选出有叙事价值的下一步，并允许玩家拒绝它。**
