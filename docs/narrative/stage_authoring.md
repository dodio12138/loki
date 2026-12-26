# 写一个舞台

一个舞台是 `src/loki/packs/narrative/<id>.json`，不需要写代码。加载时会检查引用、类型、权限和可解性，不合格就拒绝。

```bash
loki lab stages
loki lab run long_haul --seed 1 --player wanderer --director rule --view research --trajectory
loki lab run long_haul --format graph
loki lab fork archive_room --decision 2      # 同一快照，逐个候选推演对比
loki lab replay runs/lab/<记录>.jsonl
```

## 组成

| 键 | 含义 |
|---|---|
| `mechanism` | `mystery` / `reciprocity` / `collective`，只决定用哪组指标权重，不对应三套引擎 |
| `entities` `actors` | 地点、物资、任务；角色的 `cares`（看重哪个目标）、`warmth`（交情影响多大）、`bias`（性格偏向） |
| `init` | 初始事实，写法见 `stage.py` 开头 |
| `goals` | 每个目标有主人、`done`、`fail`、利害 |
| `hypotheses` `clues` | 假说是一组属性，线索透露其中一个属性。真相由种子抽取，之后谁也改不了。两条线索指向同一属性就是重复证据 |
| `groups` `decisions` | 走 V0.6 的 Group / Decision Contract |
| `use` | 从 `_lib.json` 里启用哪些公共动作、规则、motif |
| `actions` `rules` | 本舞台自己的动作和外生规则。公共动作够用就不要新写 |
| `opportunities` | 导演可以提议的机会。只能写 `open / hidden / needs / pressure / lull`，以及本包在 `circumstance` 里声明的谓词 |
| `waits` | 有意等待：到期之前不会因为“停滞”叫醒导演 |

## 角色怎么做决定

每个角色每个 tick 给自己能做的动作打分：对自己目标的贡献 + 交情 + 欠的人情 + 承诺 + 性格 − 成本 + 少量种子噪声，取最高的；都不够就什么也不做。
导演给的邀请和场合只是多了一个可选动作，角色不接，三个 tick 后记一条 `offer_passed`。

## 写之前先想清楚

1. 没有导演时，故事自己会怎么走？太顺或者必死都学不到东西。
2. 哪个机会在什么时候有用，换个时候就有害？
3. 失败和拒绝到得了吗？
4. 去掉名字以后，它和已有舞台是不是同一个结构？`structure_signature` 会查。
