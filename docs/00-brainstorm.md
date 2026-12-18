# Loki — 外置 DM / 叙事导演 Agent 头脑风暴 v0

> 状态：头脑风暴草稿（2026-11-22）。目的是对齐方向，不是定稿。标 ❓ 的是待讨论的问题。

---

## 1. 一句话定位

**Loki 是挂在一个已有游戏外面的"导演 + 说书人 + 诡计之神"。** 游戏本身照常跑规则和状态；Loki 被游戏里的时钟或事件唤醒，读取结构化的世界快照，通过游戏开放的**有限动词**去拨动世界，并把发生过的事写进自己的长期记忆，慢慢沉淀成"这个存档专属的神话"。

它**是**：
- 一个低频、事件驱动的决策者（像 L4D 的 AI Director、RimWorld 的说书人）
- 一个记得一切、会回收伏笔的叙事者
- 一个有人格、有隐藏议程的"对手/合作者"（诡计之神的人设）

它**不是**：
- 每帧运行的游戏 AI，也不是给每个 NPC 配一个 LLM（太贵，也没必要）
- 能随意改游戏规则的上帝：它只能调用游戏注册给它的动词，而且每次调用都要过校验
- 线性剧本生成器：它主要是**发现并放大**玩家正在经历的故事，而不是硬塞一个故事

---

## 2. 参考资料：取什么、不取什么

| 来源 | 核心理念 | Loki 拿来用的 | 不照搬的 |
|---|---|---|---|
| **Left 4 Dead AI Director**（Booth, 2009） | 用张力曲线控节奏：铺垫 → 高潮 → 放松 | 显式的**张力/节奏状态机**，估算玩家当前强度 | 只靠调参 + 随机，对玩家没有了解 |
| **RimWorld 说书人** | 可选的导演人格，按"威胁预算"投放事件 | 把**导演人格做成可切换的预设**（面具），给事件设**预算** | 事件池是写死的，没有语义记忆 |
| **Valve 动态对话**（Ruskin, GDC 2012） | 用上百条世界事实对几千条台词做模糊匹配，最具体的规则优先 | **T0 级规则层**：先用 fact/criteria 匹配，便宜又确定，不需要每次都叫 LLM | — |
| **Storylet / QBN**（Failbetter, Emily Short） | 内容是原子单元：前置条件 + 文本 + 效果，由状态变量解锁 | Loki 的输出单元做成 **Beat（类 storylet）**：可以从库里挑，也可以让 LLM 现场生成 | 纯手写内容池，泛化差 |
| **Drama Llama / Dramamancer**（Kreminski 等, 2025–26） | LLM 用自然语言判断 storylet 的触发条件；LLM 导演容易在节奏和结构上翻车 | 允许**自然语言触发条件**；结构交给符号层，不全交给 LLM | — |
| **Story Sifting：Felt / Winnow**（Kreminski 等） | 从事件日志里查询"有故事性"的模式，Winnow 支持**增量部分匹配** | ⭐ 涌现叙事的关键：**Sifter 持续扫描事件流**。模式匹配到一半时，Loki 就能顺势推一把，把它变成完整的故事 | Datalog 实现细节先不管 |
| **Generative Agents**（Park 等, 2023） | 记忆流 + 按重要性/近因/相关性检索 + 反思 + 计划 | 检索打分公式；**反思 → 传说化**：把底层事件归纳成高层叙事判断 | 每个角色一个 agent 的成本结构 |
| **MemGPT / Letta** | 分层记忆，agent 用工具自己编辑记忆；sleep-time agent 在后台整理 | 核心记忆可编辑；在**游戏的自然停顿**（睡觉、读条、章节结束）做后台整理 | 聊天机器人式的对话历史中心 |
| **Open-Theatre**（EMNLP 2025 Demo） | Director + Global Actor，记忆分 Global / Event / Summary / Archive 四层 | 一个**中央导演 + 一个统一扮演层**；四层记忆的划分思路 | 偏对话剧场，不处理游戏状态 |
| **Orchestrated Reality / World-State Transformations**（2026 预印本） | LLM 只**提议**状态变更，由 schema 校验 / 符号规则层执行并提交 | ⭐ **Proposal → Validate → Commit** 管线，防止世界状态漂移 | — |
| **Experience Management**（Riedl 等, 2008） | 导演通过操纵虚拟世界来保证体验目标 | 理论框架：Loki = experience manager | — |
| **Lorebook / World Info**（SillyTavern 等） | 关键词触发，按需把设定注入上下文，可递归触发 | **世界观知识的按需加载**，控制上下文预算 | 纯关键词匹配太脆，加上语义检索 |
| **Nemesis 系统**（Shadow of Mordor） | 敌人记得你、会成长、会回来复仇 | 让记忆**具象化成有名有姓的实体**：宿敌、恩人、传说中的地点 | — |
| **Blades in the Dark 时钟 / Dungeon World 的 Fronts** | 分段推进的进度钟；威胁有征兆，有不管就会发生的末日 | ⭐ **被动激活的天然模型**：世界里很多钟同时在走，满了就触发 | — |
| **Wildermyth** | 事件永久改变角色（伤疤、变异），跨战役传承 | 叙事要留下**持久痕迹**，会写回游戏状态 | — |

**提炼出的 5 条原则：**
1. **符号层兜底，LLM 负责意义。** 状态、规则、校验都是确定性的；LLM 负责解释、选择和措辞。
2. **发现优先于发明。** 先 sift 玩家已经在做的故事，再决定要不要放大或扭转。
3. **分级唤醒，按需花钱。** 能用规则解决就不叫大模型。
4. **记忆是分层而且会变形的。** 事实不可变；信念和传说可以失真，而失真本身就是一种玩法。
5. **诡计必须公平。** 反转要能回溯到之前埋下的线索，不能是 LLM 临场瞎编。

---

## 3. 架构草图

```
┌──────────── 游戏（Host Game） ────────────┐
│  规则引擎 / 世界状态 / 存档                  │
│     │ emit events        ▲ apply verbs     │
└─────┼───────────────────┼──────────────────┘
      ▼                   │
┌──── Adapter（每个游戏一个，mod / SDK） ─────┐
│  事件规范化 · 快照导出 · 动词注册表 · 回执    │
└─────┼───────────────────▲──────────────────┘
      ▼                   │
┌──────────────── Loki Runtime ────────────────────────────────┐
│ ① Event Bus ──► Chronicle（只追加的事件日志）                  │
│        │                                                      │
│ ② Trigger Layer：时钟 / 阈值 / 模式（Sifter）/ 空间 / 沉默      │
│        │  ← 决定"要不要醒、醒到哪一级"                          │
│ ③ Tiered Brain                                                │
│     T0 规则匹配（Ruskin 式 fact matching，无 LLM）              │
│     T1 小模型快判（这件事值得管吗？挑哪个 Beat？）               │
│     T2 大模型编排（生成 Beat、规划伏笔、反转）                   │
│     T3 后台反思（sleep-time：压缩记忆、传说化、更新议程）         │
│        │                                                      │
│ ④ Validator：schema · 动词白名单 · 世界观不变量 · 预算 · 冷却    │
│        │                                                      │
│ ⑤ Output：动词调用 · 旁白 / 台词 · 记忆写入 · 下次唤醒排程       │
│                                                               │
│ Memory：Canon │ Chronicle │ Threads │ Dossiers │ Legends │ Agenda │
└───────────────────────────────────────────────────────────────┘
```

---

## 4. 被动激活：触发器类型

| 类型 | 例子 | 默认级别 |
|---|---|---|
| **日历时钟** | 游戏内每天黎明、换季、满月 | T0 → 视情况升到 T1 |
| **进度钟（Blades 式）** | "盗贼公会的复仇" 4/6 格；每次玩家招惹公会就 +1 | 满格 → T2 |
| **阈值** | 张力值 < 0.2 持续 N 分钟（无聊）；玩家 HP < 10%；财富暴涨 | T1 |
| **模式（Sifter）** | "玩家第 3 次放过同一个敌人"；"背叛 → 被背叛"的模式匹配到一半 | T1 / T2 |
| **空间** | 第一次进入某区域；回到很久以前的事件发生地 | T0 / T1 |
| **叙事债务** | 某条伏笔开了 X 天还没回收 | T2 |
| **节点** | 章节结束、读档、睡觉、加载画面 | **T3 后台反思的窗口** |

关键设计：**Loki 自己也能给自己排闹钟**（输出里的 `schedule`），比如"三天后让那个乞丐再出现"。这样能做出"预谋"感，又不用一直醒着。

---

## 5. 结构化 I/O（草案）

### 5.1 输入：WakeContext

```yaml
wake:
  id: w_0192
  trigger: { type: progress_clock, ref: clock.thieves_revenge, value: 6/6 }
  tier: T2
  game_time: { day: 47, season: autumn, hour: 21 }
world_snapshot:            # adapter 导出的精简快照，只给相关切片
  player: { location: harbor_town, hp: 0.8, wealth: high, party: [npc_mira] }
  nearby: [npc_old_beggar, faction_thieves_guild]
  delta_since_last_wake: [...]
recent_events: [...]       # Chronicle 里最近的高重要性事件
sifter_hits:               # 匹配到一半的故事模式
  - pattern: mercy_thrice
    progress: 2/3
    bindings: { enemy: npc_rook }
threads_open:              # 未回收的伏笔
  - id: th_12  "米拉的匿名信"  age_days: 9  debt: 0.7
pacing: { tension: 0.35, target_curve: rising, last_peak_day: 41 }
player_model: { style: [merciful, explorer], agency_pref: high }
mask: trickster            # 当前导演人格
budget: { verbs: 3, tokens: 4000, threat_points: 120 }
affordances: [spawn_npc, set_weather, place_item, npc_say, schedule_event, modify_price, ...]
```

### 5.2 输出：DirectorDecision

```yaml
decision:
  intent: "让盗贼公会的复仇以出乎意料的方式到来：不是刺杀，而是收买米拉"
  beats:
    - id: b_301
      kind: complication
      preconditions: [ "player.sleeping_at == harbor_inn" ]
      verbs:
        - { verb: npc_say, npc: npc_mira, line_intent: "神色闪躲地提早告别", tone: uneasy }
        - { verb: place_item, item: guild_coin, at: mira_bag, hidden: true }
      plants: [ clue.guild_coin ]           # 为未来的反转埋线索（公平诡计）
  narration:
    - { channel: whisper, text: "今晚的风里有铜币的味道。" }   # Loki 的低语频道（可选）
  memory_writes:
    - { layer: threads, op: open, id: th_19, desc: "米拉是否被收买", payoff_by_day: 55 }
    - { layer: agenda, op: update, note: "测试玩家对同伴的信任" }
  schedule:
    - { at: "day 49 dawn", reason: "检查玩家是否发现了公会铜币" }
  rationale_private: "..."     # 只进日志，方便调试和复盘，不给玩家看
```

**要点：**
- 游戏通过 `affordances` 声明 Loki 能用哪些动词；Loki 只能用这些。
- `line_intent` 而不是写死台词：最终台词可以交给游戏原有的对话系统，或者由 T1 小模型在本地润色。
- `plants` / `payoff` 显式记账，这是公平诡计的基础设施。

---

## 6. 记忆设计

| 层 | 内容 | 可变性 | 参考 |
|---|---|---|---|
| **Canon 正典** | 世界观硬设定、不变量（"死者不能复活"） | 作者给定，运行中只能追加 | Lorebook |
| **Chronicle 编年史** | 规范化后的事件日志，带重要性分数 | 只追加，不可篡改 | Generative Agents 的记忆流 |
| **Threads 线程账本** | 开着的伏笔、承诺、悬念、债务 | 开 / 推进 / 回收 / 放弃 | Chekhov 之枪 |
| **Dossiers 档案** | 实体（NPC、阵营、地点、玩家）的关系与印象 | 持续更新 | Nemesis |
| **Legends 传说** | 反思产出的高层叙事（"港口的人叫你仁慈的傻子"） | 会压缩，**会失真** | 反思 |
| **Agenda 议程** | Loki 自己的长期意图和隐藏计划 | Loki 自己编辑 | Letta 的核心记忆 |

**值得深挖的点：**
- **认知分层。** 每条信息都要区分三个视角：**真相**、**某 NPC 相信的**、**玩家已知的**。信息不对称是诡计的燃料。
- **神话化遗忘。** 时间越久，Chronicle 越被压缩成 Legends；不同 NPC 口中的版本可以被故意扭曲。Loki 是不可靠叙述者，但真相层永远保留。
- **读档问题（S/L）。** 记忆要跟着存档序列化。❓ 读档时 Loki 的记忆要不要回滚？可以做成一个选项："神记得被抹去的时间线"，变成 meta 彩蛋或者一种诅咒机制。

---

## 7. 涌现叙事机制

1. **Sift → Amplify。** Sifter 发现部分匹配的模式 → Loki 提供"补完"的机会（不强制）→ 玩家自己选择要不要完成它。
2. **线程经济。** 每条伏笔都有"债务"，随时间上涨；债务高了 Loki 就倾向于回收。回收方式可以出乎意料，但必须扣题。
3. **Fronts 后台推进。** 阵营和威胁在后台按进度钟走，玩家不管，它们也会发生。这样世界才有"自己的生活"。
4. **回响（Callback）。** 很久以前的小事以变形的方式回来：被放过的敌人成了城主，被救的孩子成了刺客。
5. **公平诡计协议。** 任何反转都必须引用至少 N 个已经埋下的 `plant`；否则 Validator 拒绝，降级为普通的"意外"。
6. **玩家能动性守恒。** Loki 只能改变"处境"，不能代替玩家做选择；不能让玩家的关键选择失效（反 railroading）。

---

## 8. 世界观的泛化与调控

**World Pack（每个游戏 / 世界一份）：**
- `canon`：设定、不变量、禁忌（不能出现的内容）
- `tone`：基调参数
- `motifs`：母题库（这个世界里常见的故事形状）
- `verb_mapping`：抽象动词 → 这个游戏的具体实现
- `sifter_patterns`：这个类型游戏里值得关注的模式

**调控旋钮（组合起来就是"面具"）：**

| 旋钮 | 范围 |
|---|---|
| 基调 | 冷峻 ↔ 荒诞 |
| 混沌度 | 守序 ↔ 失控 |
| 干预频率 | 隐形 ↔ 显性 |
| 残酷度 | 温和 ↔ 无情 |
| 神秘度 | 直白 ↔ 晦涩 |
| 玩家主导权 | 导演主导 ↔ 玩家主导 |
| 第四面墙 | 不存在 ↔ Loki 会直接对玩家低语 |

**面具预设示例：**
- **The Trickster 诡计者**：高混沌、喜欢反转、偶尔对玩家撒谎
- **The Norn 命运编织者**：低混沌、重伏笔回收、宿命感
- **The Skald 吟游诗人**：几乎不干预，主要负责记录和传颂（适合"纯记忆 / 传说"模式）
- **The Wolf 饿狼**：高残酷、生存压力导向（接近 RimWorld 式的说书人）

同一套内核，换 Adapter + World Pack + 面具，就能挂到不同类型的游戏上。

---

## 9. 主要风险

| 风险 | 对策 |
|---|---|
| 延迟 / 成本 | 分级唤醒；T2 异步跑，结果在合适时机才投放；预生成 Beat 池 |
| 世界状态漂移 / 设定矛盾 | Proposal-Validate-Commit；Canon 不变量检查；只能用注册动词 |
| 节奏崩坏（LLM 的老毛病） | 节奏由符号层的张力曲线管，LLM 只在曲线给出的窗口里出主意 |
| 剥夺玩家能动性 | 能动性守恒规则；Beat 是"机会"不是"强制" |
| 难以调试 / 复现 | 每次唤醒的输入输出和 rationale 全量记录，可以 replay |
| 记忆膨胀 | T3 后台压缩；重要性衰减；Legends 层替代原始事件 |

---

## 10. 头脑风暴方向（需要你选）

**A. 挂在哪种游戏上？** ❓ 这决定了 Adapter 和动词表长什么样。
- A1 殖民 / 生存模拟（RimWorld、Stardew 类）：事件驱动天然契合，mod 生态成熟
- A2 传统 RPG 任务修正（Mount & Blade、Skyrim 类）：重 NPC 和任务改写
- A3 Roguelike：每局重置，但 Loki 跨局记忆，"神记得你上一世"
- A4 数字桌游 / 跑团辅助：输入输出最自由，最接近真 DM
- A5 先做一个**自研的小型文本模拟世界**当试验场，验证 Loki 的核心循环，再接真游戏 ← **我推荐从这里开始**

**B. Loki 对玩家可见吗？**
- 隐形导演（玩家只感觉"世界很有戏"）
- 半可见（偶尔低语、托梦、借 NPC 之口）
- 完全可见（Loki 是游戏里的一个角色，可以对话、讨价还价、被欺骗）

**C. 记忆的归属。** 跟存档走（每个世界一个 Loki）？跟玩家走（跨存档、跨游戏的同一个 Loki）？还是都要？

**D. 技术选型。** ❓ 语言（Python 做原型快 / TS 方便接 Web / C# 方便接 Unity mod）、本地小模型做 T1 还是全走 API。

---

## 11. 建议的下一步

1. 定下 A 和 B 的答案
2. 写 **WakeContext / DirectorDecision 的正式 schema**（JSON Schema 或 Pydantic）
3. 做一个最小试验场：10 个 NPC、3 个阵营、2 个进度钟的 tick 式文本世界
4. 跑通最小闭环：事件 → 触发 → T1/T2 决策 → 校验 → 写回 → 记忆
5. 加 Sifter，做出第一个"涌现故事"的案例，再评估效果

---

## 参考资料

> ⭐ 重点参考 [SimGrammar](https://simgrammar.com/)，详细笔记和对照 Loki 的缺口见 [kb/simgrammar.md](kb/simgrammar.md)。

- [Drama Llama: LLM-Powered Storylets Framework (arXiv 2501.09099)](https://arxiv.org/html/2501.09099v1)
- [Dramamancer (I3D 2026)](https://mkremins.github.io/publications/Dramamancer_I3D2026.pdf)
- [Open-Theatre: Toolkit for LLM-based Interactive Drama (EMNLP 2025 Demo)](https://aclanthology.org/2025.emnlp-demos.31)
- [Orchestrated Reality: LLM-Driven World Simulation (arXiv 2606.16014)](https://arxiv.org/abs/2606.16014)
- [World-State Transformations for Neuro-symbolic Interactive Storytelling (arXiv 2605.24719)](https://arxiv.org/pdf/2605.24719)
- [Riedl et al. 2008, Dynamic Experience Management](https://www.cs.uky.edu/~sgware/reading/papers/riedl2008dynamic.pdf)
- [Narrative Adherence in LLM driven Games (AAU)](https://projekter.aau.dk/projekter/files/784680954/Narrative_Adherence_in_LLM_driven_Games.pdf)
- [Survey on LLM-based Game Agents (arXiv 2404.02039)](https://arxiv.org/pdf/2404.02039v2)
- [Emily Short — Beyond Branching: Quality-Based and Salience-Based Narrative](https://emshort.blog/2016/04/12/beyond-branching-quality-based-and-salience-based-narrative-structures/)
- [Emily Short — Storylets 标签页](https://emshort.blog/tag/quality-based-narrative/)
- [Kreminski & Wardrip-Fruin — Sketching a Map of the Storylets Design Space](https://link.springer.com/10.1007/978-3-030-04028-4_14)
- [Winnow: DSL for Incremental Story Sifting (AIIDE 2021)](https://ojs.aaai.org/index.php/AIIDE/article/view/18903) · [GitHub](https://github.com/mkremins/winnow)
- [Felt: A Simple Story Sifter](https://mkremins.github.io/publications/Felt_SimpleStorySifter)
- [Kreminski 博士论文 Narrative Instruments](https://escholarship.org/uc/item/4vj649w6)
- [Mike Booth — The AI Systems of Left 4 Dead (Valve, 2009)](https://cdn.fastly.steamstatic.com/apps/valve/2009/ai_systems_of_l4d_mike_booth.pdf)
- [The Discomfort Zone: Hidden Potential of Valve's AI Director](https://www.gamedeveloper.com/design/the-discomfort-zone-the-hidden-potential-of-valve-s-ai-director)
- [Elan Ruskin — AI-driven Dynamic Dialog through Fuzzy Pattern Matching (GDC 2012 slides)](https://cdn.fastly.steamstatic.com/apps/valve/2012/GDC2012_Ruskin_Elan_DynamicDialog.pdf)
- [Lyu, Millard & Gibbins 2025 — Emergent narrative & story sifting](https://eprints.soton.ac.uk/502632/2/3723498.3723809.pdf)
- [Generative Agents (Park et al., arXiv 2304.03442)](https://arxiv.org/pdf/2304.03442)
- [Letta / MemGPT memory architecture docs](https://docs.letta.com/guides/agents/architectures/memgpt) · [Letta: Agent Memory](https://www.letta.com/blog/agent-memory)
- [Memory for Autonomous LLM Agents survey (arXiv 2603.07670)](https://arxiv.org/pdf/2603.07670)
- [SillyTavern World Info](https://docs.sillytavern.app/usage/core-concepts/worldinfo/)
- 未检索、凭已有知识引用：Shadow of Mordor 的 Nemesis 系统、Blades in the Dark 的进度钟、Dungeon World / Apocalypse World 的 Fronts、Wildermyth 的角色变迁
