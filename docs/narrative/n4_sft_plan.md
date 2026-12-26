# 小语言模型训练方案（开训前定下）

2026-12-26。**还没有训练。** 评测程序和不需要显卡的部分有测试；加载模型、反向传播、存取检查点这几段还没在显卡上跑过，第一次上 Kaggle 先做几十步的试跑。

## 比什么

同一个基座 Qwen3-0.6B（Apache-2.0），LoRA，r=16。

| 组 | 训练内容 | 回答的问题 |
|---|---|---|
| 零样本 | 不训练 | 基座本来会多少 |
| `understand` | 结构理解 | 学理解有没有用 |
| `predict` | 状态预测 | 学预测有没有用 |
| `core` | 两者加合法性判断和故事来源的导演提案 | 合起来是否更好 |
| `core_search` | 再加搜索教师的选择 | 代理标签帮忙还是添乱 |

不学习的对照有两个：永远答最常见的答案，以及一套表面规则（原因就是前一件事、悬念都没结果、选不干预……）。放回真实宿主时，再和 NO_OP、手写规则、搜索、已冻结的 ranker 一起比。

## 怎么算过

验证集上，表面规则的各任务平均是 **0.513**，最常见答案是 0.327（`eval/narrative/n4/sft_baselines_val.json`）。

1. 训练后的模型要高过自己的零样本，也要高过 0.513。只赢零样本不算学到结构。
2. 至少三个种子，报每个种子，不挑最好的。
3. 分家族平均再汇总。单项退步要写出来。
4. `story.next` 和 `story.direct` 只查格式、引用和动作是否合规，不进总分：和原作不同不等于错。
5. 选模型和调参只看验证集。测试集只在方案定死后跑一次。现有测试家族开发时看过，不能当盲测，泛化结论要等封存的盲测家族。

## 怎么跑

```bash
python sft_run.py zero  --data DATA --out runs/zero --split val
python sft_run.py train --data DATA --out runs/core_s0 --recipe core --seed 0 --hours 8
python sft_run.py eval  --data DATA --out runs/core_s0 --split val
python -m loki.training.evaluate DATA --split val --pred zero=runs/zero/pred_val.jsonl --pred core=runs/core_s0/pred_val.jsonl
```

- 到点或被打断就停，同一条命令重跑接着训练，样本顺序和一口气跑完一致。
- 配置和数据哈希写在 `config.json`；换了设置还用旧目录会直接报错。
- 故事样本默认占抽样的 40%。按条数它只有 16%，直接混会被宿主数据盖住。这个比例是拍的，要在验证集上比一次。
- 超过 1,536 个 token 的样本整条不用，不截断。目前最长 1,251。

## 试跑时发现并改掉的

用本机 Qwen3-1.7B 答了二十几道题，只为检查程序，成绩没有意义。发现题目没写答案该用哪些字段，没训练过的模型只能乱猜，零样本会低得不公平。现在每道题末尾都写明答案格式（`loki-sft/2`）。
