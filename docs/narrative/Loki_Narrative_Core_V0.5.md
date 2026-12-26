# Loki · Narrative Core V0.5
## 群体叙事、多主体协调与集体目标（V0.4 增量规范）

2026-12-26　|　**研究规范 + 可运行参考内核；未集成 Loki 正式仓库。**

基线：同包 `Loki_Narrative_Core_V0.4.md`；V0.4 的 World / Agent / Social / Discourse、Evidence、WorldScope、事件溯源、类型系统和图语法约束保持不变。V0.5 新增 Group 类型、共同目标、成员关系、代表权限、分工及协作凭据，并重新运行全部 V0.4 测试。不是一种专门为超级英雄电影硬编码的框架。

## 0. 为什么要优化

《复仇者联盟1》是一个群像叙事：阻止外部危机与形成复仇者联盟是两个不同的叙事目标。六个主角拥有不同动机、矛盾与角色线，最终可能为共同目标行动。“同一场景出现六个角色”不等于团队形成；“共同威胁”也不等于共享意图，更不等于直接的协作。

从《复联1》的手工分析，我们得到以下结构假设：

- 外部威胁、内部冲突、群体协调能力是不同状态变量。
- 高潮可能来自此前积累的冲突和角色线，在共同目标下汇合。危险本身不是故事质量。
- 同样的结构可出现于棋队、救援小组、商队、临时同盟、敌对派系、家庭等。不能要求所有故事都有统一领导、全员同意、战斗高潮或圆满收束。

V0.5 只负责把这些结构**表示、验证、更新**。其质量函数、训练偏好待叙事动力学阶段确定。

## 1. 类型系统：群体是一等带身份的实体

不用另设一份重复的“群体世界”，而在现有 World-Social-Intent graph 中引入：

| 对象 | 最少语义字段 | 约束 |
|---|---|---|
| Group | 稳定 ID、类型（联盟/组织/家庭等）、形成时间、charter、生命周期 | 成员变化不必改变 Group ID；解散保持历史 |
| Membership | group_id、actor_id、加入/退出区间、affiliation_mode、来源事件 | 可多重成员关系；不意味着自愿、认同、服从或完全共享知识 |
| Charter/Governance | group_id、决策权限规则、有效区间、合法的代表/权力来源 | 领导人不是万能角色，权限必须限定操作和对象 |
| CollectiveGoal | group_id、目标 ID、期望条件、期限、进度/状态、采纳/失败证据 | 群体目标与个人目标分别存在，不能把领导的价值自动赋给每个成员 |
| GoalAcknowledgement | group_id、goal_id、actor_id、accepted/declined/withdrawn/unknown、有效期 | 入组不等于同意；重复接受进入新的授权/承诺 epoch |
| RoleAssignment | group_id、goal_id、actor_id、role、assigner、接受/拒绝、区间 | 身份/成员/分工/实际行动四者分离 |
| Contribution | group_id、goal_id、actor_id、实际动作 receipt、作用与授权证明 | 不能凭台词或计划计入实际贡献；同一事件不重复计数 |
| JointAction | group_id、goal_id、参与者集合、host receipt、相关目标准据与事件 | 并行贡献不自动等于协调，须有独立的协作证据 |
| GroupArc | group_id、目标 refs、所含个人 Arc 和图关系、生命周期 | Group 可以作为 Arc 的 owner；成功/解散/个人离开应分别表达 |

Group 资源可由知识产权、库存、资金、权限的 typed ownership predicate 表示，不复制每个成员的资源。实体引用值域可为 actor|group。现实执行中的代表仍须是具有实际权限的 actor；不能让一个 group ID 凭空当作物理动作执行主体。Group 的“相信”在 V0.5 不直接等同个人信念之和：未来用公开共同知识、制度性公告、个体接受形成证据支持的 group-level stance；真实个人异议仍可存在。

GroupType 可扩展同盟/组织/家族等。参考实现只演示“有明确领导与 charter 的小型协作群体”，不声称实现了所有政治治理制度、民主表决、随意命令服从、组织层级或群体嵌套；生产版本采用版本化治理 policy 插件，不把默认 leader rule 施加给所有体裁。

## 2. 表示与时间

V0.5 的事实仍使用半开时间区间，所有权威状态变化都来自已提交事件。

参考代码 `group_core.py` 的数据全部采用新增的 functional predicates（并非第二份可变数据）：

```text
group.status(Group) -> forming | active | suspended | dissolved
group.leader(Group) -> Actor
group.min_active(Group) -> Int
group.allow_assignment(Group) -> Bool
group.invited(Group,Actor) -> Bool
group.member(Group,Actor) -> Bool
group.affiliation(Group,Actor) -> voluntary | assigned
group.joined_at(Group,Actor) -> local tick
group.goal(Group,Goal) -> open | satisfied | abandoned
group.ack(Group,Goal,Actor) -> accepted | declined | withdrawn
group.role(Group,Goal,Actor) -> String
group.role_ack(Group,Goal,Actor) -> Bool
group.credit(Group,Goal,Actor) -> local event reference or empty
group.coordination(Group,Goal,Actor,Actor) -> joint receipt reference or empty
```

没有这类事实时为 UNKNOWN，不自动视为 false；具体 coverage 分母为当前成员，未知/拒绝/撤回应分开报告；比例计算仅计入有支持的有效状态。原始记录中的 UNKNOWN 保留，不在数据导出时伪造确定标签。

所属/认可/职责可并行且有独立有效时间。成员离开时，现阶段的认可、已接受职责、当前贡献投影和协作边应失活，同时完整保留已发生事件及历史区间。重新加入或撤回后再次接受目标，不能重复利用旧参与 epoch 的贡献。参考实现通过 membership / acknowledgement FactRecord 当前有效区间起点进行核验。

## 3. 权限与执行语义

规则分为意向、实际状态转移和证据化解释，不打乱 V0.4：

```text
Group / World facts
  -> recognize role, goals, unfinished arcs and conflicts
  -> director proposes permitted group/role/scene development
  -> governance checks + actual host transition
  -> event receipt
  -> update typed facts and derive coordination/cross-arc links
```

### 3.1 参考治理模型

- establish：受信任宿主建立 group，声明 charter 和初始负责人；初始状态 forming。
- invite / join：leader 发出供选择的邀请，目标角色自行接受。邀请不是入组成功。
- assign_member：只有 charter 明确允许的组织指派，可建立 affiliation=assigned；**不自动声明个人同意目标/角色**。约束、脱离强制的完整规则由宿主实现。本示例是形式化权力配置，不是所有组织的现实规则。
- transfer_leadership：旧负责人授予新成员明确权限；leader 退出需先交接或解散。未来可有投票、指定继承、无中心协作。
- activate：参考 charter 的当前成员数达到最低门槛即允许运行；门槛不代表所有人认同共同目标。人数不足触发 suspended；恢复依 charter 重新激活。
- propose_goal：负责人使 collective goal 成为 group 的正式目标（open），不赋予个人接受。
- acknowledge_goal：成员以自身身份接受/拒绝，支持撤回；牺牲、服从、被迫不自动等价于信念改变。
- role / accept_role：负责人分配职责，成员独立接受。若变更职责，旧已接受角色状态及对应当前 credit 投影失效，不覆写历史。角色未接受但实际执行动作仍可发生；参考 credit 仅对当前自愿接受共同目标的成员报告。外部帮助和强制贡献另列，生产体系应区分。
- credit：从实际已提交的宿主 contribution receipt 记录一名成员的一个有效贡献，且验证动作主体、group/goal、当时/当前 membership 和 goal acceptance 及 epoch。相同实际贡献不能重计；额外实际动作仍可出现在事件图。
- joint：两名或以上成员分别有有效贡献和接受职责，并有额外宿主协作 receipt，才能生成共同行动关系。并行出现不能作为协调成立的唯一依据。
- finish_goal：消费实际目标结果 receipt；达到主线目标不意味着群体自动解散或每个角色都完成成长。放弃也允许。
- dissolve：终止组织、关闭相关开放集体目标及当前 membership，历史保留，旧 ID 不自动复活。

注意：参考 receipt 用 `event.kind = goal_progress:<group>:<goal>`、`group_joint:<group>:<goal>`、`goal_satisfied:<group>:<goal>` 作为测试受信任宿主合约。这些 receipt **不是**导演生成的标签；正式实现需由固定 host 动词与可验证完成条件构造并核验。任意外部 Python 能造出参考 Action，并非生产安全隔离。真正连接模型时只能选择已注册候选。

每次实际变化仍通过 Scope.commit() 的 guard、revision、type、作用域和冲突批次校验。参考 group wrapper 同步执行，读校验与 commit 不经过并发等待；生产需要所有相关 read-set guard 与事务锁，禁止先改 group 后发现 host 失败。

## 4. 图语法上的群体组合（不增加一批题材专用语法）

原 V0.4 控制结构 SEQ/PAR/CHOICE/NEST/REPEAT/OPTIONAL 与语义关系、图变换继续工作。GroupArc 可以通过现有 NEST 组合个人目标或通过 LINK 连接原本独立的弧线，但角色关系不等同物理前置条件。

例：
```yaml
rule: converge_individual_arcs_v1
match:
  - group: "$g"
  - objective: "$q"
    owner: "$g"
    status: open
  - member: "$a"
    group: "$g"
  - arc: "$personal"
    owner: "$a"
    status: open
guards:
  - membership_active("$g","$a")
  - goal_acknowledged("$g","$q","$a")
  - relevant_capability_and_motive("$a","$q")
  - real_evidence_for_link("$personal","$q")
output:
  proposal: LINK("$personal","$collective")
  expected: relevant role or cooperation opportunity
  alternatives: defer | no_op | permit_dissent | permit_failure
```

语法生成候选，不强迫成员同意或承担牺牲。实际共同目标完成可以依赖可行的任务依赖图（例如 OR 子任务、n-of-m 贡献、顺序/并行任务、外部盟友），并不一律要求每个成员参加。MVP group wrapper 未实现通用 HTN、共享计划执行器或自动匹配以上 DSL；只验证其最低的 typed group state 和 receipt 边界。

## 5. 为动力学预留的可核查指标（不是 reward）

冻结当前 cohort C_t = 某组在 t 的有效成员集合，N=|C_t|。分母=0 时返回 NA（参考 None），而非 0 或 1。必须附名单或稳定匿名 ID、目标、有效时间、事件及缺失理由。陌生人援助可被宿主认可为外部贡献，但不放进“成员自愿合作”分母。

- AcceptanceCoverage = 明确认可指定目标的当前成员数/N；
- RoleCoverage = 认可目标且接受职责的当前成员数/N；
- ContributionCoverage = 当前有效参与 epoch 内有真实相关 receipt 的认可成员数/N；
- JointCoparticipationDensity = 由明确共同行动 receipt 支持的不同成员对数 / C(N,2)，N<2 时 NA。

最后一项是共同行动 hyperedge 的 pair projection：6 个成员在同一明确协调事件中共同参与可以产生 15 对共现关系，但**不能**据此声称他们两两有直接交流、亲密关系或高度信任。真实直接互动关系/合作质量另建 evidence graph。即使以上四项为 1，也不宣称故事质量为 100 分。

动态样本应含 decision time 与 frozen cohort ID。动态成员变化会改变分母，可同时报告固定基期 cohort，以免成员退出被误判为协作能力提高。参考 metrics() 仅计算当前有效 epoch；保存历史比较须冻结当时返回的快照或通过正式 journal 回放。

《复联1》启示保留为研究假设：威胁 T、内部冲突 F、协作能力 C 可能形成具有回报的动态关系。其具体平衡、峰值、追踪时窗、不同体裁和非圆满结局的偏好，尚未量化为训练 reward。不能把最大化威胁或所有成员强制认可当成目标。

## 6. 世界分叉、权限和历史

V0.4 的单一 actual、simulation fork、hypothesis/experience/reported scope 均继续保留。新 Group predicates 存于各自 scope，故成员关系、目标、身份、权限及认可均随分叉隔离。

参考版 fork 只 seed 当前状态，不携带原事件图。为避免子世界复制无法解析的父世界事件 ID，增加 Predicate.fork_inherit，默认 true 与原 V0.4 兼容。group.credit、group.coordination、group.joined_at 不继承为子 scope 当前本地事实；其它成员/目标/角色等状态可 seed。旧 receipt 不能在子 scope 重计；新的贡献必须引用实际子 scope 产生的本地 action。child 的 membership interval 从本地 0 开始，父 scope/anchor 保留。正式 Loki fork 应复制带 provenance 的完整投影和 RNG，并能辨识继承历史与新局部事件；**这不是**全状态重放的实现。

群体解散、成员离开、目标失败只新增状态变化，不能删除旧事实/承诺证据；群体身份可以关闭但不修改过去的集体行为。

## 7. 实际验证

V0.4 的 39 项测试保持不修改，追加 `tests/test_groups.py` 的 20 项测试，全部运行通过（总计 59）。原始命令输出 `test-results.txt`。

```bash
cd loki_v05_kit
python3 -m unittest discover -s tests -v
```

| 类别 | 验证 |
|---|---|
| 一等群体实体和资源、Arc | Group 可成为合法 owner；仍拒绝 group 伪装为执行 actor |
| 委任与界限 | 邀请/指派/领导权限、主动离开、合法交接、成员最低门槛 |
| 共同目标 | 认可与成员/分工分离，多 group 多 goal 相互隔离；可拒绝 |
| 贡献与协调 | 真实 scope 内 receipt、主体匹配、去重、并行贡献不自动构成协作 |
| 时间与生命周期 | 离开/重入/撤回不继承旧参与 credit，目标完成不自动解散，解散历史保留 |
| 分叉 | 模拟分支不污染实际；旧不可解析 receipt 不在分支重用 |
| 6 人群像微例 | 原创无关角色的六成员合成世界；5/6 认可但没有任何完成贡献，后来出现真实 contribution 和联合 receipt；群体指标分离 |

最后一个是自创微型结构 fixture，采用六个无名角色测试群像性质，**不是完整《复联1》电影的自动解析、改编、模拟或训练成果**。先前 15 篇经典故事的微型测试保持原判定范围。全部测试在独立参考内核（Python 3.12.16，标准库）内通过；未运行正式 Loki 原仓库 tests、真实游戏联调、通用图语法解释器、模型训练或真人体验验证。

## 8. 待完成的生产接口（不要被参考测试掩盖）

1. 真实 world/host predicate 与事件权限；group goal 结果核验须依据明确 condition 而不是 kind 字符串。Group charter policy、多组织的约束与群体退出条件需由 pack 明确定义。
2. Group membership nested teams、联盟成员可以是组织、跨组织授权、资源组合、冲突的共同目标，需在引用/递归策略设计完成后扩展；生产环境避免不受控 group cycle。
3. 接受职责不等于真实能力或完成，外部援助与强制贡献分开；群体信念不能替代个体证据；真正的任务完成可行性使用 V0.4 typed goal and plan。
4. Joint action hyperedge 完整存储；对显式两两互动、沟通通道、协调耦合、角色互补的实际测量独立于 co-participation projection。
5. 生产 replay/versioned schema/authorization 和并发 guard 包含 group reads；保持原有 Loki 默认 case 模式、社交切片及原日志兼容。先集成真实 adapter 并做独立留出集测试，不修改验收阈值掩盖回归。

## 9. 已记录的后续研究方向（本轮不展开）

Levy 提出的关键方向是让专门的导演小模型学习**优秀叙事的结构偏好**，类似“提纯”已有语言模型的叙事能力。暂用工作名：Narrative Structural Preference Distillation（叙事结构偏好蒸馏；是项目拟议名称，非已存在的标准算法）。

以后深入研究：从明确可合法使用的优质故事抽象结构，保留语法、人物动机、叙事回报及动态曲线；基于相同初始情境对照多个合法分支，构造人工及由可复现模拟支持的偏好数据，避免把审美绝对化、背诵模板或复刻原作。当不同体裁、读者偏好产生不同合法答案时允许分歧、并列或条件偏好。SFT/偏好优化与实际导演环境指标分开。本轮不启动训练、不预设 reward、不用现代版权故事正文作为训练数据。

## 10. 给 CC/Codex 的增量任务

> 先读 V0.4 基础规范及 V0.5 增量规格，运行 reference kit 的 59 项测试，区分真实 Loki 与参考实现。然后审计现有 Loki HEAD、工作区与 tests，确认 Group/World/Narrative IR 的最小接入点，保留用户改动及原玩法。以 V0.4 的 F0–F4 为主，增加 Group entities 与 typed membership/goals/role/authority/provenance，真正的宿主凭据与分叉安全。先实现一个无名的多角色合作测试场，继承全部原回归；验证不同群体、拒绝目标、退出、领导交接、并行但非协调、群体关系与主线目标可以不同。不要把参考 Group leader 的治理模式硬编码为所有故事的规则；不要把影片原作当作训练脚本。保持源码许可与权威 world 边界，实际记录每一步测试及未完成能力，先不开展模型训练。未经用户另行授权不向远程仓库提交、不合并 main、不调用付费服务。

