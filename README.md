# Loki

Loki 是我一个人用 Python 写的实验项目，研究的是一个 0.6B 左右的语言模型能不能从好的故事结构中学会如何当叙事导演。

这里的导演类似跑团里的 DM，挂在已有的游戏外面，平时不出声，由游戏时钟或事件唤醒。它读取结构化的当前局面，可以提示一条线索，捎话请某个角色过来，安排一个说话的场合，下一场雨，也可以什么都不做。动作经过游戏规则校验后才能执行，不能修改已经发生的事，也不能替玩家和角色作决定。整局游戏有记录，可以重放，也可以从中途分叉。

训练数据取自公版作品，包括《祝福》《鸿门宴》《项链》《俄狄浦斯王》《麦琪的礼物》等。把故事拆成事件、因果关系、各角色掌握的信息和尚未解决的悬念，不保留原文，再结合实验环境中实际推演出的状态变化做监督微调。

目前整理了 45 部作品，由 ChatGPT 标注，另一个模型阅读原作后逐条核对，尚未经过人工审核。第一批 23 篇中有 5 篇存在事实标注错误，已经修正。详见[数据卡](docs/narrative/data_card.md)和[核对记录](docs/narrative/story_verification.md)。

实验对照包括不干预、手写规则、搜索和未经训练的同一语言模型。之前训练过一个只有 101 个参数的排序模型，结果比手写规则好，但还不如什么都不做，因此保留作对照。

目前训练数据、评测程序和训练脚本已经写好，语言模型还没开始训练，也没有真人试玩数据。具体见[研究现状](docs/narrative/status.md)和[训练方案](docs/narrative/n4_sft_plan.md)。项目[最初的设计想法](docs/00-brainstorm.md)也保留在仓库里。

## 运行

现在有一个叫[雾港](docs/01-testbed.md)的文字试验场，里面有一个灯塔密室案，终端和网页都能玩。另外还有 29 个不依赖模型就能运行的实验舞台，见[舞台编写说明](docs/narrative/stage_authoring.md)。

安装：

```bash
uv venv .venv && uv pip install --python .venv/bin/python -e ".[api,dev]"
```

不用模型，看它自己跑一局：

```bash
.venv/bin/loki run --ticks 240 --mask trickster
```

跑一个小舞台：

```bash
.venv/bin/loki lab run winter_loan --director search --view research
```

自己在网页里玩，打开 [http://127.0.0.1:18770](http://127.0.0.1:18770) ，默认用 DeepSeek 当导演，key 放 `.env.deepseek`：

```bash
.venv/bin/loki web
```

## 许可

[MIT](LICENSE)
