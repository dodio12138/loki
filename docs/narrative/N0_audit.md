# N0 审计：现状、基线、接口映射与契约冻结

日期：2026-12-26。分支 `feat/narrative-lab`，基线 `main` = `2fdcb8a`。
研究资料取自 `origin/feat/fog-harbor-social-slice` = `bf471c8`（只用 `git archive` 读取，没有切换或合并该分支）。

## 1. 仓库状态

- `main` 与 `origin/main` 一致，工作区干净，没有 stash，没有 `AGENTS.md` / `CLAUDE.md`。
- 研究分支比 `main` 多 6 个提交，**全部是文档**，没有代码。
- 运行依赖只有 `pydantic>=2.8`；本机 Python 3.13.5，Intel i9-9980HK（16 线程，32 GB），无 CUDA。
- `runs/`、`models/`、`.env*` 在 `.gitignore` 里，没有入库。

## 2. 基线（实际执行）

| 项目 | 命令 | 结果 |
|---|---|---|
| 原工程测试 | `python -m pytest -q` | 33 passed |
| 参考包校验 | `shasum -a 256 …Lean_Reference_Kit.zip` | `99d579e8…9b059`，与 README 一致 |
| 参考包全量 | `python3 -m unittest discover -s tests -v` | 85 项：84 通过、1 跳过（#16），0 失败 |
| 参考包固定机制集 | 同上 `-p 'test_holdout_26.py'` | 26 项：25 通过、1 跳过（#16） |
| 自由局录制再重放 | `loki run --backend mock --ticks 240 --seed 7` → `loki replay` | 240 tick 摘要全部一致 |
| 命案局录制再重放 | `loki run --backend mock --case lighthouse --seed 11` → `loki replay` | 80 tick 摘要全部一致 |
| 分叉 | `loki fork … --at 100 --mask wolf` | 分叉点前全部一致 |
| **历史 journal** | 对 `runs/` 里 11 月的 16 份 journal（副本；其中 2 份是 llama 局的重放副本）逐个 `loki replay` | **非空的 14 份全部不一致**，首个分歧多在第一个 tick；另 2 份是 0 tick 的空记录 |

参考包测试是独立参考内核的测试，不等于 Loki 集成完成。

**历史 journal 为什么放不出来**：录制之后 `World` 加了 `case`、`Item` 加了 `owner`，`world` 摘要随之改变；
Loki 侧的线程阀门、闹钟上限、触发器也改过。journal 头只记 `version: 1`，没有代码或 schema 版本，所以看不出是“改了代码”还是“真的坏了”。
这是既有问题，不是本分支引入的。本轮不改旧格式，做法是：
1. 用当前 `main` 录两份 golden journal 入库（`tests/narrative/golden/`），作为“旧模式无退化”的回归依据；
2. Lab 自己的 journal 头写明 schema、舞台版本、舞台哈希。

## 3. 现有模块的实际情况

| 模块 | 实际实现 | 对本轮的意义 |
|---|---|---|
| `protocol.py` | `Event`（causes / witnesses）、`VerbSpec`、`Beat`、`Decision`、`HostAdapter`（8 个方法），与具体游戏无关 | 直接作为通用协议 |
| `core/runtime.py` | `observe` = 记账 + 触发 + 唤醒大脑；`absorb` = 只记账；`commit` 走 `adapter.apply` 返回收据 | Lab 用 `absorb` + `validator` + `commit`，不经过 Brain |
| `core/validator.py` | 动词白名单、参数 schema、实体存活、预算、公平诡计；`ENTITY_FIELDS` 有几个雾港字段名 | 复用为第二道关 |
| `core/sifter.py` | 线性步骤 + 变量绑定的部分匹配 | 复用为 motif 识别和“未完成依赖 D”的来源；不支持递归 motif（对应 #16 BLOCKED） |
| `core/journal.py` | 玩家输入 + 模型输出 + 每 tick 双摘要 | 复用 `Journal` 读写 |
| `host/session.py` | 分叉 = 从头重放到分叉点再继续 | 正确但慢；大量反事实需要内存快照 |
| `host/sim.py` | `Simulation.r`（RNG）、`visitor_count`、`_buffer` **不在** `World` 摘要里 | 快照必须单独包含它们 |
| `host/case.py` | `favorite` 可被 `steer_truth` 改写；`reveal` 依赖调查顺序；`judge` 只数 `informative()` ≥ 3 | 即规格 §3.2 说的动态真相；公平推理要另开 profile |
| `core/triggers.py`、`pacing.py` | 事件名和阈值为雾港写死 | 通用舞台另写唤醒规则，不改旧的 |

## 4. 规格与现有工程的接口映射

| 规格概念 | 复用 | 本轮新增 |
|---|---|---|
| typed state / Event / Evidence / Scope / Arc | V0.6 参考内核 | 收进 `loki/narrative/core/`，只改了相对导入 |
| Decision / Continuity Contract、Group | V0.6 `semantics.py`、`group_core.py` | 由规则宿主的动作调用 |
| 世界权威 | `HostAdapter.apply` | `RuleHost`（数据驱动的通用宿主），`FogStage`（包住真实的 `Simulation` 和 adapter） |
| Narrative IR 投影 | `Event`、`Sifter` | `project.py`：V/R/K/D 只读投影 |
| 导演动作 | `VerbSpec`、`Beat`、`Decision` | `Candidate` 编译成 `Decision`，再走 `Validator` → `commit` |
| 快照、分叉、回放 | `Journal` | `env.py`：内存快照、隔离分岔、按记录的决策重放 |
| fixed_truth | `Case` | `FixedTruthCase`，用 `World.flags["_case_profile"]` 开启，旧局摘要不变 |

## 5. 冻结的契约（schema `lab/1`）

1. **唯一写者**：世界状态只经宿主的 tick（角色、玩家、外生事件）和 `adapter.apply`（导演动词）改变。投影、候选、模型、渲染都拿不到写接口。
2. **导演动词**（所有舞台共用一套名字）：
   - L1：`hint`（把注意力引向玩家本来就能接触的东西）、`recall`（重提玩家亲历的旧事）；
   - L2：`opportunity`（舞台声明过的机会事件）、`invite`（给角色一个去某地的邀请）、`floor`（给角色一个说出已知线索的场合）。

   `invite` 和 `floor` 只造成机会，去不去、说不说由角色的决策规则决定，并单独记成事件。
3. **受保护状态**：真相、信念、信任、欠债、承诺、投票、目标结果、玩家位置与选择。导演动词的效果写到这些谓词，舞台包加载时报错，提交时再拒绝一次。
4. **决策状态**：`proposed → selected → validated → committed`，或 `rejected`；回退另记 `fallback=true`，不计入模型成功。
5. **陈旧检查**：请求带 `session / scope / tick / revision / state_digest`。版本变了就拒绝；如果允许重验，要在新状态上重新枚举，且同一候选仍合法，才标 `revalidated` 提交。
6. **视图**：`actor:<id>` 只有该主体的证据；`player` 同理；`director` 不含真相、线索内容和角色私下立场；`teacher` 才有全部。学生输入只能由 `director` 视图序列化而来。
7. **随机性**：每次抽取由 `(seed, tick, 主体, 用途)` 派生，没有全局 RNG 游标，所以不同分支在同一 tick 用同一组外生随机数。雾港沿用原 RNG，快照里带上它的状态。
8. **V/R/K/D 只读**：V 来自目标定义和事实，R 来自宿主动作的可达性分析，K 来自证据，D 来自 sifter 部分匹配、承诺和未决表决。算不出来写 `null` 和原因，不填默认分。
9. **数据隔离**：`observation` / `candidates` 与 `labels` / `rollouts` 分文件存放；候选 ID 不带语义，展示顺序按种子打乱。

## 6. 真实缺口与风险

| 缺口 / 风险 | 处理 |
|---|---|
| 没有与雾港无关的宿主 | 新增 `RuleHost`，由 JSON 舞台包驱动；动作库共用，不为故事写代码 |
| 通用递归 motif 匹配（#16） | 保持 BLOCKED，不为凑分写特例 |
| 玩家和角色都是程序策略 | 偏好标签只对这些策略分布成立；真人评价标 BLOCKED |
| 代理分数可能只是在奖励“多干预”或“多事件” | 分量单独报告；和 NO_OP、随机合法比较；抽样人工看轨迹；独立审查 |
| 自编舞台可能彼此雷同 | 比较抹掉名字后的结构签名，跨集合不许重复 |
| 灯塔与雾港写死的触发器耦合 | `FogStage` 不用旧 `TriggerEngine`，旧模式照旧 |

## 7. 最小增量计划

| 阶段 | 内容 | 检查 |
|---|---|---|
| N1 | 舞台包与动作库、`RuleHost`、`FogStage`、视图、V/R/K/D 投影；三个试点舞台 + 灯塔固定真相 | G01–G04、26 项机制回归 |
| N2 | 候选（基础 + 组合）、唤醒、决策状态、异步与陈旧校验、快照 / 分岔 / 回放、四种基线、指标 | G05、G07、G08 |
| N3 | 扩充家族，三类数据，划分、泄漏检查、数据卡；先小批审核再定规模 | G06 |

不引入数据库、图计算库或训练框架；运行依赖仍只有 pydantic。
