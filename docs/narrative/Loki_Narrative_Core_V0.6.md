# Loki · Narrative Core V0.6
## 最小语义收敛 / Lean Semantic Contracts / 固定机制测试集

日期：2026-12-26。基线：本包中的 V0.4、V0.5 规格和参考实现。**这是研究参考与结构微型测试，不是已集成 Loki 游戏引擎的正式实现。**

## 0. 设计决策

Levy 提醒：90% 的覆盖目标不能靠反复堆叠故事类型、原语、字段或专用模块达成，必须从叙事本源出发。V0.6 将这一原则设为架构约束。

我们从此前的 29 个分析案例中冻结了 13 个新的复杂作品及 26 项关键机制，用它们做结构回归。V0.5 的 17/26 是此前的人工结构映射，不是同一套程序的实测；不能把两者差值表述为模型准确率提升。

本轮提交一套轻量参考契约：
- 保持四层逻辑视图（World / Agent / Social / Discourse），不新增第五、第六种故事世界。
- 保持原有事件、事实、证据、作用域、Goal、Arc 与图语法。
- 真正新增两个通用运行契约：**Decision Contract**（谁能用何种规则决定）和 **Continuity Contract**（状态变化或重置时哪些事实/认知应保留）。
- 叙述：复用 Event + Evidence + Scope，显式引用另一 scope 的事件；讲话可产生实际互动，但被讲述事件不会自动成为现实。
- 亲属、义务、传承、资源、体裁差异：优先以 pack 自己的 typed predicate 和历史来表达，不实现“家庭故事引擎”“代际故事引擎”。
- 有意停滞：只扩展已存在 Arc 的暂停期限和依据，不引入新的状态机或评分模块。

代码以一个 215 行（含文档/空行）的 `semantics.py` 为主要增量，`narrative_core.py` 仅补 Arc 暂停字段及恢复时清理；`group_core.py` 和 59 项旧测试保持原样。代码行数是范围透明度，不是软件质量证明。生产实现还需与现有 Loki 合并重复的 typed host adapter，不能把本研究目录原样搬入产品。

## 1. 回归到叙事的最小核心

```
主体 Actor / Group
  使用 权限、计划、动机
  采取 或尝试 行动
  →
带作用域、带时间的 事实变化 / 事件
  →
不同观察者获得证据并形成或修订信念
  →
叙事结构（目标、关系、承诺、Motif/Arc）的更新
  →
叙述呈现与导演的下一轮决策
```

核心不是事件名称，而是 Typed State + Transition + Observer + Evidence + Constraint。群体是 Actor 的集体语义，不应拥有超出宿主守恒与权限的魔法执行权；叙述也是一种受规则约束的动作，而非第二个可以改写真相的世界。

所有扩展申请通过三问：
1. 能否直接用已有 typed facts、现有图结构、世界作用域和事件生命周期表示？
2. 若不能，是否缺失的是普适执行语义（如投票规则），而不是某个故事特有概念？
3. 是否可用一项独立、正反例均可运行的测试验证该语义？

若只能写一句新名称但无法确定前置、效果、失败和依赖，就暂时不增加底层类型。历史递归 motif 的通用匹配器仍缺失，不为《百年孤独》定制规则以凑分。

## 2. Decision Contract：权限从世界状态里读取

### 2.1 两个不同的问题

- 机构、个人、临时群体以什么权限设定规则、开放一个决策并执行结果？
- 该决策由谁选择、怎样形成合法结果、是否允许异议、谁能拒绝？

不把“领导说了什么”当作所有人的共同意愿，也不把“作者希望什么”当作玩家选择。

最小 schema 均是 V0.4 的 typed functional predicates：

```text
policy.owner(Policy) : Actor|Group
policy.mode(Policy) : sole | majority | unanimous
policy.version(Policy) : Int

decision.policy(Decision) : Policy
decision.version(Decision) : Int
decision.mode(Decision) : String  # 开启时的模式快照
decision.status(Decision) : open | resolved | cancelled | applied
decision.intent(Decision) : String
decision.subject(Decision) : Actor  # 可选，与可执行方案绑定
decision.eligible(Decision, Actor) : Bool
decision.allowed(Decision, Option) : Bool
decision.vote(Decision, Actor) : Option
decision.result(Decision) : Option
```

Policy/Decision/Option 是有身份的领域实体；使用同一 Scope 的事实和事件，没有额外的政治模拟数据库。参考宿主的权限：Policy.owner 为 Actor 时该主体有管理权限；为 Group 时采用 V0.5 已定义 leader 权限。正式系统应将 owner authority 替换为已注册的权力/charter 规则，而不是把 leader 可改一切当成宇宙公理。

### 2.2 可验证的操作

- establish / revise：仅合法 owner authority 修改现行 policy，revision 作为不可逆事件写入；已经开启的 decision 固定模式与版本，不自动改投票门槛。修改制度的叙事不是改写旧历史。
- open：保存指定合法候选、voter/controlled actor 集合与规则快照；sole 模式只允许一个有决策权的主体。Group 决策的 voter 必须当时属于 group。后续成员退出、重新加入（epoch 变化）使当前 pending electorate 失效，需要取消并重开。
- restrict：有管理权限者可在第一票前显式减少可见选项；记录事件，不能删除最后一个选项，不能在有票后偷换选项。叙事者可作为管理/呈现角色，但不能因此冒用玩家身份投票。
- vote：只有 electorate 中的实际主体可投对应允许选项。未决阶段改变投票可作为新事件保存，禁止重复相同票；不是覆写历史。
- resolve：sole=1；majority 为严格超过全部合格选民半数；unanimous 为全部合格选民同意。未达到唯一阈值，保持 open。反对者继续存在，不以群体关系分自动强迫一致。
- cancel：合法 authority 终止未决决策，重新打开需新 ID，避免重复操作。
- apply（例：expel）：决策结果与原 group、intent、subject、具体选项及 membership epoch 绑定；执行前检查当前状态、真实 result receipt 和未消费状态，然后原子改变 membership 并标记 applied。驱逐事件由授权代表执行，而非虚构为被驱逐者自愿 leave。

Group 既可以是投票者所属机构，也可以是 group arc 的 owner。规则修改、集体决策、实际授权执行是三个独立动作。普通角色的观点、私人意愿和行动不可简单由决议生成。

本 reference 实现三种门槛及一个绑定的驱逐示例。未实现复杂治理、否决权、对称/分层代理、授权时间、法定豁免、制度正当性推理，亦没有自动将每种社会规范编译为权限。生产应以同一合同为扩展点，不为每个故事建新引擎。actor ID 在参考 host fixture 中受信任，实际 API 必须认证身份及候选来源。

## 3. Continuity Contract：重置的是可选状态，不是叙事历史

基于此前多个世界和角色认知的分离，《星际拓荒》暴露出另一类变化：**在真实运行世界中重置某些物理状态，同时保留角色通过实际行动积累的认知**。这不同于 simulation fork。

```json
{
  "scope_id": "actual",
  "controller": "player",
  "anchor_tick": 0,
  "physical_keys": ["location(player)", "remaining_supply(ship)"]
}
```

reference `ResetContract` 是受信任宿主在配置时登记的白名单，不是模型可以随意扩展的指令。执行 reset_clock：
- 验证 scope 与授权 controller、初始化的 clock.epoch、明确且去重的 typed keys；
- 从指定历史 anchor 读取白名单真实值，提交一个新的 reset event 和 epoch 增量；不可删除历史，canonical tick 单调递增；
- 对历史 anchor 中未知的事实，reference 拒绝而非猜测/reset 为 false；
- group、policy、decision、discourse、clock 等制度/元状态不得作为普通物理 reset key，而是保留相应语义；
- observer evidence 仍按原 owner、about_tick 和 acquired_at 可追溯，其他玩家/角色不得自动获得记忆；
- 不从假说世界抄取值，不把分叉当作现实重置。生产系统可扩展不同记忆保持策略、选择性清除和时间语义，不将此参考的“全部已拥有证据保留”当成所有循环故事的定律。游戏孪生世界仍受宿主规则。

时钟要区分 canonical event order、epoch、epoch-local time（通过 reset event anchor 推导）、subjective scope time。相同 epoch-local tick 在不同循环并不相同；历史语义应持久。

## 4. 其他机制复用原有结构

### 4.1 叙述是实际行动，但内容可能虚构

`narrate(narrative, outer, inner, event, disclosure, speaker, audience)` 从 inner 的 reported/experience/hypothesis scope 验证来源及祖先关系，在 outer 记录一条实际 discourse.tell 事件，其 reference 与 audience 明确。它只说明“有人讲述了这一内容”，不代表 inner 的内容真的发生于 outer。受众范围要在实际宿主进行权限验证；参考显式记录 audience/witness，不自动妨碍/推断所有人的信念。

真正的后续行为由 listener 或导演的受约束选择提交，引用 outer 的 tell event 作为可能因果依据。不能直接把 inner event 作为 actual 的 cause 或投影其效果。这是原有 event/evidence/cause+scope 的组合，不需要单独的“故事中故事引擎”。

### 4.2 亲属、义务与传承是关系，而不是引擎组件

用域定义的 p : (typed entities) -> attribute/status：
- parent(Actor, Actor): Bool
- duty(Actor, Actor): String/enum
- owner(Item): Actor|Group
- identity/alias、role、dependency 等从已有 ID 和范围中推导。

同名只是显示名称，不能合并实体；继承可由受信任的实体/关系/权限/历史 guard 和正常 Action 转移测试。义务变化用 typed temporal fact 表示，不自动宣布它合法或有道德正当性。完整 deontic inference、多代际泛化 motif 检索尚未实现。V0.6 明确**不**新增家谱引擎，也不为《百年孤独》配置专门自动识别算法。

### 4.3 有意停滞不是“无意义循环”

仍使用 Arc.status=suspended，附 evidence event、wait_until、wait_reason。mark_wait 要求实际 owner 的明确的等待动作证据、未来的有限复核期限、非空理由；在期限前 wait_state=intentional，之后 review_due，而非自动失败或强行产生新剧情。普通子目标失败触发的 suspension 没有 intentional wait 证明，状态为 blocked。恢复或终止 Arc 使旧等待原因失效。

这是暂停控制语义，并不是自动测量观众等待体验，不能在动力学阶段将所有 intentional wait 都打高分。荒诞、日常、缓慢叙事应允许维持负空间，真实价值必须独立评测。

### 4.4 资源与路径

无需 80 Days 专用系统。使用 typed resource facts、时间条件、前置 guard、具体 host transition。示例固定状态下昂贵路线不可执行，另一条路线按真实费用和耗时更新；自动路线规划、连续资源算术和大型地图搜索等仍由宿主完成。

## 5. 冻结 26 项机制矩阵与实际测试

此前 13 个挑战作品的每个两项机制原样保留；测试使用无版权台词/情节复刻的人工抽象微型世界，**不是自动读完这些作品，更不是从零生成这些作品**。现代影片或游戏仅用于高层结构分析，未加入全文/素材训练库。

| ID | 作品与机制 | 参考微测试 |
|---|---|---|
| 01 | 七武士：临时同盟 | PASS |
| 02 | 七武士：共同目标与个人代价独立 | PASS |
| 03 | 十二怒汉：成员异议 | PASS |
| 04 | 十二怒汉：一致同意决定结果 | PASS |
| 05 | 动物农场：领导权限变化 | PASS |
| 06 | 动物农场：制度规则版本变化，不改已有决议规则 | PASS |
| 07 | 三打白骨精：认知偏差 | PASS |
| 08 | 三打白骨精：授权强制驱逐不等于自愿退出 | PASS |
| 09 | 竹林中：冲突证词 | PASS |
| 10 | 竹林中：并存的不兼容讲述世界 | PASS |
| 11 | 一千零一夜：嵌套讲述 | PASS |
| 12 | 一千零一夜：讲述成为实际事件并有后续因果链接 | PASS |
| 13 | 变形记：身份保持、状态变化 | PASS |
| 14 | 变形记：家庭义务状态随时间变化 | PASS（记录，不是规范推理器） |
| 15 | 百年孤独：跨代稳定身份及关系 | PASS |
| 16 | 百年孤独：跨世代历史递归 motif 自动识别/匹配 | BLOCKED：通用递归图匹配器未完成 |
| 17 | 老人与海：外部/物质目标失败 | PASS |
| 18 | 老人与海：精神价值线与物质目标结果相异 | PASS（显式结构，未量化价值/动机） |
| 19 | 等待戈多：有界重复和开放结局 | PASS |
| 20 | 等待戈多：明确有意等待而非普通阻塞 | PASS |
| 21 | 80 Days：实际选择路线与排除未选分支 | PASS |
| 22 | 80 Days：资源与时间 guard | PASS |
| 23 | 星际拓荒：重置但不覆写历史 | PASS |
| 24 | 星际拓荒：有授权观察者的记忆跨重置 | PASS |
| 25 | 史丹利的寓言：单独的玩家控制主体 | PASS |
| 26 | 史丹利的寓言：叙述管理权限不同于投票权 | PASS |

运行结果：
- 原 V0.4/V0.5 59 项测试源保持不变，全部通过。
- 新冻结 26 项：25 PASS，1 SKIPPED/BLOCKED（ID 16 仍计入分母）。
- 总计 85 项发现，84 PASS、1 BLOCKED、0 FAIL。
- **新微型机制集通过率 = 25/26 = 96.15%**；达到此前至少 24/26 的参考回归目标。分母未排除未实现项，不将旧 59 项加进新 26 项。
- 使用 V0.5 的 17/26 先前人工评估不可与 V0.6 执行通过率作统计对比；我们沿着同一故事机制定义新建了测试。此后已用该集合指导 V0.6 改进，所以它是 frozen regression set，不再是真正未见的验证集；下一轮需冻结新的案例与独立审核再做泛化评估。
- 这是形式系统**人工抽象后的最小可执行结构性质**，不是“90% 全人类故事”、自动语义识别准确率、完整复杂作品生成率、真实 Loki 产品验收或训练指标。部分 PASS 只证明状态可表示并独立更新，不证明它能自主推断文学意义。

运行：
```bash
cd loki_v06_kit
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s tests -p 'test_holdout_26.py' -v
```
实际输出 `test-results.txt`、`holdout-results.txt`。Python 标准库，未使用模型、训练数据或网络运行。

### 5.1 新测试来源（用于作品结构分析）
1. [七武士 — Criterion](https://www.criterion.com/films/165-seven-samurai)
2. [十二怒汉 — Criterion](https://www.criterion.com/films/27871-12-angry-men)
3. [动物农场 — Orwell Foundation](https://www.orwellfoundation.com/the-orwell-foundation/orwell/books-by-orwell/animal-farm/)
4. [西游记第二十七回 — Chinese Text Project](https://ctext.org/wiki.pl?chapter=666552&if=gb)
5. [竹林中 — 青空文库](https://www.aozora.gr.jp/cards/000879/files/179_15255.html)
6. [一千零一夜 — Gutenberg](https://www.gutenberg.org/ebooks/19860)
7. [变形记 — Gutenberg](https://www.gutenberg.org/ebooks/5200)
8. [百年孤独 — Penguin Random House](https://www.penguinrandomhouse.com/books/196323/cien-anos-de-soledad-50-aniversario--one-hundred-years-of-solitude-by-gabriel-garcia-marquez/9788497592208/)
9. [老人与海 — Simon & Schuster](https://www.simonandschuster.com/books/Old-Man-and-the-Sea/Ernest-Hemingway/9780684801223)
10. [等待戈多 — Grove Atlantic](https://groveatlantic.com/book/waiting-for-godot/)
11. [80 Days — inkle](https://www.inklestudios.com/80days/)
12. [Outer Wilds — Mobius Digital](https://www.mobiusdigitalgames.com/outer-wilds.html)
13. [The Stanley Parable — developer site](https://www.stanleyparable.com/)

## 6. 生产架构的保守范围：先不要增加系统

- 叙事表示：现有 schema、作用域、证据、时钟、类型化关系；
- 图语法：通用匹配/绑定/guard/效果/退出，非体裁模板编译器；
- 权限：通用 Decision Contract 及宿主注册策略，避免每个 group type 都实现一个 API；
- 连续性：Continuity Contract 指定状态保留/重置、明确事件和证据来源；
- 其他能力作为 data pack 或上述语义的组合，只有证明无法表达时才新增结构。

下一步：首先完成真实 Loki adapter 和通用图语法规则应用；随后冻结新一批跨体裁基准并独立审查 90% 目标。重点补充分层关系路径查询、递归 motif 绑定/匹配、证据推理、目标完成谓词、生产 Session 全状态分叉、真实动作授权、并发事务、跨 scope 访问、动态 rule 版本迁移等 V0.4–V0.6 已披露的缺口。暂不进一步扩大底层对象种类。生产版本应将 domain predicates、policy 和 reset 合约用数据定义，避免借参考 guard 特化每种故事。通用语法并非无限自由；有限预算、类型检查、sandbox 和宿主验证是必须。

后续训练方向维持 V0.5 §9：**Narrative Structural Preference Distillation（叙事结构偏好蒸馏）**。先把有效结构从合法优秀叙事提炼出来，再以同一局面反事实对构造偏好数据；尚未设计完整 reward 或开展训练。

## 7. CC/Codex 实施指令（先审计，再开发）

> 先读本包 V0.4/V0.5/V0.6 规范、参考代码和测试，理解 25/26 的分母与 BLOCKED 的 ID16；在本地运行全量参考测试、检查真实 Loki HEAD 和原测试/replay，记录差异。原则是复用真实 Session/World/Event/HostAdapter/Validator/Sifter/Journal，保持一个权威世界与事件流，只增量实现最小 typed facts/规则解释/Decision Contract/Continuity Contract，兼容旧模式。不要为每个案例新建底层类、独立状态库或固定剧情；优先用已有谓词和 guard 编写数据规则。先证明生产 host 的实际 receipt、角色权限、快照/回放、作用域与 evidence 安全，再移植 26 微型测试和全量旧回归。一般化递归 motif matcher 是明确未完成项；在不增加任意故事特例的前提下研究其实现。对新机制须有正反例、失败隔离及新故事留出审查，不改分母掩盖不通过。达到真实结构覆盖再讨论动力学与偏好蒸馏。不要把 reference 或故事手工抽象当作真实 Loki 的实验结果。未经用户明确指示不 push、合并 main 或调用付费服务。

