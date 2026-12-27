# Loki

Loki is a narrative director that sits outside a game, a bit like a DM. It wakes on a clock tick or an event, reads the current state, and suggests one small move. The game checks the move before running it. Loki never decides for the player or the characters.

To train a small model for this job, we break public-domain stories into events: who did what, why, who knew, what was still open, and what a director could do at that point.

```
The Feast at Hong Gate, event 13

What      Xiang Zhuang starts a sword dance. Xiang Bo joins in and shields Liu Bang.
Why       Xiang Bo and Liu Bang agreed to join their families by marriage (event 7).
          Fan Zeng told Xiang Zhuang to kill Liu Bang during the dance (event 12).
Knows     Xiang Yu is unaware of the plan. Zhang Liang suspects it.
Open      Can Fan Zeng still get rid of Liu Bang at this feast?
Director  Give Zhang Liang a chance to step outside. What he does there is up to him.
```

63 stories so far. Two short training rounds are done (one seed each, validation set only): the model learned the rules of the test world, but has barely improved on story structure.

## Run

```bash
uv venv .venv && uv pip install --python .venv/bin/python -e ".[api,dev]"
.venv/bin/loki run --ticks 240 --mask trickster   # plays by itself, no model needed
.venv/bin/loki web                                # play in the browser, needs a DeepSeek key in .env.deepseek
```

Docs and in-game text are in Chinese: [status](docs/narrative/status.md), [the test world](docs/01-testbed.md), [design notes](docs/00-brainstorm.md).

[MIT](LICENSE)
