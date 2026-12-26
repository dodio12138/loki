# Loki 叙事导演研究档案

本目录保留独立版本与研究阶段记录。V0.1–V0.3 是按原先公开讨论重新整理的历史记录，不冒充此前已有文件；V0.4–V0.6 及动力学记录保留此前交付的原文件内容。先读上位训练规格，再按阶段需要阅读，**未完成实验不得冒充实际训练结果**。

## 上位开发任务
- [雾港 NPC 社交垂直切片 V1.0](../Loki_NPC_Social_Slice_Development_and_Acceptance_V1.0.md)
- [Phase II 叙事量化与导演训练规格 V1.0](../Loki_Narrative_Director_Training_Spec_V1.0.md)

- [Narrative Lab V1.0 开发实施规范](Loki_Narrative_Lab_Implementation_Spec_V1.0.md)：导演权限、通用舞台、组合候选、偏好数据、阶段验收及 Agent 起手式（计划，非已完成实验）。

## 独立版本
| 文档 | 主要内容 | 状态 |
|---|---|---|
| [V0.1](Loki_Narrative_Core_V0.1_Research_Record.md) | 叙事原语、六类基本要素 | 讨论历史记录 |
| [V0.2](Loki_Narrative_Core_V0.2_Research_Record.md) | 七个经典故事、四层表示 | 人工压力测试历史 |
| [V0.3](Loki_Narrative_Core_V0.3_Research_Record.md) | 八个留出故事、Evidence/World、图语法 | 人工验证与设计记录 |
| [V0.4](Loki_Narrative_Core_V0.4.md) | 类型、语义、语法、执行规范 | 39 个最小参考测试通过 |
| [V0.5](Loki_Narrative_Core_V0.5.md) | 群体、共同目标、协调 | 59 个参考测试通过 |
| [V0.6](Loki_Narrative_Core_V0.6.md) | 轻量语义收敛、Decision/Continuity Contract | 84 PASS、1 BLOCKED；新固定机制集 25/26 |
| [叙事动力学与轨迹研究记录 V0.1](Loki_Narrative_Dynamics_and_Trajectory_Research_Record_V0.1.md) | V/R/K/D、反事实轨迹与偏好数据 | 讨论记录，训练未执行 |

V0.6 的 25/26 是人工定义的结构机制微测试通过率，不是全人类故事覆盖率或模型理解准确率；完整游戏宿主、通用递归图匹配及训练仍待研究。参考代码与测试包各版本已独立交付；V0.6 原始参考包也已同步至下方路径，不替换运行时工程代码。

## V0.6 原始参考包
- [Loki_Narrative_Core_V0.6_Lean_Reference_Kit.zip](reference/Loki_Narrative_Core_V0.6_Lean_Reference_Kit.zip)（62,395 bytes；SHA-256 `99d579e899853af887371c84c77b46b1a913c54f3df9b180a898e458b94b9059`）。
- 解压后进入 `loki_v06_kit`，运行 `python3 -m unittest discover -s tests -v`。这是独立参考实现，不覆盖生产宿主；已有 84 PASS、1 BLOCKED 的历史日志，开发时应重新执行。

## 下一轮
从 V/R/K/D 与 Narrative Decision Sample 出发研究叙事结构偏好蒸馏的数据生成、标注、SFT/偏好学习及独立评估。保持底层轻量，优先复用状态、事件、主体、证据与权限，不为每个故事添加特例。
