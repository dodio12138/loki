# Loki

给游戏用的外置叙事导演。游戏照常跑自己的规则，Loki 在旁边看着；时钟走到某一刻，或者出了什么事，它才醒来，通过游戏开放的几个动作推一下局面，比如捎句话、下场雨、给某人一个开口的机会。

> An external narrative director for games: it wakes on events, proposes small structured interventions, and lets the game validate and execute them.

## 在研究什么

**一个小语言模型，能不能从好故事的结构里学会当导演？**

大模型写得出漂亮句子，但让它管一整局游戏的剧情，常见的毛病是节奏乱、忘事、替角色和玩家作决定。Loki 把这件事拆成三步来试：

1. **模型只提议，世界说了算。** 导演只能动环境、消息和场合，不能改写已经发生的事，也不能替任何人作决定。每个提议都要经过校验才落地，全程可以重放和分叉。
2. **学结构，不学文风。** 把公版作品拆成事件、因果、谁知道什么、哪些悬念还没收，不保留原文；再配上真实推演出来的状态变化，用来训练 0.6B 级的小模型。
3. **看它是不是真的学会了。** 和什么都不做、手写规则、搜索、没训练过的同一个模型放在一起比。“不插手”也是正确答案之一，而且很难打败。

## 现在到哪了

| 部分 | 状态 |
|---|---|
| 文字试验场「雾港」，含灯塔密室案 | 能玩，终端和网页都行 |
| 叙事实验室：29 个小舞台，可重放、可分叉、可反事实推演 | 完成；其中 11 个达到现在的质检标准 |
| 第一轮小排序模型（101 个参数） | **没过线**：比手写规则好，比不干预差。已冻结作对照 |
| 故事语料 | 45 个作品家族，事实对照过原作；还在扩充 |
| 训练数据、评测程序、训练脚本 | 写好了 |
| 小语言模型 | **还没有训练** |

标注和核对都由模型完成，没有人工审核，也没有真人试玩数据。细节和没做到的地方都写在[状态页](docs/narrative/status.md)里。

## 跑起来

```bash
uv venv .venv && uv pip install --python .venv/bin/python -e ".[api,dev]"
```

不需要模型，先看它自己跑一局，或者看实验室里的一个小舞台：

```bash
.venv/bin/loki run --ticks 240 --mask trickster
.venv/bin/loki lab run winter_loan --director search --view research
```

自己玩（打开 http://127.0.0.1:18770 ，输入「帮助」看命令；默认用 DeepSeek 当导演，key 放 `.env.deepseek`）：

```bash
.venv/bin/loki web
```

## 文档

- [最初的设计想法](docs/00-brainstorm.md) · [雾港试验场](docs/01-testbed.md) · [谋杀案范本](docs/02-murder-templates.md)
- 研究部分：[状态与路线](docs/narrative/status.md) · [训练路线](docs/narrative/N4_Language_Model_Training_Addendum.md) · [训练方案](docs/narrative/n4_sft_plan.md) · [数据卡](docs/narrative/data_card.md) · [样本格式](docs/narrative/sft_format.md) · [故事核对记录](docs/narrative/story_verification.md)
- [写一个新舞台](docs/narrative/stage_authoring.md) · [阶段报告 N0–N3](docs/narrative/N0-N3_report.md) · [知识库](docs/kb/README.md)

## License

MIT，见 [LICENSE](LICENSE)。
