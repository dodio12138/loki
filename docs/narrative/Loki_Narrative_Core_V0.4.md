# Loki · Narrative Core V0.4
## 类型化叙事表示、故事图语法与可执行语义

日期：2026-12-26　|　状态：**规范草案 + 已运行的最小参考内核，不是已集成 Loki 的正式实现**

上位文档：[Loki Narrative Director Training Spec V1.0](https://github.com/dodio12138/loki/blob/feat/fog-harbor-social-slice/docs/Loki_Narrative_Director_Training_Spec_V1.0.md)。本轮收敛前两项研究：叙事表示和故事语法；不引入新的叙事动力学、奖励权重或模型训练。待本轮的结构约束稳定，再定义导演价值函数。

## 0. 研究目标与结论

从前两轮 15 个经典故事的人工测试中，我们发现只描述“发生了什么”远不足以表示故事。一个实用系统必须：

1. 描述世界事实、情节、人物目标、关系、信念及其动态变化；
2. 区分 **实际发生、有人相信、有人声称、叙事呈现、仅被预测**，包括未确定真相和主观体验；
3. 能组合情节片段，不锁死体裁的固定阶段；
4. 把合法性与好坏分开：语法判定某种发展是否成立，导演才决定它是否值得出现；
5. 提供可失败、可复现的实验契约。不能宣称表达所有文学叙事，或因为能编码故事就已经理解其审美。

本轮冻结的最低语义为：有作用域的类型化状态 + 带前置条件及效果的权威转移 + 观察者证据与信念 + 可验证的叙事图结构 + 独立的呈现顺序。V0.4 不以增加某一故事专用 motif 解决问题。

配套 Python 标准库参考内核 `narrative_core.py` 和测试（`tests/`）证明其中部分契约可执行。24 个内核单元测试与 15 个故事微型回归测试已经运行，共 39 个通过。**通过的是手工编码的性质断言，并不是 15 篇故事被自动生成、完整模拟或通过独立盲测。** 本文将未实现语义明确列出。

## 1. 系统分层与单一事实来源

```
               Author constraints / genre profile
                             |
        Author-defined rules + trained Director Policy
                             |
                  PROPOSE (potential graph)
                             |
    Recognition <-- Narrative IR --> Validation / Compile
         ↑                           |
         |                      Action intent/ID
      events                         ↓
         └──── commit result ← Host transition ← player input
                             |
                     Discourse / rendering
```

四个逻辑视图，不是四份互相漂移的数据库：
- World：对象、事实、事件、时间与实际状态转移；
- Agent：角色的目标、价值、信念、情绪及尝试；
- Social：关系、沟通、承诺、义务、规范和多角色信念；
- Discourse：玩家和其他观察者在何时获知何种内容，叙事顺序和留白。

WorldScope 与 Evidence 属于跨层的一等对象。源游戏 World/Session/HostAdapter 是运行时实际状态的唯一权威。IR 维护只读投影和叙事元数据；同一个事实不同时在四层可写。

## 2. 核心类型系统

### 2.1 类型化属性图

定义 G=(V,E,τ_V,τ_E,attr)。节点和边均有类型；边的起终点类型由 schema 约束。每个节点具有 scope_id、稳定 ID、版本/来源；不允许直接用显示姓名作为身份。

| 核心类型 | 最少字段 | 语义 |
|---|---|---|
| Entity | id, type, identity origin | 人物、物体、地点、群体等有身份的实体；别名不创建新实体 |
| Proposition | predicate, typed arguments, expected value | 可被世界断言、观察、信念或目标引用的命题；本身不保证为真 |
| FactRecord | proposition/value, world, valid_from/to, source_event | 在该世界和区间的权威断言 |
| Event | id, scope, time, actor?, action_kind, causes, witnesses, effect delta | 已在该作用域中成立的事件；实际、描述或模拟不混用 |
| ActionIntent/Plan | id, scope, controller, guard, bindings, requested effect, basis | 尚未执行；与 Event 不同，计划或尝试不会自动写 Fact |
| TransitionReceipt | request_id, base_revision, status, committed_event_ids, reason | 宿主执行结果，可拒绝/失败；据此投影 |
| Evidence | id, scope, claim, source, observer, acquired_at, modality, reliability?, part_of? | 来源明确的一条观察、证词、推论；可支持或反驳命题，不替代事实 |
| Belief | subject, proposition/body, scope, evidence_refs, as_of_time, status, confidence? | 角色的认知；错误、未知、矛盾允许，逻辑冲突不应污染 World |
| Goal | id, owner, desired condition, priority, activation, deadline, status | 角色期望；区分工具性目标/价值目标 |
| Value | owner, dimension, preference or ordering, time interval, provenance | 多维价值或定性排序；不假设所有偏好线性可比较 |
| Emotion | subject, appraisal targets, kind, intensity?, evidence/provenance | 主观状态；不自动推断真实玩家情绪 |
| Commitment / Norm | issuer, beneficiary, obligation/condition, authority, time interval, status | 社会承诺、制度规则或义务；可违反，实际物理规则不会因此改变 |
| Arc / MotifInstance | template_version, role_binding, match evidence, goal refs, lifecycle, children/links, budget | 对事件和关系的解释/待发展结构 |
| DiscourseUnit | audience, presented_at, refers_to, modality, reveal policy | 向谁展示了什么及何时展示；不自动创立新的世界事实 |
| WorldScope | id, kind, parent, anchor, assumptions, visibility | 分支/模拟/主观体验/假说等作用域，见 §3 |

关系类型及方向须冻结在 schema。基础关系例如:
- Entity --has/located_in→ typed Entity 或属性，仅由事实表示和宿主维护；
- Event --caused_by/enabled_by→ Event / StateFact（具体谓词的因果声明必须有凭据）；Event --motivated_by→ Goal/Belief；Event --requires→ Proposition；
- Evidence --supports/refutes→ Proposition；Belief --based_on→ Evidence；Evidence --observed_by→ Entity；
- Goal --requires/conflicts_with→ Goal/Proposition；Commitment --binds→ Entity；Arc --contains/dependent_on/relates_to→ Arc；
- DiscourseUnit --reveals→ Event/Evidence/Proposition（呈现某人的声称时不当作事实），--addressed_to→ observer；
- WorldScope --based_on→ WorldScope / observed event/anchor。

多元关系通过谓词参数或关系节点表达，不能用任意无语义的图边兜底。无法类型化的文本只可作为 annotation/provenance，不参与“已证明”断言。不同说法想指同一实体，需显式 identity-map / same-as，在原 scope 内解析；不自动将梦境中的不同身份同一化。

### 2.2 Predicate schema 与真值

每个领域 pack 定义稳定 predicate signature、参数类型、值域、是否功能性、可变性和权限：
```
owner(Item) : Entity[Actor]     [functional, host_authoritative]
alive(Actor) : Bool            [functional, host_authoritative]
knows_loc(Actor, Item) : Bool  [derived/epistemic; not a physical ownership fact]
trust(Actor, Actor) : Ordinal  [bounded, host/social adapter]
```
生产系统需对每个谓词声明读写角色、是否可多值、是否为不可变常量；本参考只实现功能性谓词和 bool/int/str/实体 ID 类型，不支持全逻辑量词。

采用开放世界语义：未登记不等于 false。查询返回 true/false/unknown，或类型值/unknown。对于证据支持，至少四状态 `unknown / supported(p) / refuted(p) / disputed`；对多值属性支持多个值且冲突时保留证据集合，不武断选“最后一次输出”。权威实际世界同一键和时间不得同时具有不同值；不同观察者的冲突信念允许存在。传闻、声称、观察和推论不能直接升级为事实。只有宿主提交的效果建立或改变权威事实。

### 2.3 认知和动机

观察资料至少记录时空条件、来源模式、访问主体、命题适用时间以及采集时间。对同一个命题，区分：
- 现实为真；
- 观察者有支持或反驳信息（可能错误）；
- 观察者实际接受/不接受此信念；
- 观察者公开声称该命题（可能欺骗或误判）。

参考内核中的 `belief()` 只聚合已获得证据的支持状况，不等于成熟的心理信念更新模型；未来允许基于来源可靠性和 prior 的显式更新，保持 evidence 与 acceptance 独立。

二阶信念 B_A(B_B(p)) 用受限递归公式与 provenance 表示，MVP 深度 ≤2，超过预算写 unknown 或保留摘要。禁止把“猜测别人相信”升级为观察者真实信念；保留读写隔离。情绪是 appraisal 或作者提供的状态，不从文本风格推断玩家实际心理。
动机关系可根据角色当时的 Goal / Belief / Value 证明行为可解释，实际执行仍可能失败。一个行为可以同时帮助、伤害不同目标；目标改变须有来源，不能为了剧情便利让 NPC 突变性格。权重及关系动力学留到下一阶段。

### 2.4 社会规范与承诺

区分 obligation（应当）、permission（可以）、prohibition（不得）、hard constraint（物理/规则不可能）。前三者可被人物违反，产生后果；不能将背叛直接变成“非法无法发生”。授权边界是宿主执行许可，不是故事角色道德评价。

Commitment 生命周期：
`offered -> accepted -> fulfilled | breached | released | expired`。明确 issuer/beneficiary/acceptance/proof_event/valid interval。单方期待不等同双方承诺；无意失败与主动毁约应基于证据区别。参考内核尚未实现 commitment automaton，现有 Arc 生命周期仅可承载最小控制关系。

## 3. 世界、证据与时间语义

### 3.1 作用域

| WorldKind | 是否允许宿主提交 | 说明 |
|---|---|---|
| actual | 是 | 每局唯一权威实际世界 |
| simulation | 是，但独立隔离 | teacher/fork 反事实试验；永不自动写回 actual |
| hypothesis | 否 | 候选真相/解释；由描述接口写入作用域内的假设事件，不作为验证事实 |
| experience | 否 | 角色梦境、回忆、感知错觉的内部序列 |
| reported | 否 | 口述故事、谎言、传闻所描述的内容 |

每个 scope 有 parent、anchor revision、anchor time、局部时钟和来源。可附限制：compatible/incompatible/unknown with parent；模型只能对授权范围的 scope 引用。多种 hypothesis 可并存、被证据排除或保持未知。不自动从 hypothesis 提升到 actual。权威事实的纠正应由经过授权的宿主事件实现；不能用图编辑抹去历史。
在抽象哲学叙事中，可以让多个讲述世界都不确定，但游戏宿主仍有其实际模拟状态；未决的是叙事解释，不得使物理执行失去权威性。

参考 fork 的实现只复制当前事实为子作用域的初始快照，并记录父版本/时间；**它不是**生产版全状态/RNG/日志/事件 ID 分叉。正式 Loki adapter 需要 copy-on-write 或 journal+digest 重放。生产分叉需保留并区别父系历史、局部事件和观测权限。

### 3.2 四种时间

- `world_time`：实际/局部作用域内事件的时间点、持续区间；参考实现以离散 tick 为单位，事实为半开区间 [start,end)。
- `subjective_time`：experience scope 的本地时间，可长于现实经过的时间；通过 anchor 关系对齐，而非假设每个 tick 一一对应。
- `knowledge_time`：具体 observer 获得证据的时间；claim.about_time 为被声称事件/状态的适用时间。
- `discourse_order`：观众何时接触到叙事单元。倒叙、同时段不同视角、延迟揭示都允许。

完整语义可借鉴 Allen 时间区间关系（before/overlaps/during 等），MVP 只实现半开区间、同 tick 原子批次和明确跨 scope anchor，不声称实现完整区间代数。因果边要求同实际作用域内来源不在效果之后；当两个事件仅先后发生，不建立 causal edge。互相反馈由后续时间事件表示，而非同一批次自因果。有不同因果假说的同一组观察应保留在 hypothesis scope，不写成已验证实际边。

## 4. 故事语法：三类关系与操作严格分开

### 4.1 控制结构（Grammar）

```text
Expr := EVENT(predicate/guard over existing event)
      | MOTIF(id, role bindings)
      | SEQ(Expr...)
      | PAR(Expr...)
      | CHOICE(controller, guarded branches...)
      | NEST(parent goal, child tasks ...)
      | REPEAT(bound, exit_guard, Expr)
      | OPTIONAL(Expr)
```

- SEQ 只定义偏序/先后，CAUSE/ENABLE 必须作为独立条件匹配。
- PAR 允许交织。对同一时刻的正交状态转换可批量提交；读写/写写冲突采取保守拒绝，重新生成或串行执行，不擅自挑其中一个成功。
- CHOICE 的 controller 决定主体，guard/可见性决定允许分支。角色、导演、玩家权限分开；没有合法选项不能假装用户选过，允许 fail/no-op；未选分支不成为 actual events。
- NEST 形成目标依赖 DAG（MVP 禁父子循环），父目标需要所有 required child 满足或以合法替代处理，optional child 可放弃。子目标失败，父目标允许暂停、重新规划或失败；不自动判定完成。
- REPEAT 有最大次数、退出谓词及进展条件；无进展到阈值退出，避免导演每回合重复启动相同剧情。世界可以开放式持续运行，但每次 wake 的规则应用必须有限。
- OPTIONAL 缺席是合法结构，不强迫兑现 motif。

`CAUSE/ENABLE/MOTIVATE/CONFLICT/SUPPORTS` 等不是随意可执行的指令，而是需要证据和类型约束的边。它们属于世界/认知语义。实际贡献可以通过反事实 rollout 检测，标注 causally necessary 与 merely correlated，不能仅依赖叙事者自述。

### 4.2 图变换（Narrative Operations）

- `LINK(a,b,witness)`：以已发生事件和共享实体/目标等证据，提出交织两条开放 Arc 的计划；不确保它已发生。
- `REFRAME(old_event,new_evidence,observer)`：新增观察者的解释和证据链接；不得修改 old_event 或旧 FactRecord。
- `REPAIR(plan,failed_guard)`：保留已提交历史，在未执行、可取消的子图中替换计划；不自动取消玩家已经作出的决定。MVP 只允许人工/规则选择新候选；没有完整自动修复求解器。
- `CLOSE/ABANDON/OPEN_ENDED`：凭完成、合法失败、到期、玩家拒绝或作者明确留白的事件关闭/终止/标记。未完成故事不等于低质量；open-ended 是终端的叙事状态，并非技术错误。

所有操作分两种：元数据更新（不改变物理世界）与实际行动请求（需 host）。规则不能自己调用宿主写接口。每条语法规则同时有 stable ID/version、类型化角色变量、LHS 匹配模式、guards、negative application conditions、RHS 允许添加的图节点/关系、生命周期规则、冲突集合、进展/退出条件。

示例（本规格 DSL 提案，不是参考内核已实现通用解析器）：

```yaml
rule: reciprocal_link/v1
match:
  - event: HELP
    bind: {actor: "$player", target: "$npc"}
    observed_event_id: "$help"
  - arc: relation
    binds: ["$player", "$npc"]
  - arc: departure
    needs: "$clue"
guards:
  - knows("$npc", "$clue")
  - available("$npc")
  - visible_or_travelable("$player", "$npc")
  - relation.status == open
  - departure.status == open
forbids:
  - already_linked(relation, departure, "$help")
  - known_by_player("$clue")
output:
  proposal:
    rule: LINK
    scope: actual
    evidence: ["$help"]
    target_arcs: [relation, departure]
    possible_host_candidate: reveal_known_clue
on_failure: no_plan
max_per_binding: 1
```

### 4.3 识别、生成、确认 三阶段必须分离

- Recognize(G,event): 将新增证据匹配到已存在或新的 motif instance；只增加/更新有证据的叙事元数据，可重建。
- Propose(G,grammar): 对未决 motif/arc 枚举合法下一步的发展约束，其中实际行动仍是待选 intent。提议引用 IR revision + host revision；不自行输出任意 host verb/参数。
- Resolve(host,proposal): 宿主在当前状态二次核验、生成 receipt 和实际 Event（或拒绝）。随后 Recognize 使用实际结果更新角色意图/Arc；没有 receipt 不得把预计成功写成已完成。

参考内核只实现一个明确 `propose_link / record_plan` 操作、arc lifecycle、planned choice、repeat、typed host action guards 和解释。通用规则解析、pattern unification、partial-order parser、动态 repair、自动跨 motif 推断等尚未实现。它是**语义切片**，不是完整故事编译器。

## 5. 执行契约与不变量

### 5.1 合法性与原子性

输入 `ActionIntent(scope, controller, base_revision, action_id, typed args)`。在正式系统，由受信任 host affordance 读取已注册 verb、构造 guards 和 effects；导演/LLM 只返回候选 ID 与合法绑定，不允许直接构造 Action.writes。参考程序中的 Action 是测试宿主构造的对象，故意不提供外部模型入口；其公开 Python 成员不提供安全沙箱，不能直接连接不受信任的网络输入。

前置检查：
- scope 及 revision、控制角色和动作权限；
- 变量、谓词、实体类型和 arity，禁止悬空引用；
- 读集合/写集合及资源、时钟、位置状态；
- 基线历史不变、功能性谓词无同时间冲突；
- 证据权限和角色知识可见性；
- 预算、去重、最小退出条件。

同一批次按同一 snapshot 检查。出现写写、读写冲突/不合法动作时整个批次拒绝，world/IR/journal 无部分变化。选择了玩家可执行但会失败的合法尝试时，宿主可以提交 failure event；这与 validator 拒绝不合法命令完全不同。正式代码中 event id 去重与幂等回执需覆盖重复网络请求。参考内核以 rejection 实现重复 ID，不等价于返回原回执的完整网络幂等。

### 5.2 叙事生命周期

Arc/Motif 状态：open, suspended, satisfied, failed, abandoned, open_ended。生产完整机还可有 matched/ready/proposed/executing 等计划阶段，但不得混同已提交情节状态。状态转移是显式有依据的：
- open → satisfied/failed/abandoned/open_ended/suspended；
- suspended → open/failed/abandoned/open_ended；
- terminal 不因新剧情偷偷重启；合理重开应创建新 instance 或合法 revision 链。
- completion predicate 必须通过独立 checker 绑定实际事件/证据。参考测试中只检查 proof_event 存在及 required children，不证明事件语义确实满足目标。正式实现需补上 typed goal conditions、失败分类、optional children 和恢复策略。

### 5.3 可执行不变量与有限性

- V01 唯一 actual scope；hypothesis/experience/report 只能用描述接口，不能 host commit。
- V02 单一功能性谓词按有效区间最多一个当前值；未知不作 false。
- V03 已提交事件身份和效果不变；事实变更通过后续事件，历史版本保留。
- V04 cause 引用已存在且不跨未授权 scope；模型不能凭文字建立因果真相。
- V05 证词和认知不能改变权威事实；观察者仅获得经授权传播的 evidence。
- V06 并行冲突原子拒绝；陈旧 revision 意图不能提交。
- V07 玩家或 NPC 权限独立；未选择分支不是事实。
- V08 motif 链路只产生潜在解释或计划；实际成功需 receipt。
- V09 语法每个 wake 有有限枚举/预算；同一 binding 的重复操作受限。
- V10 分叉不污染 parent，想象/反事实不能直接提升为实际事实。

形式化完备性限定：typed schema 可判定、有限 scope 和有限 rule application 下每个提交可验证，非文学普遍完备性。开放式剧情允许持续运行，而单个规则匹配/推导必须终止；有限预算/深度是工程控制，不是一般 graph grammar 的全局终止证明。规则冲突不要求所有重写顺序合流，因为产生不同故事是有意的；要保证每条允许路径保持不变量且确定性的相同输入/种子可回放。

## 6. 验收矩阵与已执行证据

| 类别 | 最小要求 | 本 reference 的状态 |
|---|---|---|
| A 实体/事件引用 | ID/类型/arity、悬空 cause、时间依赖检查 | 执行通过；cause 的实际必要性仍未验证 |
| B 矛盾事实/时间 | 未知≠假、功能性事实唯一、历史区间保留、陈旧和重复操作拒绝 | 执行通过（离散 tick） |
| C 知识传播 | 证词不改事实、未经授权不得观察、冲突证据保留 | 执行通过；无完整二阶信念/信任推理/概率校准 |
| D NEST 生命周期 | 子目标失败暂停父目标，未决子目标阻止完成，有意留白非失败 | 执行通过；目标 completion predicate checker 未实现 |
| E PAR | 同一事实资源写写或读写冲突原子拒绝，正交批次通过 | 执行通过；尚无真实宿主资源调度 |
| F REPEAT/CHOICE | 有界重复、选择权、有效候选、拒绝重复选择 | 执行通过；无完整跨角色可见性选项生成 |
| G Scope | 隔离分叉、非物理 scope 描述序列、单一实际宿主、确定性快照初始状态 | 执行通过；无真实 Loki RNG/完整 Session 重放 |
| H LINK/REFRAME | 生成计划不得更改世界，引用真实证据，陈旧计划拒绝，反转保留历史 | 执行通过；不是通用重写语法运行器 |

运行入口：
```bash
cd loki_v04_kit
python3 -m unittest discover -s tests -v
```
Python >=3.10（本次 3.12.16）。无需模型、网络或额外依赖。原始命令输出 `test-results.txt`。24 内核 + 15 story micro-fixture = 39 PASS。本轮未修改 Loki 源码，未重新跑 Loki 原 tests、未训练模型及未开展真人体验评测。

## 7. 15 篇经典叙事的回归集

测试文件 `tests/test_stories.py`，每篇是**核心机制的最小场景**，检查固定 schema 的期望性质，而非把故事全文编码；有些仍需后续生产语义。
| 故事 | 关键性质 | 仍待完善 |
|---|---|---|
| 《狐狸和葡萄》 | 声称酸并不建立客观味道、未知仍未知 | 情绪推导及真实信念接受 |
| 《塞翁失马》 | 多步事件与跨时间状态 | 外部概率模型、深层价值变化 |
| 《麦琪的礼物》 | 独立并行转移、不同主体知识隔离 | 深层价值、双方承诺语义 |
| 《皇帝的新装》 | 矛盾证词并存，世界事实不变 | 公共信念、声誉成本、传播动力学 |
| 《金鸟》 | 子目标失败使父目标暂停 | 递归目标替代、完整 HTN 解析 |
| 《失窃的信》 | 区分旧证据与新事实 | 二阶/多阶信念、推理规划 |
| 《美女还是老虎？》 | 留白终态，结果维持未知 | 分支假说与作者层故意未确定真相 |
| 《敞开的窗户》 | 虚假声称不改世界 | 嵌入声称世界的叙述解析 |
| 《赌约》 | 保留价值变化和放弃事件 | 多维长期价值更新 |
| 《最后一片叶子》 | 新信息触发重构，不改历史 | 情感与真实体验证据 |
| 《一小时的故事》 | 错误消息与实际世界分离、避免虚构因果 | 社会规范和主观情感完整表达 |
| 《盲人摸象》 | 部分观点冲突、事实未知 | part_of、范围与证据归纳 |
| 《猴爪》 | 事件先后不自动视为因果；不同解释并存 | 因果证据/反事实归因 |
| 《枭河桥事件》 | 主观事件序列及局部时钟隔离 | 丰富主观时间映射、信息呈现接口 |
| 《庄周梦蝶》 | 多个体验作用域，不将其提升为唯一物理事实 | 无唯一实际锚点的纯抽象叙事及哲学语义 |

用于解释研究结论的原作来源见末节。以上均为人工抽象，无模型参与；不能把 regression pass 数当作故事生成成功率。

## 8. 正式 Loki 集成路线及阶段 Gate

**不要另建一个生产游戏引擎。** 原 Loki 的 `protocol.py` Event.causes/witnesses/Decision/HostAdapter，`core/runtime.py` observe/wake/commit，`core/sifter.py` Pattern/Partial，`host/session.py` Session.step/journal/checkpoint/fork 已有能力；以之前 Phase II 基线为准并重新审计最新仓库。本套 reference 独立不导入项目、无需权重，是契约的可执行草图。下一轮实现时先适配现有数据与事件版本，保护旧回放。

| Phase | 任务 | Gate |
|---|---|---|
| F0 | 冻结规范与接口，审计现有 Loki；对 reference 与真实代码差异建追踪表 | 原测试/日志重放基线如实记录 |
| F1 | 生产 typed IR、scope/evidence/interval、严格 schema/可见性；支持 reset/replay、实际与模拟隔离 | A/B/C/G 均有实际 Loki adapter 证据 |
| F2 | 目标/义务/信念语义与 typed graph rules，unification、optional/required、negative guards | D/F/H 严格按实际证据执行，不能仅凭一个 event id 宣布目标实现 |
| F3 | 真实宿主候选生成、并发冲突/原子性、请求幂等、日志追踪 | E/H、旧 case 模式及社交垂直切片回归；15 核心叙事性质真实宿主复验 |
| F4 | 新留出故事（不再根据这 15 篇来修测试）、grammar coverage/property-based、文档/失败矩阵 | 给出覆盖率、语义正确度与未满足用例，不声称文学普适 |
| F5 | 才进入 narrative dynamics：质量向量、时间与悬念曲线、反事实价值、模型训练 | 单独制定，不在本规格偷偷指定奖励函数 |

建议补充属性测试：随机合法事件序列、改名不改变规则结论、同 snapshot+输入的摘要一致、所有拒绝不改变状态、跨 scope 事件不可误引用、陈旧请求拒绝、同一知识错误不因重复表达成为事实。正式测试须用独立 held-out story family 和新规则组，不仅靠已知人工正例。

## 9. 研究依据与取舍

- Lehnert (1981), *Plot Units and Narrative Summarization*，情节单元图与结构意义：https://doi.org/10.1016/S0364-0213(81)80016-X
- Gervás (2016), *Computational Drafting of Plot Structures for Russian Folk Tales*，经典故事结构程序化而不简单硬套体裁：https://pmc.ncbi.nlm.nih.gov/articles/PMC5005406/
- Allen (1983), *Maintaining Knowledge About Temporal Intervals*，区间和相对时间语义：https://doi.org/10.1145/182.358434
- Riedl & Young (2010), *Narrative Planning: Balancing Plot and Character*，因果规划 + 角色意图：https://arxiv.org/abs/1401.3841
- Ware & Siler (2021), Sabre，角色信念、意图与多世界规划思想：https://cs.uky.edu/~sgware/projects/sabre/ （其代码为 CC BY-NC，参考研究而非直接商用依赖）
- Höller et al. (2020), HDDL/HTN，层级任务和偏序依赖：https://ojs.aaai.org/index.php/AAAI/article/view/6542
- *Multilevel Typed Graph Transformations*，类型化图变换形式语义：https://arxiv.org/abs/2006.14612
- Ware et al. (2023), *Causal Necessity as a Narrative Planning Step Cost Function*，使用删减事件和可执行性衡量因果必要性，研究结论是对搜索效率的实验，而非普适故事质量：https://cs.uky.edu/~sgware/reading/papers/ware2023causal.pdf

经典故事原作（仅用于手工结构验证，未下载正文作为训练数据）：
1. [Aesop's Fables](https://www.gutenberg.org/files/21/21-h/21-h.htm)
2. [《淮南子·人间训》](https://ctext.org/wiki.pl?chapter=166629&if=gb)
3. [The Gift of the Magi](https://www.gutenberg.org/files/7256/7256-h/7256-h.htm)
4. [Andersen's Fairy Tales](https://www.gutenberg.org/files/1597/1597-h/1597-h.htm)
5. [Grimms' Fairy Tales](https://www.gutenberg.org/files/2591/2591-h/2591-h)
6. [The Purloined Letter](https://www.gutenberg.org/files/2148/2148-h/2148-h.htm)
7. [The Lady, or the Tiger?](https://www.gutenberg.org/cache/epub/396/pg396-images.html)
8. [The Open Window](https://www.gutenberg.org/ebooks/269)
9. [The Bet](https://www.gutenberg.org/cache/epub/1732/pg1732-images.html)
10. [The Last Leaf](https://www.gutenberg.org/files/3707/3707-h/3707-h.htm)
11. [The Story of an Hour](https://www.katechopin.org/story-hour/)
12. [The Blind Men and the Elephant](https://www.gutenberg.org/cache/epub/15040/pg15040.html)
13. [The Monkey's Paw](https://www.gutenberg.org/files/12122/12122-h/12122-h.htm)
14. [An Occurrence at Owl Creek Bridge](https://www.gutenberg.org/files/375/375-h/375-h.htm)
15. [《庄子·齐物论》](https://ctext.org/zhuangzi/adjustment-of-controversies/zh)

## 10. 下一步的开发原则与 CC/Codex 提示词

> 完整阅读 Narrative Core V0.4 规格、参考代码、39 项实际测试，以及此前 Loki Narrative Director Training Spec V1.0。它是两个层次的契约与语义切片，不是新生产引擎。先审计当前 Loki 分支和实际代码，保留用户未提交改动，跑已有 tests/replay 记录基线。对 F0–F4 分阶段计划及验收；先实现真实 host adapter、授权可见性与 scope，后补目标/承诺/证据/规则语义。将 reference fixtures 移植成真实宿主测试，且增加 held-out cases；不得把 39 个测试当作正式 Loki 集成结果。保持实际事实唯一、metadata/proposal/commit 边界，避免修改原默认玩法或图像界面。根据真实源码调整接口，记录设计理由、版本和缺失能力，所有阻塞如实标明。模型训练应在 F4 完成之后另行研究。当前任务不要求提交远程 Git、不合并 main、不调用付费模型、不外发资料；除非用户另行明确授权。

