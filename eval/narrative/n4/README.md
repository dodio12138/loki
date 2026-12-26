# 第一轮小 ranker 的结果（已冻结）

2026-12-26 冻结，只作对照。方案在 `../n4_ranker_plan.json`，运行前就已提交，不再修改。结论：**G09 未通过**，见 `docs/narrative/model_card_ranker.md`。

| 文件 | 内容 |
|---|---|
| `select.json` | 训练家族上的留一家族交叉验证，48 组配置 |
| `ranker_s0–s4.json` | 五个种子的权重 |
| `test.json` | 测试集评测和消融，只跑过一次 |
| `closed_loop.json` | 放回真实环境的 1,200 局 |
| `diagnose.json` | 只用训练集的诊断 |

以后的模型要拿这里的权重原样比较，不重新训练、不改阈值。这 6 个测试家族已经用过，不能再当盲测。
