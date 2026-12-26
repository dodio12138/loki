# Loki Narrative Lab V1.0
## 导演策略、通用叙事舞台与结构偏好蒸馏：开发实施规范

日期：2026-12-26。状态：经讨论确定的实施设计，尚未完成真实宿主集成或模型训练。面向 CC/Codex。
本文件是对 Phase II 规格的实施补充，保留研究版本独立不变；若存在冲突，以本文件明确收敛的 MVP 边界为准，其余沿用原规格。执行前必须审计真实仓库。

- [Phase II 训练规格](../Loki_Narrative_Director_Training_Spec_V1.0.md)
- [V0.6 最小语义收敛](Loki_Narrative_Core_V0.6.md)
- [叙事动力学及轨迹研究记录](Loki_Narrative_Dynamics_and_Trajectory_Research_Record_V0.1.md)
- [研究档案](README.md)

## 1. 目标与不变约束

**训练一个能在可运行世界中学习有价值的叙事结构偏好的导演模型，而不是一个长文本故事生成器。** 首先在可重复实验室验证模型是否有增益，再决定产品形式。

Levy 的核心设计：从优秀人类故事中提炼结构来塑造模型偏好；优秀故事是示范，不是必须遵循的模板。以《复联1》为例，外部危机与内部协作能力共同达到高度，早期冲突出现在后来可追溯的共同目标回报里。这是可检验的结构假设，不是统一目标曲线。悲剧、日常、开放式结局可以有其他合理轨迹。

冻结 V0.6 原语、四层 World/Agent/Social/Discourse、作用域、证据、群体语义、Decision/Continuity Contract。V/R/K/D 为投影：价值及目标 V、可达方案 R、观察者的证据/信念 K、叙事未决依赖 D；不得维护为四个独立随意写入的全局 float，也不增加体裁专用引擎。只在可重复的表达或执行缺口有证据时提出最小扩展，附正反例及兼容性影响。

依据已有参考微测试：84 PASS、1 BLOCKED（第16项跨代递归 motif），新固定机制集 25/26=96.15%。它不是自动理解准确率、90%全人类故事覆盖率或 Loki 产品实测。参考包须由用户已有独立归档取得；若开发环境无原始测试，报告缺失，不重造通过记录。

## 2. 导演权力、演员自治与世界权威

| 权力 | 含义 | MVP |
|---|---|---|
| L1 information | 在授权可见事实与证据中调整合法呈现顺序、时机、提示 | 支持 |
| L2 event | 提议由宿主允许的事件、机会、角色可选行动、已有结构绑定 | 支持 |
| L3 world author | 授权范围内的新事实、未来世界内容创作 | 非 MVP，独立审议 |

导演无权修改历史、固定真相、角色私有信念、玩家选择、资源守恒、未授权世界状态或替其他主体作决定。即使 L1 也须遵守证据来源及角色知识。L2 是机会而非结果：某个事件创造两个主体合作的条件，主体可选择同意、拒绝、延迟、失败；共同意愿、合法集体决定、实际协调和执行需分别记录。

三层目标分别保留：演员追求自身目标（ActorPolicy），玩家选择由真实玩家或配置的 PlayerPolicy 控制，导演根据故事 profile 与干预预算选择。世界宿主持有唯一实际状态写权限；计划、假设、叙述、模拟分支不等同已执行事实。对受控主体的合法权限采用 Decision Contract，不将导演等同角色或群体领袖。

固定真相为公平推理主实验；现有 adaptive truth 模式保留且分组报告，不能偷换或默认禁用原型。合理失败、玩家拒绝、故意等待不必被补救。

## 3. 舞台与表现解耦

舞台不是地图，也不等于雾港。它是可运行的、规则和观察边界明确的世界片段，可为室内群体辩论、太空船、城镇、国家、抽象关系网络，甚至不包含地理空间。AI Town 只参考其可视化、异步社会模拟和独立演员；不默认采用其框架、数据模型或小镇形式。

StagePack 由四部分组成：
1. 初始状态：稳定 ID、主体/群体、关系、typed facts、资源、时钟、场景目标和已有历史。
2. 世界规则：可选行动、前置条件、权限、随机转移、实际效果、失败/拒绝、时间规则。复用真实宿主和注册谓词。
3. 观察规则：Actor、Player、Director、OfflineTeacher 的视图权限，不可借 UI/候选或模型解释泄露隐藏事实。
4. 表现适配器：对合法事件/投影的只读渲染，地图、戏剧对白、时间轴、图网络、编年史皆可。表现不是状态来源；同一 world event journal 可以有多种视图。

不设计新的通用舞台 DSL，不引入图数据库/微服务群。用已有 pack JSON/YAML 和版本化 typed predicates / 注册动作；空间为可选领域属性。同一接口在不同舞台运行。

以下是示意契约，字段名须在 N0 对照现有协议后冻结，不是已经存在 API：

```yaml
stage_id: abstract_council
version: 1
family_id: deliberation_01
initial_state_ref: council/init.json
ruleset_ref: council/rules.v1
observation_profile_ref: council/views.v1
presentation: [timeline, dialogue, graph]
director:
  allowed_authority: [L1, L2]
  intervention_budget: 4
  cooldown_ticks: 2
  intent_profile: cooperative_deliberation
```

最小宿主适配能力（名称示意，优先映射 Session 现有方法）：
- reset(stage, seed, actor_policy, player_policy) -> snapshot
- observe(snapshot, principal) -> authorized view
- enumerate/propose -> typed candidate；validate(action, revision, authority) -> result
- step(validated_action, actor/player choices) -> new snapshot + actual receipt/events
- fork(snapshot, branch_id, RNG state/stream) -> isolated session
- replay(journal) -> same canonical digest（不调用模型）
- render(view, format) -> read-only representation

快照必须包括 World、Session/ActorPolicy 状态、时钟、待执行动作、IR/Sifter 状态、预算和随机状态；外部推理记录可重放，墙钟耗时不入 canonical hash。禁止复制真相库或以 UI 自维护第二份权威状态。

### 3.1 最小实验舞台覆盖

| 舞台/形态（示意） | 核心能力 | 关键反例 |
|---|---|---|
| 抽象密室/档案室：固定真相小案 | 线索、知识、候选假说、揭示时机 | 重复线索无新增信息；过早揭底；正确猜测非证据充分 |
| 关系舞台：小型社区、飞船或旅途 | 互惠、承诺、拒绝、延迟回报、独立价值 | 玩家不帮助也可继续；回报不能凭空生成；主体可失约 |
| 集体行动舞台：委员会/远征/势力 | 共同行动、制度、个人目标、联合可达能力 | 入组不代表同意；异议存在；导演不能代投票；协作有真实前置和代价 |

以上是三个实验机制家族的展示形式而非三个独立引擎；在 N1 至少实现两个不同结构/表现形式，第三以相同协议运行，不要求美术。雾港和灯塔可复用为已有 fixture，不要求按原世界设定开发。策略大地图是后续规模压力测试，不为三国另建导演。成长/两难等结构仍保留为 Phase II 的扩展案例。

## 4. 事件驱动的运行闭环

```text
Host event -> IR projection -> Wake planner -> Observation
  -> base candidates + bounded compositional proposals
  -> compiler + validator -> policy selection (or NO_OP)
  -> revision/authority re-validation -> host commit
  -> receipt + actual events -> projection
```

唤醒条件由已有事件和关系推导：重大目标、知识、承诺或关系变化；未决依赖出现可推进机会；玩家关键选择；停滞到明确复核期限。配置 cooldown、去重、干预预算、并发最大值与输入 token 上限；意图明确的等待到期前不因简单进度指标强制唤醒。
- 导演异步推理，不阻塞宿主普通 tick；请求带 session/scope/tick/revision/state digest。状态已变则丢弃或重新基于新快照验证，绝不直接写入陈旧结果。
- 局部观察：相关主体、事件、未完成依赖、候选及必要证据引用；重要远程历史靠依赖检索，不拼接无限上下文。
- 必须提供 no-op，失败/超时/不可落地使用安全回退并分别统计；不得将回退计作模型成功。
- 导演只输出候选、依据 ID、reason code、短可审计说明、预计效果与权衡。不要求也不保存模型隐藏推理；预计效果与 actual receipt 明确拆分。
- 已提交事件触发投影；proposed/selected/validated/committed/rejected 等状态分别记录。原子事务、幂等 action id、合法权限、重复预算检查；禁止部分生效。

## 5. 双通道候选生成：可控与创新

基础通道：宿主枚举当前合法动作或参数绑定，确定性顺序，no-op、少量域动作、不依赖模型。为 M0/M1 可重复数据、规则与搜索基线服务。

组合通道：模型从已有 primitive、motif、主体、因果链接提出新的合法绑定或短结构组合。不是要求永远在 A/B/C 里选，也不是模型直接创造权威事实。候选包含 scope、action spec/ref、bound parameters、preconditions/evidence refs、预期作用、成本与 origin；组合后经编译、类型检查、权限/知识检查、预算，再在隔离宿主内检查能否执行。不能将 rollout 成果写回实际世界。长组合逐步提交且每步重验；候选超额、未知规则、循环、未授权新事实直接拒绝。必要时 no-op。

MVP 先完成基础通道，后加组合提案；区分 proposal generation 与 selection 两个任务。比较固定候选控制组和开放组合组，报告新增合法候选占比、去重、实际落地率、净叙事贡献及成本。新增组合不是新类型；新 primitive 必须经过底层扩展审查。

## 6. 结构偏好蒸馏：数据、标注与模型

### 6.1 三类数据来源和三种训练任务

来源：
- Story Trace：公版（核具体版本）、获授权、自创等原始故事的结构抽象、出处及事件依据。保护作品仅进行必要高层分析，不未经授权输入全文训练。
- Simulated Branch：真实宿主同一 snapshot 的隔离执行轨迹；确定预算、玩家/演员策略、随机条件、版本与实际结果；其结论仅对该模拟设置成立。
- Preference Pair：在同一合法局面下，明确创作意图、证据、偏好/平局、拒绝或置信及标注者类型。

数据集：Gold（人工审核的事实/因果/目标/知识图）、Understanding（识别关系、动机、依赖、未知、角色视角及可达性）、Director Preference（同状态下实际合法分支的偏好）。优秀原作轨迹是正例，不自动证明所有未发生走向更差。

Narrative Decision Sample：Past refs + current view V/R/K/D + legal candidates/no-op + offline future trajectories + Preferences。字段复用现有 IR。记录 family/template lineage、stage/version、snapshot hash、tick/revision、seed、policy versions、候选版本、provenance、license、split。严格将 teacher future/hidden scores/答案存储与 student view 序列化隔离；候选名/顺序不可成为答案暗号。家族及所有改名/重组近重复/分支/相邻状态不可跨 split。

初始规模建议 15–30 个独立结构家族并人工审阅小样，覆盖解谜、关系互惠、群体协作三域；质量达标后才扩至约100家族。实际样本量和缺口如实填 manifest。每个样本可追溯并支持重放，不以大批自由续写充数。

### 6.2 三层质量与标注机制

1. 硬约束：事实、权限、知识、因果、玩家/演员自主、资源、固定真相、作用域，任意违规不能以奖励抵消。非法样本可作为拒绝分类训练，不作为普通合法偏好对。
2. 可量化代理：复用 Phase II C/I/P/F/A/T 等指标、V/R/K/D 变化量，按 profile 独立报告；不要新增冗余状态。记录适用性、证据、原始值及计算规则。缺失为 NA/unknown，不假造概率，不追求最大冲突、最大进度或最大成功；有意等待、合法失败、开放结尾是有效候选。
3. 审美偏好：同初始状态、同叙事意图和时间预算下比较合法轨迹，允许平局、条件变化、标签分歧。标注优先关注因果回报、角色动机自然、信息/节奏适切性、能动性和多样性。人评/规则/search teacher/模型教师分开标记，模型教师不得既产生标签又充当唯一独立评审。

标注建议：隐藏候选来源/模型名，随机展示同等信息量片段；选择 A/B/tie/insufficient，填写理由维度与证据引用；不同风格 profile 不混合强行平均。小批双人独立标注（可获得人评时），报告一致率、分歧及实际 n；无人评则标 BLOCKED。原作结构、反事实模拟结果和审美标签不可混同。偏好对反转、不同阶段的 no-op 与介入、低冲突且合理的日常样本必须覆盖，避免奖励投机。

### 6.3 模型阶梯，不预设 LLM 必胜

B0 无导演/no-op；B1 合法随机；B2 固定规则；B3 bounded search/teacher proxy；B4 0.1–5M 结构 ranker；B5 同基座未专项训练、结构 SFT、决策 SFT、SFT+偏好各对照；扩展研究18–100M专用紧凑模型、预训练0.6B/1.7B级语言模型（模型许可/版本/实测资源先审计）。数值仅为比较规模档位，不是已确定最佳参数。

先基于真实数据训练轻量 ranker；小语言模型复用已有语言基础，结构理解 SFT -> 监督选项/短理由 -> DPO 或 ranker pairwise learning；ties 不强制制造 rejected。用同候选、同观察、同预算和真实环境评估；学术性自然语言理由是可证据的决策说明，不是隐藏推理。仅在离线阶段收益成立、环境可复现并冻结测试后单列可选 categorical 策略 RL；不默认昂贵 token-level RL。若 ranker 更高效且质量相当，保留混合方案，把语言模型用于候选组合/表达。可后续蒸馏与量化，报告质量损失。

## 7. Narrative Lab 实验界面

首版为研究工具，不预设小镇、像素风或任何一种视角。默认低信息密度：
- 舞台选择与可运行世界视图（文字/关系图/简单抽象布局之一即可）。
- 当前故事：事件时间轴、实际角色行为、可见对白、玩家选择，默认只显示授权内容。
- 可折叠导演诊断面板：触发原因、候选来源、合法性、选择/回退、证据、预计与实际效果、V/R/K/D 局部轨迹。
- 暂停、单步、快照、回放、同起点 fork 对比；实验控制策略、seed 和预算。
- 研究者视图与玩家视图区分，教师／固定真相只在授权离线诊断展示。
优先现有 CLI 与最小已有 web 适配器；不为三种舞台做三套完整 UI。可视效果不得阻断训练 pipeline，也不得改写状态。

## 8. 阶段任务与退出标准

与既有 Phase II N0–N6 / G01–G14 对齐，扩充明确的跨舞台和组合候选验证；本文件不替代原测项。下述为**拟定验收目标**，不是已通过测试。初始阈值应在 eval manifest 预先冻结，若因预算调整需事先记载原因并保留原计划。

| 阶段 | 实施任务 | 退出证据 |
|---|---|---|
| N0 审计 | 读 AGENTS.md、原 Phase II、V0.4–V0.6、动力学、现有 host/protocol/runtime/sifter/validator/session；确认代码与 docs-only 进度；保护未提交工作；选最小 adapter | 现状矩阵、HEAD/分支、真实 tests/replay 原始命令和结果、接口差异、风险与可执行计划；缺少参考包写 BLOCKED，不虚构 |
| N1 舞台与 IR | 复用宿主，注册世界规则与观察；实现上述三域短 fixture、V/R/K/D 投影；Decision/Continuity 适配；保留旧 profile | G01–G04；旧 replay 无退化；至少两种不同舞台表现，三域共用接口，不加故事特例；知识和固定真相对抗用例通过；旧26项回归保留第16项 BLOCKED 如未改 |
| N2 环境与导演接口 | 唤醒、基础候选/no-op、L1/L2、host validator、快照/分叉/回放、组合编译 smoke、老师/策略 baseline | G05/G07/G08；同 snapshot/action/seed digest 可重放；50次 fork 无主世界污染；陈旧/冒名/越权/重复/未知候选负例不能提交；三基线真实跑通；组合提案与实际状态隔离 |
| N3 数据 | 人工审核小样，Gold/Understanding/Preference schema，真实同起点 branches，标签来源、family split、manifest、许可证 | G06；100%样本解析和引用有效、家族零交叉、teacher信息无泄漏；保留 tie/失败/no-op；真实样本审计及数据卡；不足先改环境，禁止盲目规模化 |
| N4 学习 | ranker smoke及可复现训练，同基座 zero-shot、结构 SFT、决策 SFT、DPO；可用资源足够逐级实训；组合通道单测 | G09/G12；对模型结果与 fallback 分别统计；比较同输入和预算；目标原规格≥95%合法落地及相对 regret 下降10%，未达如实 FAIL，不调 test；权重/算力不足为 BLOCKED，保留可执行部分 |
| N5 评估 | frozen wake/closed-loop、多种子与玩家策略、独立家族/OOD、盲评、消融；失败审计及跨舞台迁移 | G10/G11/G13；硬约束测试零非法提交；按家族报告多指标、样本量和不确定性；实际增益或不足明确；无真人不冒充体验验证 |
| N6 实验工具发布 | opt-in 导演、可切换舞台、诊断视图、回放/分叉；训练/评估复现入口 | G14；实际可运行 demo、模型/数据卡及版本锁、实验报告、CLI命令与日志；未训练/未集成显式标注；保留旧默认模式 |

### 8.1 五组实验（先冻结 manifest，再执行）

- E0 baseline: no-op / 随机合法 / rule / bounded search，报告无导演世界本身自然故事质量。
- E1 representation: 原始事件 vs IR vs IR+V/R/K/D（一致输入预算），控制模型、候选生成与训练策略。
- E2 learning: 同基座 zero-shot / SFT / SFT+preference；独立 ranker 对照。人类与教师标签消融。
- E3 size/cost: 结构 ranker、不同规模 LM、上下文及延迟、固定候选 vs 含组合；同硬件、seed、预算，报告实际有效率。
- E4 generalization: 完全独立故事家族、未见舞台/表现、motif组合和玩家策略。演员决策策略固定，比较导演策略。表现差异测试不能替代规则域迁移。

报告：合法率、选择落地率/拒绝/超时、pair agreement、regret、因果/动机/回报/公平/能动性、重复/多样性、干预率、P50/P95、token与内存；实验窗口与失败分母固定。Phase II 初始规模 10 seeds x 5 player policies / independent test family，30–50盲评对仅探索性目标。计算家族级统计、匹配seed比较及不确定性；无充分样本只称初步证据。不能用格式通过率、全no-op、自动proxy提升证明模型真正会导演。

四条研究验收线：①一套结构表达不同类型并留独立案例；②运行无越权且能真实回放；③学习相对同基座/规则/no-op 有可迁移增益；④实际交互或独立盲评可核验，成本可接受（尚无真人标 BLOCKED）。若训练失败，保留失败及原因，不能通过不断增加底层系统或挑选成功故事强行达标。

## 9. 交付物与开发纪律

优先沿用 Phase II 的目录建议、现有 host/session、协议和 CLI/Web。不要假设建议目录和命令已经实现。N0 先列出实际映射，保持训练依赖为 optional extra；推荐确定性 Python baseline，实际版本由当前仓库决定。阶段产物：
- docs/narrative/status.md：阶段、目标/实际、命令、HEAD、测试、根因、阻塞、后续；
- 版本化 stage fixtures / manifest、合法性与 replay tests、样本及 data card；
- 可选训练脚本、ranker与LM checkpoint或未训练说明、model card；
- frozen eval manifest / raw metrics / summary、可追溯 traces；
- Lab 的最小观测与回放入口、结果与局限。
不要提交个人日志、API key、未授权版权语料或大权重。禁止默认调用付费模型/训练服务；若需预算或发布，先获得明确授权。分阶段小步提交在独立开发分支，用户未指示不得合并 main。

## 10. 开发 Agent 起手式（可直接复制）

> 你是 Loki 的主开发 Agent。先阅读本实施规范、Phase II V1.0、V0.4–V0.6、动力学研究与仓库 AGENTS.md。先审计当前 HEAD、分支、真实源码、原测试和 replay，记录缺口及最小增量；不要上来重建宿主、设计新 DSL 或训练大模型。参考测试84 PASS/1 BLOCKED不是生产集成。按现有 N0–N6/G01–G14 与本补充执行，先完成可复现的 N0–N3。
>
> 统一世界权威、角色自主及观察权限；导演只拥有 L1/L2，提出机会，不指定结果；支持 no-op、候选编译/验证、事件驱动唤醒、实际收据与隔离分叉。保持 V0.6 精简语义；不得为舞台或故事专门堆叠系统。实现通用舞台适配：初始化、世界规则、观察、可替换表现；雾港与 AI Town 都只是参考，至少使用三个机制家族和多种舞台形式。先做基础候选和规则/search baseline，再试组合提案及结构偏好蒸馏。
>
> 数据必须可追溯、授权、可重放，严格隔离未来/答案/偏好标签；family-level split、ties、失败、no-op 齐全。结构 SFT、决策 SFT、偏好学习与非语言 ranker 做公平对照，跨家族评估模型增益，不以 JSON 正确或 proxy 自评当成功。不默认在线 RL/付费服务。若资源受限，完成所有离线可执行工作，诚实标记 BLOCKED。
>
> 有并行 Agent 能力时，先冻结契约再划独立模块，主 Agent 负责接口合并与真实端到端验收。独立测试者不修改评分阈值；执行所有可行验收，不以计划代替实现。逐阶段记录命令、日志、commit、版本、硬件、数据许可、结果与问题。先提供现状审计和阶段计划，再进入实现。保护用户修改，不合并 main、未经授权不 push/发布服务。最终交付可以复现的训练与实验工具、实际指标和不足，并回答模型是否学到了可迁移的叙事结构偏好。

## 11. 补充参考

- Park et al. (2023), [Generative Agents: Interactive Simulacra of Human Behavior](https://arxiv.org/abs/2304.03442)，Smallville 的25主体社会模拟、记忆/反思/计划。参考独立主体行为与涌现，不等同导演策略学习。
- [AI Town](https://github.com/a16z-infra/ai-town)；[架构](https://github.com/a16z-infra/ai-town/blob/main/ARCHITECTURE.md)。参考异步模拟、共享状态与展示界面，不对 Loki 绑定小镇设定或技术栈。
- 结构资源（需先核数据具体许可）：[ProppLearner](https://dspace.mit.edu/entities/publication/62248a45-5353-4fff-ab63-f62560f558db)、[GLUCOSE](https://aclanthology.org/2020.emnlp-main.370/)、[CaTeRS](https://aclanthology.org/W16-1007/)、[DraCor](https://www.dracor.org/doc/api)、[Paired Storytelling](https://cs.uky.edu/~sgware/projects/pairedstories/)、[MicroTales](https://cs.uky.edu/~sgware/projects/microtales/)、[Sabre](https://cs.uky.edu/~sgware/projects/sabre/)（注意非商业许可）。作为分析/对照来源，不自动视为可用于模型训练。

**结论：统一的不是故事题材、世界外观或艺术曲线，而是可执行的因果、主体、证据、权限和轨迹。用最小系统证明学到的偏好可以跨舞台迁移。**
