# Loki · 雾港 NPC 社交互动垂直切片
## CC / Codex 开发任务、技术规格与验收标准 V1.0

日期：2026-12-26  
仓库：https://github.com/dodio12138/loki  
性质：面向真实可试玩、可复现的个人技术作品；本文是待执行规格，不代表以下新增功能已经实现。  
建议分支：`feat/fog-harbor-social-slice`（从执行时确认的默认分支最新提交创建；不得直接重写 main）。

---

## 0. 目的及不做什么

Loki 已经是外置叙事导演，而非普通聊天 NPC。此次不是从零写一套新 Agent，也不是再做一份架构设计，而是把现有运行时、雾港世界、网页版和事件溯源体系缩成一个 **5–8 分钟可以理解、有明确选择、有不同结果的社交玩法垂直切片**。用实际玩家输入、真模型实验与可追溯数据回答三个问题：

1. AI 能否在同一套游戏规则中感知玩家行为，让 NPC 作出有理由、可验证的不同行为？
2. 小模型能否只在规则允许的范围内选择叙事动作及表达，而不靠随意修改世界来制造戏剧性？
3. 跨 NPC 的关系、记忆和后果能否在刷新、重放、分叉及模型失败后保持一致？

交付优先级：**玩家体验 > 世界状态可靠性 > AI 叙事质量 > 模型规模与视觉复杂度**。游戏必须有独立于 AI 的完成路径。

不做：新通用游戏引擎、独立聊天室、无限开放世界、3D 场景、联网多人、长期大规模模型训练、商业化后端、默认调用付费 API、无边界自由文本写世界状态、用预写固定录像冒传真模型实时。不要把 Model 的文本自述当作内部真实推理；展示可核验事件依据和动作选择即可。招聘展示所需文档与公开成果分开，禁止将招聘方账号、联系方式、个人身份材料写进仓库。

### 0.1 MVP 成功体验

- 第一屏 30 秒内让玩家知道自己是谁、要干什么、如何行动、时间或机会成本是什么。
- 至少三名具有独特态度与信息边界的 NPC；同一玩家不同选择，改变后续关系、可见对话和结局。
- 存在明确的首尾：一次任务达成 / 代价性达成 / 未达成，而非无限聊天。
- 玩家点击选择即可走完，不要求学习终端命令；可选自由输入增强表达，但不承担正确通关的唯一职责。
- Offline 无需模型与密钥，Replay 具可见标识；有真实模型支持时可选择 Live；三者禁止混称。

## 1. 现存仓库审计与可复用边界

本规格编写时只读检查了默认分支 commit `2fdcb8a562e6f65793aaec600ce1c27796274a4b`。以下仅说明该版本可见代码与已有文档记录，执行时必须重新确认 HEAD、分支、未提交改动、实际测试及当前项目规则，不以本文覆盖后续实现。

| 现存模块（已见源码） | 用途及本次改动原则 |
|---|---|
| `src/loki/protocol.py` | Event、VerbSpec/Call/Receipt、HostAdapter、WakeContext、Beat、Decision、Reflection、动态严格 schema；继续作为接口，不复制协议。 |
| `src/loki/core/runtime.py`、`brain.py`、`prompts.py` | observe → build_wake → Brain.run → Validator → commit；T0规则、T1/T2模型、T3反思已有路径。新候选策略只在新切片启用，保留原自由提议与回放。 |
| `src/loki/core/validator.py`、`triggers.py`、`memory.py`、`sifter.py` | 动词校验、触发门控、分层记忆、故事模式、线程/闹钟预算。优先复用现有纪律。 |
| `src/loki/host/world.py`、`sim.py`、`adapter.py`、`verbs.py` | 原宿主的权威世界、确定性游戏规则、NPC关系/信念/日程、物品、flags、动词；切片是宿主规则的一个模式，不在前端模拟第二份世界。 |
| `src/loki/host/session.py`、`core/journal.py`、`core/trace.py` | JournaledPolicy 记录玩家决策，Session.step 将 Loki 输出同 tick 送达并写摘要；ReplaySource、分叉、因果链不能被新玩法破坏。 |
| `src/loki/host/case.py`、`case_play.py`、`packs/cases/lighthouse.json` | 灯塔密室已存在，可参考剧情数据、目标、提示、结局及动作。它是已有命案模式，不是本次新增的社交场景；原入口必须保留。 |
| `src/loki/web/game.py`、`web/server.py`、`web/static/index.html` | 已有终端网页、WebGame、GameHost、线程交接和命令入口。尽量增设独立切片视图/路由，利用同一个 Python Session；无需 React 或新服务器框架才能完成 MVP。 |
| `src/loki/backends/{base,mock,llama,deepseek,claude}.py` | 统一后端；真实模型必须通过已有或兼容的结构化协议，Mock 能离线运行。 |
| `tests/{test_loki,test_replay,test_threads,test_case,test_web}.py` | 验收先保护已有测试。不可删除、跳过或改宽断言来隐藏回归。 |

**仓库已具备的网页运行方式：** `loki web` 默认 DeepSeek 且默认命案 case lighthouse；对无凭证部署必须显式使用 `--backend mock`。当前服务绑定 127.0.0.1，GameHost 同时只运行一局，尚不能当公开多人部署使用。现有 HTTP 接口 GET /api/state、POST /api/cmd（{line}）、POST /api/new（{seed,mask}）应保留兼容。现有 WebGame 的推进会等待模型返回，因此新切片必须解决等待状态、超时与重置并发问题，不能仅加一个 loading 动画。

### 1.1 历史证据（项目文档中记录，需重新跑基线，不伪装成本轮结果）

取自 [docs/01-testbed.md](https://github.com/dodio12138/loki/blob/2fdcb8a562e6f65793aaec600ce1c27796274a4b/docs/01-testbed.md)，其顶部及末尾有旧状态文字，以带日期的实测段与当前源码为准。

- Mock：240 tick（10 游戏日）、35 条模型决策、243 条玩家输入，重放的 240 个世界/Loki 摘要完全一致。
- Qwen3-1.7B Q8_0（Intel i9-9980HK、32 GB、llama-cpp-python 0.3.37 的记录）：47 次严格 schema 合法输出，0 次降级，但 37 个 Beat 中仅保留 3 个（8%）；平均延迟 35.4 s，最长 72 s；无模型重放约 0.13 s，约节省 28 分钟再次推理。
- 问题：复刻 few-shot 样例、闹钟连锁、忽视真实玩家事件。已有线程及闹钟阀门；修改后同日志首个分歧 t32。
- 文档同时已有 DeepSeek flash 试验（不同后端、条件和时点不能直接混合统计）：线程阀门修复后 Beat 保留率约 88%、平均延迟约 7.5 s、有一次降级。历史数字不是本轮产品指标，也不是招聘方实际验收。

本轮优先验证原文提出的 **枚举候选 + 小模型选择与润色**，不以更大模型掩盖坏设计。无需一开始重训模型；若后续数据可用于 SFT，应另立实验，不在本次验收范围。

## 2. 玩法方案：雾港 · 最后一班船

### 2.1 故事与场景（新增设计，待实现）

大雾将至，旅人必须在最后一班船离港前取回一份遗失的货运凭证，或寻找其他合规登船方案。道具和真相由宿主规则确定；不是查谋杀案，也不是无限自由聊天。核心是 **信任、消息交换和有限时间下的取舍**。

沿用雾港资产与角色 ID：港口 harbor、集市 market、锚与灯酒馆 tavern；角色海尔格 helga（港务长，按规则办事）、米拉 mira（酒馆女招待，愿协助熟人但谨慎）、皮普 pip（街头孤儿，掌握有限观察信息且需要信任）。其他角色可在背景存在，但不进入 MVP 的任务指引。切片可通过初始日程覆盖保证这三个角色在关键回合可接触，绝不偷偷修改原沙盒角色设定。角色初始事实与线索为新场景数据，并非原仓库既定故事。

| 角色 | 自己掌握的事实 / 动机 | 可互动 / 限制 |
|---|---|---|
| 海尔格 | 船期、凭证核验规则；无权知道谁在何处捡到物品 | 说明规则、核验已持有凭证、确认有证据的替代方案；玩家没交付凭证则不能直接认定已完成。 |
| 米拉 | 知道凭证曾在酒馆，可辨认归属信息；不知道皮普私下观察的全部经过 | 根据态度提供帮助、引荐、公开部分信息，不能凭空创造道具或提前透露只给皮普的事实。 |
| 皮普 | 看到真实物品所在处或能够提供真实线索；可能对陌生人戒备 | 受到帮助/尊重时转变关系并分享观察；拒绝或被冷落不等于永久软锁。 |

推荐目标：12 个有意义的行动回合，关键决策每次耗费 1 tick，查看地图/日志/背包/帮助不耗时；不设现实秒级倒计时。起始时刻和行动成本必须在实测后调平；玩家任何时刻可看剩余回合。若现有日程与设定冲突，调整这个切片的初始化数据或日程，而非修改整个宿主时钟。建议准备 2–3 条最短可行通关序列，每条 ≤8 消耗回合，留出试错时间。

### 2.2 玩家循环及分支

- 观察（不耗时）→ 选择移动、交谈、帮忙/交换线索（耗时 1）→ 规则推进并出事件 → Loki 在相关触发后选候选动作并给出角色反馈 → 看见关系/线索/剩余时间变化 → 再选择。
- **信任路径**：主动帮助皮普 → 关系改善 → 信息来源明确的交谈 → 去对应位置调查凭证 → 向海尔格核验。
- **规则路径**：先询问海尔格规则、调查酒馆和集市已有线索 → 使用真实证据核验。低信任也可完成，让社交不是唯一解。
- **代价路径**：在错过主线索时，通过规则确定的正式替代手续或支付明确代价争取登船；资源消耗实际记账，最终说明代价。
- **失败路径**：反复无关行动、拒绝帮助或超过时限 → 机会用尽；清楚解释失败原因而非强行救场。
- **重逢/回响**：同一 NPC 之后至少有一次依据先前玩家行为的不同反应；另一 NPC 只能在目击/合法消息传播后知道这件事。信息传播产生 Event，不能靠模型“知道剧情大纲”跳过传播。

具体台词、关系阈值、道具和替代手续由内容实现前先产出决策表，必须在自动测试中可枚举。建议关系分段：< -0.15 冷淡，[-0.15,0.15] 中立，>0.15 友善；沿用现有态度展示。不可用在 UI 伪造“信任上涨”，以真实 World 为准。好友状态与信念应避免包含后台隐私/真相。两种有效决策若仅仅改变措辞、状态和后续均不变，则不算两条玩法分支。

### 2.3 数据权威性

- 使用宿主 `World.flags`（String → String）、`clocks`、`items`、`relations`、`beliefs`、`belief_causes`、`known_events` 保存场景状态，命名带 `social.*` 前缀及稳定 ID。场景配置、玩家输入和候选生成均要可复现。
- 示例：`social.goal`、`social.ending`、`social.receipt_verified`、`social.deadline_tick`；具体实现用类型化 helper 统一解析（旧 World.flags 仍是字符串）。道具位置/持有人仅由宿主动作变更。绝不允许模型直接 set_flag 修改任务成功、时间、库存或真相；候选生成只发本轮允许的动词/参数。
- 权威层固定现实（canonical facts）、NPC 观点/谣言（subjective beliefs）、玩家已见信息（player-known）分别建模。台词可能带有不确定语气，但不能凭空提供新可验证事实。NPC 所说内容的语义证据应关联事件 ID 或预设事实 ID。
- `src/loki/packs/social/departure.json` 等路径是建议，不是已经存在的文件。最终以实际目录及现有 WorldPack 结构为准，源代码中应有单一数据来源；写出场景 schema、版本、校验及缺失实体错误。

## 3. 端到端架构

```text
       玩家网页：任务状态 / 场景 / NPC / 日志 / 选择
                              |
                     command / session snapshot
                              v
        WebGame + GameHost：串行命令、等待、只读视图
                              |
                              v
        Session.step() -> Simulation -> 宿主 Event + 世界状态
                              |
                    Loki.observe / triggers / sifter
                              |
                     build_wake / WakeContext
                              |
          [Host facts] + [NPC knows] + [事件] + [预算]
                              |
                     Candidate Generator（新增）
                              |
                0–6 个合法、有因果依据的候选动作
                         /                 \
                 Rule / Mock             Live LLM
                        \               /
                    严格选择 schema / 约束表达
                              |
              materialize Decision -> Validator -> commit
                              |
         receipts + events -> Journal、wakes、状态摘要、trace
                              |
              玩家看见状态反馈；开发者看见证据链
```

约束：现有 T0/T3 策略保留；切片 MVP 优先在 T1/T2 的 `player_probe` 或明确相关玩家事件触发候选模式。无需对所有 T0/T3 重做。无合法候选时可选择 no_op，不强迫导演“每回合一定说话”。墙钟计时、模型耗时只写诊断字段，不进游戏摘要或确定性 RNG。世界状态只在游戏线程提交。

### 3.1 新增模式接口（提议，先与源码核对）

在 CLI / RunConfig 增加切片模式，例如 `--demo departure` 与 `--narrative-policy candidates|free|rules`，对现有 `run/play/web/replay/fork/stats/trace` 语义保持兼容。新字段采用默认值且只在切片路径参与逻辑；旧 journal 的摘要不能因新增空字段变化。若确需修改协议版本/存档格式，保留 v1 读取器或迁移工具，提供历史 fixture 证明原回放不退化。严禁无提示把旧日志重放成新玩法。

现有 `Session.over` 仅检查命案结局；新增切片结束条件调用同一权威 Session，使结局之后不再耗时或产生奖励。

建议模块：
- host：`social.py` / `social_play.py`（加载新场景、初始化、合法玩家动作、目标/结局规则、事实可见性，复用 Simulation.emit）。
- core：`candidates.py`（纯函数枚举候选）、`candidate_policy.py`（选择与 Decision 适配）、现有 Validator（复用并增加切片 profile）。
- web：`/demo` 页面或 `web --demo departure` 的静态视图、最小适配，不阻断原终端模式。若静态资源目录需要新映射，限定白名单，禁止任意路径读取。
- eval：独立 `scripts/eval_social_slice.py`（建议），fixtures 和报告。不要将评测逻辑写进发布 UI。

## 4. 候选动作与小模型设计

### 4.1 候选枚举输入输出

输入：`WakeContext` 加宿主只读事实视图、可见事件/当前人物、文本预算、已用候选（以状态派生）、明确的场景配置与候选策略版本。相同 输入 + 种子 + 策略版本必须产生相同、稳定排序的候选。默认生成 0–6 个，且包含可选择的 no_op（算入上限）。

建议新增数据对象（仅接口示意；不要与原 `Decision` 混淆）：

```json
{
  "candidate_set_id": "w0008:departure-v1:<stable_hash>",
  "wake_id": "w0008",
  "world_tick": 5,
  "candidates": [
    {
      "id": "share_observation_pip",
      "kind": "reveal",
      "requires": ["npc:pip:present", "relation:pip:threshold_met"],
      "source_event_ids": ["e00012"],
      "public_fact_ids": ["departure.pip.observed_receipt_location"],
      "action_plan": [
        {"verb": "npc_say", "args": {"npc": "pip", "line": "<rendered>", "tone": "hesitant"}}
      ],
      "allowed_dialogue_facts": ["departure.pip.observed_receipt_location"],
      "fallback_line_id": "departure.pip.share.v1"
    },
    {"id": "no_op", "kind": "no_op", "requires": [], "source_event_ids": [], "action_plan": []}
  ]
}
```

注意：实际原 BeatKind 有 reveal、twist 等但不存在 no_op；no_op 是候选层概念，必须 materialize 为空 `Decision.beats`，不能伪造原 VerbCall。原 Validator 对 reveal 的 plant 引用等限制必须尊重：若没有合法旧线索，改用 setup/callback 等符合真实语义的 BeatKind，或由宿主处置证词；示例 ID/事件均为虚构接口样例。所有候选经 precondition 过滤，生成动态 schema 只放行当前集合的 id；复用 Pydantic 严格校验，候选不自行产生世界修改。

模型只返回十分短的选择与表达：

```json
{
  "candidate_id": "share_observation_pip",
  "dialogue": "（符合已知事实和人物语气的简短中文）",
  "tone": "hesitant",
  "cited_event_ids": ["e00012"]
}
```

- candidate_id 必须为本轮 enum；cited_event_ids 必须是该候选已知、允许引用的集合子集；不得输出任意动词、关系分、道具 ID、后台指令。
- 重要事实由模板/确定性槽位渲染；自由文本只允许不改变事实的情绪、措辞、语气修饰。若无法稳定校验语义，降为模板文本（不要凭一个同一模型自评声称“绝不幻觉”）。原装完整 Decision 的 schema 仍可用于对照组。
- 不把其他 NPC 的秘密或完整真相直接传给本轮角色表达模型。小模型上下文以候选+相关事实+人物短档案为主，剔除 few-shot 可照抄细节。候选生成不调用模型。
- 拒绝重复信息、重复开线程/重复给予物品；使用稳定语义键及已提交事件，允许有意义的重提（如主动追问）。保留现有预算阀门。
- 合法候选可能在第二次校验时已失效：动作提交前核验 tick/状态、实体在场与关系、已观察证据、资源、重复奖励；失败时不部分提交。如原 Validator/adapter 不能实现原子性，MVP 优先限制每个候选最多一个产生状态的 host 动词，多个纯叙述动作可合并，或实现预检与事务边界并测试。
- 模型可用明确 no_op，no_op 算正确抉择之一，不能作为全部通过的作弊路径。真正有意义的相应触发应有可衡量响应。

### 4.2 三种策略（公平比较）

| 策略 | 主体 | 运行模式 |
|---|---|---|
| Rules | 纯规则选候选及模板表达 | 离线保底；玩家可正常完成 |
| Free | 当前传统 Brain 直接提议 Decision | 保留原机制，实验对照；同一场景/合法动作/预算，绝不放宽规则换高分 |
| Candidates | 规则列候选，小模型选择、可选润色，生成标准 Decision | 本轮重点；真实模型产生的选择、文本、降级分别记录 |

默认交付 Rules（可离线）。真模型 Live 通过现有 llama 后端或已有受支持后端；优先能在本地运行的 1.7B GGUF，不要求重新下载权重或支付模型费用。无可用权重、算力、授权时如实记录 Live 尚未验证，不能用纯规则冒充。可带已验证真模型日志以 Replay 模式演示；若没有真模型日志，标明纯 Mock 记录。大模型仅作为可选对照，不强制使用网络。

### 4.3 日志及回放兼容

现有 Brain._call 在 Validator 前把规范化 Decision 写入 `journal.jsonl`，ReplaySource 直接恢复 Decision，不调用模型。新候选策略仍把 materialized Decision 在 Validator 前记入现有 model 行，确保同版本重复播放语义一致；候选集/选择、候选策略版本、raw 结构化输出（脱敏、限长）、材料化前后摘要、模型版本、温度/seed 等记录在 wakes 或独立 eval sidecar。若需要修改 journal 行 schema，使用向后兼容读取，版本化；切片场景 ID 和配置必须在 header 或确定性等效机制中固定。

不记录私有推理链；记录候选理由（规则命中、事实来源、玩家事件）、拒绝码与回执即可。Journal 为权威的 append-only 记录；不要将回放后的输出覆盖原日志。场景版本与代码 commit 都要记；更改规则后首次不一致是回归定位证据，而非“重放通过”。

## 5. 玩家视图及开发者诊断

### 5.1 网页最小体验

沿用项目静态页面技术和复古雾港视觉，避免机理解释占满首屏。优先真正 5–8 分钟能玩，视觉得体。

```text
┌ 雾港 · 最后一班船   任务进度 / 剩余 X 回合    设置 ┐
│ 场景：港口     小地图：港口 | 集市 | 酒馆          │
│ NPC 角色卡：海尔格 [中立]  可交流 / 其他角色位置     │
│                                                     │
│     场景/角色反应 + 对话文本（新增内容滚动）           │
│     玩家行动：「帮皮普找线索」→ 皮普稍微放松           │
│                                                     │
│ [交谈] [查看线索] [帮助/交换] [移动]                │
│ 可选短文本输入 / 不支持的话题说明                    │
└ 日志/线索   背包   [开发者视图]   当前模式：Offline ┘
```

- 第一屏目标、一条新手引导、可见合法操作。按钮选项以实际服务端状态生成，不在客户端猜测隐藏条件。点击非法动作不消耗时间；合法耗时动作一次且仅一次；连续双击禁用/幂等；刷新不推进世界。中文默认，后续英文/国际展示建议用本地化字典；不使用机器翻译改变角色逻辑。
- 场景中玩家实际看见什么由 witness/known_events 屏蔽。开发者视图默认折叠，切片结束后或显式打开才显示诊断；玩家正常视角不泄露未公开真相或后台提示词。
- 关系可用“冷淡/中立/友善”显示而不必公开精确分。日志说明玩家的行动是否产生反馈；失败结局解释实际状态，不用模型凭空写一段解释。
- 桌面 1280×720 和手机 390×844 至少可用（移动端可纵向滚动）；最大 2 个常驻主区；键盘操作、可见焦点、文本不裁切。重要提示不要仅靠颜色。
- 现有 “导演 开/关” 保留并与新增开发者页协调。技术页显示：触发 event → 候选列表/过滤码 → 选择 → Validator 结果 → VerbReceipt → 新事件/状态差分。可复制 event id、进入 trace、下载脱敏本局报告。区别“结构合法”和“实际执行通过”。

### 5.2 命令与等待契约

现有 GET /api/state、POST /api/cmd、POST /api/new 仍工作。新增切片 API 的具体路径执行前可调整，建议对 `session_id`、`revision`、`command_id` 明确：

```text
POST /api/demo/command {session_id, expected_revision, command_id, action_id, target_id?, text?}
 -> accepted/pending OR rejected(stale/invalid/busy) ; 不得重复执行
GET /api/demo/state -> {session_id, revision, tick, objective, time_left,
    visible_npcs, available_actions, transcript_delta, inventory, clues, relations,
    mode, pending?, ending?}
GET /api/demo/diagnostics -> 明确授权的调试数据/脱敏日志摘要
POST /api/demo/new -> 新 session_id；结束/废弃旧 job；不串局
```

推荐沿用 GameHost 的锁与 WebGame 单游戏线程，新增短请求/轮询方式；等待模型时应快速给出 accepted + pending，避免 HTTP 卡住 35 秒。一次动作仅有一个 pending 提交权；重复 command_id 返回同状态；expected_revision 不符拒绝，不静默执行旧输入。设置可配置模型截止时间（目标 8–12 秒，先测真实机器）；超时后明确显示使用规则回应且同一个 tick 仅提交一次。迟到结果必须丢弃，不能改写后续或新局。若后端原生不可中断，应隔离工作进程或其他可控资源边界；禁止无限堆积线程或假称已经取消。新局、退出及服务器关闭必须能回收 pending 资源。模型起冷启动单独标识，不算正常交互延迟。不能为了表面低延迟伪造“AI 正在生成”或把全程 Mock 标成 Live。

部署：默认本地 127.0.0.1、无外网；多人公共体验后续另作隔离/限流/安全审查，不直接暴露现有单局服务。静态可分享的成果可用经验证日志回放 Viewer（标记 Replay），若真要公开实时，提供独立用户会话、预算与授权方案，不在本轮擅自部署。

## 6. 开发阶段与任务拆分

执行原则：每阶段由主 Agent 先审查再规划，定好契约与依赖后才并行。独立子任务允许安排 Agent，但主 Agent 负责整合；测试者不得为通过而调整验收阈值，主 Agent 不自行宣称独立审核通过。无可用的独立 Agent 时，明确记录第二遍检查由同一 Agent 完成。

| ID | 任务及依赖 | 交付 | Gate |
|---|---|---|---|
| M0 | repo audit（先独立执行）：读 README、docs、AGENTS 及实际文件；git status、记录 HEAD；运行基线测试并保存命令/输出；确认现有 lighthouse、web 的最小路径。 | docs 下一页 baseline、模块地图、已知问题；建立分支、验收任务表。 | 旧代码结果可复现；基线失败先定位，不掩盖。 |
| M1 | 宿主场景/数据（依赖 M0）：设计事实表、时间与关系门槛、初始化配置、三条路径和结局。新增玩家动作及场景重复/非法边界测试。 | 可纯 CLI / 测试脚本跑通的场景、确定性数据、可见事实投影。 | Offline 3 条可达路径 + 失败路径，无死锁，无非法状态。 |
| M2 | 候选策略（依赖 M1 数据契约）：实现候选生成/动态枚举、事实投影、ActionPlan 材料化、模型降级、回放兼容，增加单元和集成测试。 | Rules/Free/Candidates 三策略可切换；reason code/事件链；模型日志。 | 规则一致性、候选可追溯、超时/恶意输出均安全。 |
| M3 | Web UX（M1/M2 接口冻结后可独立并行开发页面）：界面、按钮/状态、异步命令、等待与错误、诊断与结局。 | 网页 Demo（当前宿主），手机/桌面走查；不动旧终端。 | 无需说明文即可完成一局，命令串行且刷新可靠。 |
| M4 | 自动评测及独立审查（M1 先实现 fixture，可与 M2/M3 并行）：固定种子、脚本策略、受控 wake fixture、回放测试；真实模型实验与日志；可玩性测试。 | 原始日志、指标脚本及 Markdown/JSON 报告、缺陷清单、修复前后对照。 | 验收矩阵（§7）逐项有证据；无模型则 Live 标 BLOCKED。 |
| M5 | 发布与招作品展示（依赖 M4）：更新 README、最小运行说明、演示截图或录屏、案例卡、自查。 | 独立 demo 启动命令、source/测试、Demo/Replay 标识、release notes 与简短证明链。 | 新电脑按文档可启动；不夹带密钥、个人信息、模型许可不明内容。 |

推荐分配：主 Agent（架构/整合）、Gameplay Agent（M1）、AI Runtime Agent（M2）、UI Agent（M3）、QA/Eval Agent（M4）。M1/M2 优先定 host 事件协议与 schema 后再让多个代理写文件；避免同时修改 runtime.py、session.py。以 git diff/测试结果合并而不是多个 Agent 轮流“说做完了”。阶段每完成一次 commit；仅当前开发分支，未经用户明确指示不 push、不开 PR、不合并 main、不外发作品。

## 7. 验收矩阵（P0/P1/P2）

P0 为发布本地可玩 Demo 的必要条件，P1 为作品质量和真模型可证明性，P2 为后续增强。每条标 PASS / FAIL / BLOCKED / NOT RUN，附测试命令、commit、数据路径、观察结果。下面数字是工程目标/门槛，而非已经实现的结果。不可事后挑选成功运行、用人工演绎替代测量、改分母掩盖失败。

| 编号 | 优先级 | 验收条件 | 证据 |
|---|---|---|---|
| A01 | P0 | 环境依赖安装后默认离线运行，无 API key、无外部模型网络请求；旧 tests 全通过（原基线失败有说明和修复结果）。 | 新建 venv 命令记录、pytest 全量结果。 |
| A02 | P0 | 同初始 seed 的脚本覆盖信任、规则、代价、超时四类结局；至少两条策略在同 seed 导致不同状态与终态。合法动作无负库存/重复物品/越界态度。 | 四个完整 run 日志，逐项断言，至少 10 seed × 4 策略运行。 |
| A03 | P0 | 每个 choice 真实触发事件；复访反馈引用此前事件或事实（不只是前端固定台词）。未知线索在无见证/传播前不可读；远处、死亡、未在场 NPC 不得响应；信息传播有来源。 | 角色事实断言、event/witness 与 trace；至少 10 个正例 + 10 个负例。 |
| A04 | P0 | 100% 候选 ID 来自当轮集合；不合法候选、伪事件、越权 state/set_flag、重复奖励、提示注入、陈旧状态全部拒绝，至少 20 个故障输入。可用的合法安全 fallback；候选输出必须经原 Validator。 | pytest 参数化用例、rejections、receipts。被拒绝不改变权威状态。 |
| A05 | P0 | 新局结束可回放：4 条核心脚本 × 10 seed，每条全部 tick 世界/Loki 摘要一致；验证 replay 后端调用计数=0；分叉到指定 tick 前摘要完全一致，合法不同选择从之后才可能分歧。旧未改场景 replay 通过。日志篡改可定位第一个差异。 | journal、digest diff、backend spy、fork 测试；基线 fixture。 |
| A06 | P0 | 非耗时指令和网页刷新 tick 不变；双击/重复请求只执行一次；进行中的重置/超时不会让迟到响应进入新局；错误请求可恢复；不会无限增长 pending。 | 浏览器/接口并发测试；模拟慢后端、异常、过期任务。 |
| A07 | P0 | UI 清楚显示目标、剩余机会、3 名关键 NPC、至少 1 个合法下一步、结束原因；在 1280×720 和 390×844 走查，无溢出/遮挡，键盘可玩，诊断面板不泄漏默认玩家未知真相。 | 2 种屏幕截图、端到端录像或操作序列；独立 UI checklist。 |
| A08 | P0 | 规则离线模式 40 局无崩溃/软锁；有模式标签，README 新手可直接启动；不会误显示 Live。失败/模型不可用/非法动作有明确解释，不强行变结局。 | headless 测试、无 key 实机操作。 |
| A09 | P1 | 真模型至少跑 30 个固定 Wake fixture（含无动作、复访、矛盾/越权、信息传播），另跑 3 个 seed × 2 条完整交互路径；Free 与 Candidates 同模型、版本、输入、设置、预算。保留拒绝和降级；Candidates 目标有效 Beat 保留率 ≥70%、且相比同场景 Free 有明确改善；若未达到如实 FAIL 分析。 | 原始命令、配置、wakes、journal、指标 CSV/JSON；每种模式分母和 sample size。 |
| A10 | P1 | 真实玩家决策反馈：持有关联证据的有效候选触发中，相关反馈覆盖 ≥80%，且无证据事实泄漏（测试集）。角色一致性由人工盲评至少 20 组对话，每组上下文及评分清单明确；目标 ≥85% 无严重矛盾；如无人独立评审标 BLOCKED。 | 客观规则测试、匿名盲评表；两位评审可行则记录分歧；真人与脚本日志分开。 |
| A11 | P1 | 记录首响应 P50/P95、完整回合 P50/P95、超时降级率、模型耗时、输入/输出 token；Rules 建议 P95 ≤500ms（本地实测硬件）；Live 目标 8–12 秒内返回正常或明确降级（UI 确认目标 ≤200ms），不以把所有请求立即 fallback 冒充高效模型。另报实际有效 Live 率。 | 带硬件/负载/冷启动等信息测量；CLI 核心和 UI 分开。 |
| A12 | P1 | 3–5 名真实未玩过用户（若能合法获得自愿参与）独立试玩，目标 80% 在 30s 内理解任务、5–8min 可完成至少一条路线；记录实际人数、时长和问题，不声称大样本留存。无人则只交付模拟测试，不填造数据。 | 匿名记录、脚本与真人分开、反馈→具体改动。 |
| A13 | P0 | 一键/短命令启动；附简短说明、30–90s 实际演示、截图、可公开脱敏日志、回放/统计命令与许可证检查；不暴露机密、密钥和完整用户输入。 | 发布包检查、README、可重复执行的证据链接。 |
| A14 | P2 | 第二张社交场景 Pack 或更多角色、多日连续记忆、英文界面、轻量模型量化或蒸馏；不影响 MVP。 | 独立后续任务。 |

### 7.1 评测方法及指标定义

先固定 `eval_manifest.json`：commit、场景/策略/fixture version、seed 列表、每次运行模型文件 SHA（可用则记录）、量化、后端、temperature、输出预算、CPU/GPU、线程、是否联网、并发、截止时间。使用固定 seed 11/17/29 等 10 个种子；可由 manifest 具体声明，禁止看完结果再更换。测试集与用来调整模板的开发集分开。

**两种比较都要有：**
- 固定 Wake fixture：相同场景状态、事件、事实和合法动作集合，分别交给 Free / Candidates / Rules。只改变输出/决策策略，衡量是否正确回应；Free 的上下文包含同等信息，而不是人为刻意给少。
- 完整玩家轨迹：固定策略脚本和 seed，记录模型导致的轨迹分叉、终态与成本。轨迹分叉后不假装状态还相同，因果差异用 trace 呈现。

| 指标 | 明确定义 |
|---|---|
| 格式合法率 | 结构化原始输出通过 schema 次数 / 实际模型尝试次数；重试次数和降级另报。 |
| Beat 保留率 | 原始提议中被 Validator 保留的非空 Beat / 原始提议的非空 Beat；同时报总数与实际 commit 成功回执。no_op 不进该分母，其数量和正确率单独报告。不把候选列表长度当原始提议数。 |
| 模型参与有效率 | 模型产生有效选择且由其落地（含模型合理 no_op）的唤醒 / 所有计划调用模型的唤醒；超时、降级、拒绝分别记录。 |
| 相关反馈覆盖率 | 应有反馈的 fixture 中至少有一个依据该事件且实际送达的相关反馈 / 应有反馈 fixture 数；无反馈正确的 fixture 单独统计。 |
| 世界一致性 | 规则约束违反、非法状态提交、未授权信息泄漏各自计数；目标 0（只对测试覆盖范围负责）。 |
| 角色一致性 | 人工匿名看同等上下文，逐条核查身份、已知事实、先前承诺/关系、玩家行动回应、语气；技术可做人审 0/1/2 等级，不将模型自评视为独立真实人评。 |
| 重放一致性 | 所有记录 tick 中 world + loki 摘要同时匹配的数 / 总数；记录 first divergent tick。 |
| 性能 | 输入→确认、输入→实际展示、模型推理、回放墙钟耗时；报告各 P50/P95/样本量及硬件，包含超时和冷启动说明。 |

测试至少覆盖：关系跨阈值、重复道具、拒绝交易、未知秘密/谣言传播、合法 no_op、无关/注入话题、NPC 不在场、耗尽机会、超时、无权重、结构错误、疲劳复访、重复 HTTP 请求、刷新、重置、旧日志 roundtrip、真模型日志回放。失败均纳入指标，不要过滤。

## 8. 执行与验收命令

### 8.1 现有仓库命令（执行前核对 --help）

```bash
git status --short
git branch --show-current
git rev-parse HEAD
# 已有未提交改动不动，先说明并选择安全 worktree/分支
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest -q tests
.venv/bin/loki run --backend mock --ticks 240 --mask trickster --seed 7
.venv/bin/loki web --backend mock --case lighthouse --seed 11
# 原无命案雾港
.venv/bin/loki web --backend mock --case "" --seed 11
.venv/bin/loki replay <run_dir>
.venv/bin/loki fork <run_dir> --at 100 --mask wolf
.venv/bin/loki trace <run_dir> --type npc_line
.venv/bin/loki stats <run_dir>
```

注意：用真实命令替换 <run_dir>，先读取该 run 区间再决定 fork tick。Windows 通过 .venv/Scripts 等实际环境对应路径。不要假设当前安装了 uv 或 llama-cpp-python；在可用环境中使用已有项目命令，即使 X 无法运行也要记录原因。

### 8.2 本次目标新增的命令（示意；必须实现后验证，不能说当前已支持）

```bash
.venv/bin/loki web --backend mock --demo departure --narrative-policy rules --seed 11
.venv/bin/loki web --backend llama --model-path /path/to/authorized.gguf \
  --demo departure --narrative-policy candidates --seed 11
.venv/bin/python -m pytest -q tests
.venv/bin/python scripts/eval_social_slice.py --manifest eval/social_manifest.json --mode offline
# 真实模型运行需已有许可、权重、算力、凭证；参数由实现的 --help 定义
.venv/bin/python scripts/eval_social_slice.py --manifest eval/social_manifest.json --mode live
.venv/bin/loki replay <social-run>
.venv/bin/loki stats <social-run>
```

有权重访问但模型部署失败时，保留完整错误及 ModelBackend 的可恢复路径，完成 Offline 与可回放测试，其余 Live Gate 标 BLOCKED。不得默认下载大模型、使用任何隐私/付费账户凭证、公开服务或外发消息。

## 9. 交付物与作品集案例格式

仓库建议产物（可根据既有约定调整）：
- `docs/social-slice/design.md`（设计决策、系统边界与数据 schema）
- `docs/social-slice/implementation-plan.md`（M0–M5、依赖、状态）
- `docs/social-slice/acceptance.md`（A01–A14 与逐项证据结果）
- `docs/social-slice/evaluation.md`（基线，实验方法，原始数据索引与已知局限）
- `eval/social_manifest.json` + 脱敏 fixtures + 指标脚本 + 样本日志（大文件忽略、可验证摘要；不提交实际 API key/模型权重或隐私日志）
- `README.md` 明确列出雾港原版、灯塔密室、社交切片三个入口及 Rules/Live/Replay 区别；License 原 MIT 及外部依赖/素材署名不得删除。
- 截图：玩家目标页、NPC 回响、事件溯源诊断、结局；短视频展示同一事件不同选择以及 trace。若录屏无环境就输出截图/操作脚本并标明视频待用户录制。
- 项目案例一页：问题→取舍→架构→可玩分支→实际验证→局限→下一步。不要以 token 数/项目数量替代玩法价值。

推荐招聘展示顺序（实现并验证后才可用）：
1. 30 秒：体验目标与一段真实 NPC 反馈。
2. 30 秒：改变玩家先前动作，观察不同关系和后果。
3. 30 秒：打开事件 trace，展示选择受规则约束；在模型失败时说明 fallback；对照评测结果。
4. 一页证据卡：本地运行硬件、实际模型、多少次试验、合法/相关/保留率、真实玩家反馈（如有）、回放一致性；任何概念/未验证部分单列。

对外叙述建议：既不是“我做了一个聊天机器人”，也不是“我让小模型无所不能”；而是「我把语言模型当作游戏中受约束的叙事选择器，玩家行动和宿主规则维护真实状态；我用候选集、校验、事件溯源来实测互动质量和失败恢复」。如果评测只达成 Offline，写“实现并验证规则切片，真模型对照待验证”；如果真模型通过，才补充真实结果与链接。

## 10. 给 Claude Code / Codex 的起手式（直接复制）

> 你是 Loki 仓库的主开发 Agent。请先完整阅读本任务书，进入 https://github.com/dodio12138/loki 对应的现有本地仓库，不要另建同名引擎或从零重写。目标是实现「雾港·最后一班船」NPC 社交互动垂直切片，以游戏规则约束 AI，让玩家的社交行为真实影响关系、可见信息和结局；并提供可追溯、可复现的证据。不是给我写另一份空泛计划，也不是用 Mock 冒充模型。
>
> **第一轮先思考、审计，不立刻改代码。** 读取 AGENTS.md（如存在）、项目文档、实际源码、当前 git HEAD/状态和 tests。确认已有 terminal WebGame、灯塔密室 case、Session/World/HostAdapter、Loki T0–T3、Validator、journal/replay/fork/trace 的边界。运行现有测试、保留日志，列出不一致/过时文档、可复用模块、风险、最小改动路径和数据契约。对本规格与现存代码冲突的地方，以真实实现及验收目标为准，明示调整依据；不要编造文件、接口、已验证模型。
>
> 之后创建安全开发分支 feat/fog-harbor-social-slice（若已存在使用合适独立 worktree / 继续分支，保留用户改动）；将 M0–M5、A01–A14 写入仓库任务/验收文件，锁定候选协议和宿主事件后进行工作。若支持子 Agent，分工为 gameplay、AI runtime、web UX、QA/eval；要求子 Agent 只修改约定相关模块；主 Agent 负责契约、整合、回归检查和决策记录。没有独立 Agent 则逐阶段实现并注明评审方式。每阶段在测试通过/失败记录清楚后 commit 到当前分支。
>
> 先交付可玩的纯 Rules 完整路径、已有日志的 replay，再实现候选选择策略、真模型 Live（有本地可用、获准权重时才运行）、监控、界面。第一阶段确认实际命令，然后自主继续，按本规格完成全部可执行项。离线功能不可依赖真模型。真实模型无法运行、没有真人或无法录屏时，明确写 BLOCKED 并完成不依赖它们的所有 Gate，而非声称全验收通过。保留原默认模式和旧存档/重放，不删除失败测试。所有新增数值基于真实可复现实验，写明分母和硬件；不要把历史 8%/35.4s 与新实验混为一谈。
>
> 开发时优先使用仓库现有依赖与协议。如果必须增加依赖，比较至少一种已有方案与最小自实现，说明理由。在玩法层用 host facts/事件，模型只选当前合法候选并生成受约束表达，不能改写世界、直接派发任意命令；确认双击、截止、非法输入、注入、模型超时、重置和 replay 的边界。前端优先低信息密度，玩家体验和开发者诊断分层，不让用户先读技术说明。
>
> 最后以实际执行结果给出：开发分支和 commit 列表、改动文件、启动命令、四条关键玩法路径、A01–A14 逐项状态/证据、原始指标/日志目录、实际 screenshot 或录屏、已知限制、未完成或阻塞项、下一轮计划。只提交到当前分支，不合并 main，不 push 或对外发布，除非我另行明确授权。不要仅返回一份方案，请在审计后持续实施和验证。

