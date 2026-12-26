# Loki

挂在传统游戏外面的叙事导演 / 外置 DM agent。被游戏内的时钟和事件被动唤醒，读结构化快照，只通过游戏开放的动词拨动世界，并把发生过的事沉淀成这个存档专属的神话。

```bash
uv venv .venv && uv pip install --python .venv/bin/python -e ".[api,dev]"
.venv/bin/loki run --ticks 240 --mask trickster
```

在浏览器里玩（仿终端页面，默认用 DeepSeek 当导演，key 放 `.env.deepseek`）：

```bash
.venv/bin/loki web            # 打开 http://127.0.0.1:18770
```

页面里输入「帮助」看命令：`观察` 出当前地点的字符画，`地图` 出全城地图和每个人的位置，
`去酒馆` / `去 3` / `谈米拉` 这类中文命令可以不带空格，Tab 补全，↑↓ 翻历史；底部有可点的出口和人物按钮。
记录写在 `runs/web/`，和 `loki run` 一样能 replay / stats。

叙事实验室（不需要模型）：

```bash
.venv/bin/loki lab stages
.venv/bin/loki lab run winter_loan --director search --view research
```

- 设计头脑风暴：[docs/00-brainstorm.md](docs/00-brainstorm.md)
- 文本试验场「雾港」：[docs/01-testbed.md](docs/01-testbed.md)
- 谋杀范本（密室等 5 个范本的剧情编排与多结局）：[docs/02-murder-templates.md](docs/02-murder-templates.md)
- 叙事实验室（通用舞台、导演小模型的训练环境和数据）：[状态与现行路线](docs/narrative/status.md) · [训练路线](docs/narrative/N4_Language_Model_Training_Addendum.md) · [阶段报告](docs/narrative/N0-N3_report.md) · [写舞台](docs/narrative/stage_authoring.md)
- 知识库（⭐ SimGrammar 等）：[docs/kb/](docs/kb/README.md)

## License

MIT — see [LICENSE](LICENSE).
