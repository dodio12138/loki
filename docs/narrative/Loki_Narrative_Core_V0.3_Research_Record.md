# Loki Narrative Core V0.3 — Evidence、Narrative World 与故事图语法

记录：2026-12-26。**基于此前讨论重建的独立历史记录，不是独立原始版本或已执行程序。** 承接 [V0.2](Loki_Narrative_Core_V0.2_Research_Record.md)。完整可运行参考内核从 V0.4 开始。

## 1. V0.2 留出测试

锁定四层表示后，当时选择另外 8 个故事。判定基于关键事件可表示、叙事效果可解释及反事实可区分。此次是人工留出压力测试，不是独立程序盲测。

| 故事 | 机制 | 当时判断 |
|---|---|---|
| [《敞开的窗户》](https://www.gutenberg.org/ebooks/269) | 虚假表达与认知反转 | 基本通过 |
| [《赌约》](https://www.gutenberg.org/cache/epub/1732/pg1732-images.html) | 长期价值变化 | 基本通过 |
| [《最后一片叶子》](https://www.gutenberg.org/files/3707/3707-h/3707-h.htm) | 信念、牺牲与事后解释 | 基本通过 |
| [《一小时的故事》](https://www.katechopin.org/story-hour/) | 多维情感与社会误读 | 基本通过 |
| [《盲人摸象》](https://www.gutenberg.org/cache/epub/15040/pg15040.html) | 局部观察、整体推断 | 部分覆盖 |
| [《猴爪》](https://www.gutenberg.org/files/12122/12122-h/12122-h.htm) | 多个可能因果解释 | 部分覆盖 |
| [《枭河桥事件》](https://www.gutenberg.org/files/375/375-h/375-h.htm) | 主观经历内部序列与时间 | 结构缺口 |
| [《庄周梦蝶》](https://ctext.org/zhuangzi/adjustment-of-controversies/zh) | 实际与主观世界解释的不确定 | 结构缺口 |

《盲人摸象》证明真实观察未必产生正确推论；局部证据的范围、来源和归纳不能混在一个信念属性中。《猴爪》说明事件发生顺序不证明因果关系；相同观察可能支持竞争性的解释。《枭河桥事件》的主观时间线不能压缩为一个 false 信念，否则丢失内部事件关系。《庄周梦蝶》说明抽象叙事可以保留关于何者为现实的歧义，不必强行由作者消解。

## 2. 最小扩展：Evidence 与 Narrative World

不增加第五个逻辑层，更不为四个反例新增专用规则。

```text
Event：某个作用域内发生的变化
World：一组具有内部一致性的事实与事件
Evidence：某主体获得的观察、证词或推论
Belief：该主体对世界和其他主体的认知
Discourse：导演向观众呈现某个 World 的部分内容
```

Evidence 保存命题、来源、观察者、获取时间、范围、支持/反驳关系、可靠性或 unknown。证据支持不自动保证事实为真。

Narrative World/WorldScope 区分实际 world、可能解释、反事实训练分叉、角色主观体验、嵌套讲述等。后者可以拥有内部事件和时间，但不能写回权威物理世界。游戏宿主仍有唯一的实际运行状态；允许作者保留解释歧义。主观叙事、虚构陈述和错误认知不自动表现为已发生事实。

V0.2 四层结构延续，Evidence 与 World 是跨层的一等对象。两轮累计 15 个经典故事仅提供定性发现，不能证明普适完备性。

## 3. 故事图语法（之后讨论）

故事不是固定线性阶段，而是带时间、语义和状态约束的图。

| 初始运算符 | 含义 |
|---|---|
| SEQ | 顺序发生 |
| CAUSE | 因果关系 |
| PAR | 并行故事线 |
| CHOICE | 有权执行者作出分支选择 |
| NEST | 嵌套子目标 |
| REPEAT | 有界重复与递进 |
| LINK | 故事线之间有证据的关联 |
| REFRAME | 新证据重新解释过去事件，但不修改历史 |

后续审查指出：这些需要分为控制结构、语义关系和图变换三类，CAUSE 不是随意执行的指令；LINK/REFRAME 只生成关系或解释，不能直接写入世界；CHOICE 要区分玩家/角色/导演的权限；PAR 要处理共享资源的冲突；NEST 要明确子目标失败后的处理；REPEAT 要有退出条件。

### Motif 与 Arc

Motif 是带变量和约束的小型故事图，例如：
```text
A 为 B 付出代价
  -> B 得知事实
  -> B 获得帮助 A 的动机
  -> {主动回报 | 无法帮助 | 拒绝 | 暂时搁置}
```
角色、地点、物品是变量绑定，不是固定故事。多个 motif 形成 Arc；多个 Arc 可独立、并行、嵌套、分叉、相交或有意放弃。

英雄之旅可为接受目标→离开原状态→若干试炼及后果→完成/失败/转向→可选归返。解谜可为发现异常→多假说→调查及证据→更新认知→指认/继续/放弃→验证或者留白。故事类型是组合偏好而非强制模板。

### 执行边界

```text
真实事件 -> IR -> 语法识别 / 未完成 Arc -> 合法发展候选
                     -> 导演选择 -> 宿主校验与执行 -> 新真实事件
```

识别、计划与执行必须分开。候选的“可能发生”不能变成历史。导演可以识别玩家过去的帮助行为与现实困境存在回报机会；只有 NPC 确实拥有相关信息/能力，且宿主允许时，才能实际提供帮助。

## 4. 完备性审查结论

表达完备性已有初步人工证据，但语义、执行、组合完备性尚不足。下一阶段 V0.4 必须冻结类型系统、时间区间、知识真值、作用域身份、规则匹配/guards/effects/invariants、生命周期/失败替代、并发资源和有限性，提供八类可运行微测试而非继续堆概念。

参考：[Allen 时间区间](https://urresearch.rochester.edu/institutionalPublicationPublicView.action?institutionalItemVersionId=10115)、[HDDL/HTN](https://ojs.aaai.org/index.php/AAAI/article/view/6542)、[typed graph transformations](https://arxiv.org/abs/2006.14612)、[Sabre](https://cs.uky.edu/~sgware/projects/sabre/)。
