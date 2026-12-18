# 01 · 文本试验场「雾港」

> 状态：v0.2（2026-11-22）：加入事件溯源重放、分叉、因果追溯。Mock 后端完整跑通；Claude、llama.cpp 后端已写好，**还没有用真模型跑过**。

## 跑起来

```bash
uv venv .venv && uv pip install --python .venv/bin/python -e ".[api,dev]"
.venv/bin/loki run --ticks 240 --mask trickster          # 自动玩家跑 10 天，离线 Mock
.venv/bin/loki run --mask norn --quiet                    # 只看导演视角
.venv/bin/loki run --mask wolf --no-director              # 只看玩家视角
.venv/bin/loki play                                       # 自己玩（help 看命令）
.venv/bin/loki replay runs/<run>                          # 只读 journal 重放，逐 tick 核对，不调用任何模型
.venv/bin/loki fork runs/<run> --at 100 --mask wolf       # 第 100 tick 之前照记录重放，之后换面具实时跑
.venv/bin/loki trace runs/<run> [事件id] [--type npc_line] # 沿因果链追溯"为什么"
.venv/bin/loki run --backend claude                       # T1 Haiku 5.5，T2/T3 Opus 5.5（需要 API 凭证，会产生费用）
.venv/bin/loki run --backend llama --model-path x.gguf    # 嵌入式本地模型（需要 .[local]）
.venv/bin/python -m pytest -q tests
```

每次运行写入 `runs/<时间>-<面具>-s<种子>/`：
- `journal.jsonl`：**事件溯源日志**，是这一局的唯一真相来源（见下一节）
- `wakes.jsonl`：每次唤醒的**完整输入（WakeContext）+ 输出 + 被拒绝的理由 + 动词回执**，可以完整复盘
- `loki_state.json`：Loki 的记忆
- `world.json`、`story.txt`：世界终态、玩家视角的故事

## 事件溯源：重放、分叉、追溯

参考 SimGrammar 的 [event-sourced-sim-runtime](kb/simgrammar.md) 赌注。一局里只有两类东西是非确定性的：**玩家输入**和**模型输出**。其余部分（规则、种子化 RNG、校验、提交）都是确定性代码。所以 `journal.jsonl` 只记四种行：

| 行 | 内容 |
|---|---|
| `header` | 种子、初始面具、Pack、后端、玩家类型，以及所有**切换点**（分叉在哪个 tick 换了面具或玩家） |
| `player` | 每一次玩家输入（`choose` / `spare_or_kill`），按顺序 |
| `model` | 每一次模型输出，按 `wake_id` 索引。**在校验之前记录**，所以重放时 Validator 会在同一份输入上重新跑一遍 |
| `tick` | 每个 tick 结束时的世界摘要和 Loki 状态摘要（sha256 前 16 位） |

- **重放**：不给任何后端（不可能调用模型），从 journal 读输入，逐 tick 比对摘要；报告第一个不一致的 tick。
  脚本玩家在重放时也会算一遍，并与记录核对，这样它的 RNG 始终和世界同步。
- **分叉**：分叉点（含）之前照记录重放，并逐 tick 核对；该 tick 的摘要写完之后再切换面具、后端或玩家，然后实时往下跑。
  分叉出来的局把切换点写进头部，所以它本身也能完整重放；分叉的分叉也可以。
- **回归**：改了 Validator、规则或触发器之后，用同一个 journal 重放，第一个不一致的 tick 就是改动开始起作用的地方。
- **因果追溯**：每个事件带 `causes`（引起它的事件、beat_id 或 wake_id），每次唤醒记录 `caused_by`（触发事件和完成的故事模式所含事件）。
  `loki trace` 从任意事件往回走到世界自己的根因。例如：

```
e00114 第4天18时 npc_line 米拉「今晚……你最好早点睡。别喝最后那杯。」 [Loki]
  ← Beat w0012.b1 [complication] 公会不亲自动手，而是收买了米拉
    ← 唤醒 w0012 [T2] 触发：clock_filled(guild_revenge) → 意图：让报复从最信任的人那里来
      ← e00096 clock_filled 盗贼公会的报复
        ← e00095 clock_advanced「与维克丝交手」
          ← e00094 fight 维克丝 → 玩家
            ← e00093 attacked 维克丝 → 玩家
```

**实测**（10 个游戏日，Mock 后端）：
- 重放 240 tick 用时 0.9s；35 次模型输出和 243 次玩家输入全部取自 journal，240 个 tick 的摘要全部一致。
- 同面具分叉与原局 240 个 tick 完全相同；在 t100 换成饿狼面具，第一个不同出现在 t101。
- journal 约 4.8 KB/游戏日（约为存档体积的 4%/游戏日）。
- 每 tick 开销约 4–6 ms。编年史是只追加的，所以用增量哈希，开销不随游戏时长增长。

**测试覆盖**（`tests/test_replay.py`）：
- 精确重放。
- **不设种子的随机后端**（模拟 LLM）：同一个种子跑两次结果不同，但每一次都能被逐字节重放。
- 篡改某次模型输出后，恰好在那个 tick 报出第一个不一致。
- 篡改玩家输入后，在对应 tick 报错。
- 分叉只在分叉点之后出现分歧，分叉局本身也可重放。
- 追溯能从 Loki 事件一路走到世界根因。

**已知限制**
- journal 记录的是 Loki 的决策，不是模型的原始响应文本，也不含 prompt（prompt 可以从 `wakes.jsonl` 的 WakeContext 重建）。
- 版本号不同的 journal 会拒绝重放；代码改动导致的不一致只会报"从哪个 tick 起不同"，不会自动解释原因。
- 摘要只能说明"不一样"，要知道哪里不一样，需要对比两局的 `world.json` / `loki_state.json`。

## 本地模型（llama.cpp）实测记录

**环境**：Intel i9-9980HK（8 核 16 线程，AVX2）、32 GB、AMD Radeon Pro 5600M；llama-cpp-python 0.3.37。
**模型**：`models/Qwen3-1.7B-Q8_0.gguf`（Qwen 官方仓库，1.83 GB，sha256 已核对）。

### 在 Intel Mac 上装 llama-cpp-python 的坑
1. llama.cpp 的 **Metal 着色器在 AMD 显卡上编译失败**（uint64 不能作为缓冲区类型）。而且只要编进了 Metal，
   **就连 `n_gpu_layers=0` 的纯 CPU 模式也无法创建 context**。
2. llama-cpp-python 的 `CMakeLists.txt` 在 Apple 平台上**强制**打开 Metal（`FORCE`），并且在 x86_64 上**强制关闭** AVX/AVX2/FMA/F16C，
   所以 `CMAKE_ARGS=-DGGML_METAL=OFF` 不起作用。解决办法：把源码拷出来，去掉这两段强制设置，再从本地路径安装：
   ```bash
   CMAKE_ARGS="-DGGML_METAL=OFF -DGGML_BLAS=ON -DGGML_BLAS_VENDOR=Apple -DGGML_NATIVE=ON" \
     uv pip install --python .venv/bin/python --reinstall --no-deps <打过补丁的 llama-cpp-python 源码目录>
   ```
   装好后可以用 `llama_cpp.llama_print_system_info()` 确认：应当显示 `AVX2 = 1 | FMA = 1 | ACCELERATE = 1`，并且 `otool -L` 里没有 metal。
3. **线程数**：`n_threads_batch` 默认取逻辑核数（16），prompt 处理反而慢一倍。设成物理核数 8：36 → 73 tok/s（已写进 `LlamaCppBackend`）。
4. **Accelerate BLAS 比 llama.cpp 自带内核快**：prompt 处理 73 vs 47 tok/s（1080 token）。

### 第一局实测：Qwen3-1.7B，种子 7，诡计者面具，7 个游戏日（2026-11-22）

测试时机器负载约 3–14，数字基本可信。命令：`loki run --ticks 168 --backend llama --model-path models/Qwen3-1.7B-Q8_0.gguf`

| 指标 | Mock 基线 | Qwen3-1.7B |
|---|---|---|
| LLM 唤醒次数 | 25 | 47（其中 12 次以上是闹钟连锁引起的） |
| 降级到 Mock | 0 | **0**（47 次输出全部通过严格 schema） |
| 单次延迟 | — | 平均 35.4 s，最长 72 s（输入约 1400–1600 token，其中约 800 token 走 KV 缓存；输出约 220 token） |
| 每游戏日 token | 0 | 约 12.5k（本地推理，没有费用） |
| Beat 提议 / 保留 | 13 / 13 | **37 / 3（保留率 8%）** |
| 埋下的线索 / 揭示 | 1 / 1 | 3 / 0 |
| 传说 | 3 | 0 |
| 重放 | ✓ | ✓ 47 次模型输出、171 次玩家输入，**0.13 s** 复现了整局（实际推理用了约 28 分钟） |

**暴露出来的三个问题**
1. **照抄示例**：system 里那个完整示例被小模型当成了答案。第一次决策几乎逐字复制了"收买米拉"
   （碰巧合法，就通过了）；之后十几次都想再放同一个 `item.guild_coin`、再开同一个 `th.mira_bribed`，全部被 Validator 拒掉。
2. **闹钟连锁**：几乎每次决策都给自己定闹钟，闹钟响了又是一次唤醒，接着再定闹钟……
   → **已修**：Validator 限制同时最多 2 个待响闹钟，间隔至少 6 小时。这条规则与模型无关。
3. **陷进自编的剧情，忽视真实事件**：后半局的意图几乎都是"维克丝的误判"（它自己编的）的各种变体，而且几乎没有动作。
   与此同时，真实发生的故事没有得到回应：鲁克被放过后又伏击玩家（bitten_hand）、玩家第三次放过鲁克（mercy_thrice）。
   T3 反思只写了档案，一条传说也没有。

**事件溯源在这里的用处**：改完闹钟规则后，用同一个真模型 journal 重放，第一个不一致的 tick 是 t32，
正好是第一次被新规则拒掉闹钟的那次唤醒。之前的部分完全一致。不用重新花 28 分钟推理，就能看到规则改动从哪里开始生效。

**结论**：1.7B 能稳定产出**格式合法**的决策（语法约束解码有效），但让它**自由创作**导演决策，质量不够。
下一步的方向：
- **A. 枚举候选 + 小模型选择**（SimGrammar 第 8 章"把选择约束在引擎枚举出的动作里"）：先由规则层或 Pack 模板针对当前触发器生成 3–6 个候选 Beat，
  小模型只负责挑一个，并写台词 / 低语。语法约束可以把选择限定在候选 id 的枚举里。这样能从结构上避免照抄和跑题。
- **B. 换 4B 模型**（Qwen3-4B Q4_K_M，2.5 GB）：自由生成的质量预计更好，但延迟约翻倍，照抄和跑题的问题不一定能解决。
- 去掉 few-shot 示例，或者换成抽象的占位示例（和 A 不冲突）。

## 一次唤醒怎么走

```
sim.step() ──events──► Loki.observe()
                         ├─ memory.record          编年史（只追加）
                         ├─ pacing.update          张力曲线
                         ├─ sifter.feed            故事模式增量匹配
                         └─ triggers.check         要不要醒？醒到哪一级？
                               │ 没有触发 → 返回（绝大多数 tick）
                               ▼
                         build_wake → WakeContext  按焦点组装：快照、近事、检索回忆、线程、线索、传说、lore
                               ▼
                         brain.run
                           T0 rules（Pack 里的规则，最具体者胜）── 可升级 ──┐
                           T1/T2 后端.generate("decide") ◄─────────────────┘
                           T3 后端.generate("reflect")
                           任何后端失败 → 降级到 Mock
                               ▼
                         validator.validate        动词白名单、实体存活、预算、公平诡计、低语冷却
                               ▼
                         commit                    adapter.apply(动词) / 记账（线索、线程、档案、议程、闹钟）
```

## 代码地图

| 文件 | 职责 |
|---|---|
| `src/loki/protocol.py` | 游戏 ↔ Loki 协议：Event、VerbSpec、WakeContext、Decision、Reflection；**根据游戏注册的动词动态生成给 LLM 的严格 schema** |
| `src/loki/core/runtime.py` | 主循环、上下文组装、提交、存档 |
| `src/loki/core/journal.py` | 事件溯源日志、重放源（ReplaySource）、不一致（Divergence） |
| `src/loki/core/trace.py` | 因果追溯 |
| `src/loki/core/triggers.py` | 被动激活：黎明、进度钟满格/将满、入睡、发现线索、重大事件、故事模式、无聊、濒危、自定闹钟、伏笔到期 |
| `src/loki/core/sifter.py` | Story Sifter（Winnow 式增量部分匹配，支持 `?变量` 绑定、`min_gap`、时间窗） |
| `src/loki/core/memory.py` | 分层记忆：Chronicle / Threads（债务）/ Plants / Dossiers / Legends / Agenda / Alarms |
| `src/loki/core/pacing.py` | 张力曲线 → `advice: escalate / hold / ease` |
| `src/loki/core/validator.py` | Proposal → **Validate** → Commit |
| `src/loki/core/rules.py` | T0 规则匹配（Ruskin 式事实表） |
| `src/loki/core/masks.py` | 四张面具：诡计者 / 命运编织者 / 吟游诗人 / 饿狼 |
| `src/loki/core/prompts.py` | system（稳定，可缓存）+ user（WakeContext JSON） |
| `src/loki/core/worldpack.py` + `src/loki/packs/fog_harbor.json` | 世界观包：正典、基调、母题、lore、故事模式、T0 规则 |
| `src/loki/backends/` | `mock.py` 离线启发式 · `llama.py` llama.cpp 嵌入式 · `claude.py` Claude API |
| `src/loki/host/` | **宿主游戏**：`world.py` 状态、`sim.py` 规则、`verbs.py` 开放给 Loki 的动词、`adapter.py` 桥接、`player.py` 玩家策略、`render.py` 表现层、`session.py` 一局游戏的接线（记录玩家输入、写 tick 摘要、处理切换点） |

接真游戏时，只需要重写 `host/` 这一层（Adapter + 动词表），再换一个 World Pack。

## 雾港的内容

- **7 个地点**：港口、集市、酒馆、神殿、鼠巷、旧灯塔、北方林道
- **8 个 NPC**，有日程、态度、信念（可以是谣言），有些有秘密（真相层）
- **3 个进度钟**：盗贼公会的报复（满格默认触发伏击）、风暴季、灯塔之秘
- **5 个故事模式**：三次放过同一个敌人、恩将仇报、惯偷、重返杀人现场、老乞丐的信任
- **9 个 Loki 动词**：npc_say、spread_rumor、set_weather、place_item、shift_attitude、move_npc、advance_clock、schedule_happening、set_flag

## Mock 跑出来的一条完整弧线（种子 7，诡计者）

1. 玩家多次招惹公会 → 「公会的报复」满格（T2 唤醒）
2. 诡计者面具没有直接派刺客，而是**收买米拉**：在酒馆柜台下藏一枚公会铜币（埋线索 `clue.mira_bribed`），并让米拉闪躲地说「今晚别喝最后那杯」，同时开线程 `th.mira_bribed`，给自己定了 30 小时后的闹钟
3. 11 小时后玩家调查酒馆、找到铜币 → `plant_found`（T1）→ **reveal** 兑现线索，米拉哽咽摊牌，线程关闭
4. 与此同时，Sifter 发现玩家第三次放过鲁克 → 「鲁克欠你一条命」开新线程，流言传开
5. 每晚入睡时 T3 反思：「镇上有人说，外乡人的刀从不见血——鲁克就是活证据。」（失真 0.61）

同一个种子、换面具，世界走向就不同：命运编织者和饿狼不会收买米拉，吟游诗人几乎不插手，玩家的轨迹也随之完全改变。

## 已验证 / 未验证

- ✅ 16 个测试（其中 7 个关于重放、分叉、追溯，见上节），以及：LLM schema 严格（所有对象 `additionalProperties: false`）、Claude SDK 能转换该 schema、llama.cpp 用的内联 schema 无 `$ref`、Mock 输出符合 LLM schema、Sifter 部分匹配和 min_gap、Validator（公平反转、死者不行动、降级、预算）、确定性与存档往返、4 面具 × 5 种子不崩
- ⚠️ **Claude 后端**：请求构造过了 SDK 的 schema 转换，但**没有真正调用过 API**
- ⚠️ **llama.cpp 后端**：代码按 llama-cpp-python 的 JSON Schema 模式写，**没有安装、没有跑过**，需要一个 GGUF 模型
- ⚠️ Mock 的叙事是模板，偏重复（比如多次「祭司恰好路过」）。它只用来证明管线和记账，叙事质量要看真模型

## 下一步候选

1. **用真模型跑同一个种子**（现在可以录下一局真模型的 journal，之后免费重放、分叉，把同一个局面交给不同面具或后端处理），和 Mock 对比：决策质量、被 Validator 拒绝的比例、延迟和成本
2. 本地模型选型：中文能力强的 4B–8B 指令模型（Q4 量化），测 T1 能否稳定产出合法决策
3. 叙事质量评估：把 `wakes.jsonl` 喂给评审模型打分（连贯性、伏笔回收率、能动性）
4. 检索升级：实体重叠 → 向量检索；Lore 从关键词 → 语义匹配
5. 读档机制：「神记得被抹去的时间线」
6. 第二个 World Pack（换一种类型的世界），验证泛化

## DeepSeek API 实测（2026-11-22）

接入：`loki run --backend deepseek`（默认 `deepseek-flash`，`--ds-model deepseek-v4-pro` 可换，`--ds-thinking` 让 T2/T3 开思考）。
key 放环境变量 `DEEPSEEK_API_KEY` 或项目根的 `.env.deepseek`（已 gitignore）。
DeepSeek 没有 json_schema 输出模式，用 `/beta` 的 strict 函数调用代替：输出模型包装成唯一函数 `emit` 并强制调用；
`strict_schema()` 把 schema 改成"所有字段 required、去掉 min/maxLength/Items"，真正的约束仍由 Pydantic 本地校验，坏 JSON 重试一次。

同种子（seed 7、trickster、168h）三局对比：

| | Qwen3-1.7B | flash（修复前） | flash（加线程阀门后） |
|---|---|---|---|
| LLM 唤醒（T2） | 47（6） | 75（52） | 55（17） |
| 降级 | 0 | 0 | 1 |
| 平均延迟 | 35.4s | 8.1s | 7.5s |
| Beat 保留率 | 8% | 91% | 88% |
| 线程 开/关/弃 | 2/1/0 | 49/7/1 | 26/22/1 |
| 线索 埋/揭 | 3/0 | 26/25 | 21/19 |
| 传说 | 0 | 22 | 23 |
| 每游戏日 token | 1.3 万 | 14.4 万 | 7.2 万 |
| 一周花费 | 0 | $0.16–0.31 | $0.08–0.16 |

修复前的问题是线程只开不收：每条到期线程单独触发 T2，Loki 回应时又开新线。加的阀门：
同时开着的线程上限 6（`budget.thread_slots` 告诉模型剩余名额，满了先 close/abandon）；
同一时刻到期的线程合并成一个 thread_due 触发；拖欠超过预计时长两倍的线程自动作废。
另外修了：传说近似去重（相似度 ≥0.75）、档案时间戳前缀重复、`place_item` 不能把物品直接塞给 player。

遗留：strict 模式并不完全可靠——有一次模型把 `plants` 放错了层级，重试后仍失败，降级到 Mock。
