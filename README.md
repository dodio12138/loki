# Loki

Loki is a narrative director that sits outside a game, a bit like a DM. It wakes on a clock tick or an event, reads the current state, and suggests one small move: a line for a character, a rumor, a change in the weather. The game checks the move before running it. Loki never decides for the player or the characters.

The current question is a plain one: can a language model run a story to its end without contradicting itself?

Left alone, it can't. In an early murder mystery it invented a seventh man at the door, gave him dry shoes and a lamp, kept him going for forty in-game hours, then marked the thread as solved with the wrong answer. So the game now keeps the books:

- **Memory.** Each character remembers what they saw, heard, said and lied about. The game records this from who was in the room. The model can't edit it.
- **Lines need a source.** A line has to point at one of the speaker's own memories, or be marked as a lie or a guess. A second pass checks it. A rejected line gets one rewrite.
- **Threads need evidence.** A thread closes only on something the player actually saw. Whatever is still open gets settled in the ending.

```
Draft    Pip: "He... he left me something. I can't say."
Check    Nobody left Pip anything.
Rewrite  Pip: "He never talks about that night. I don't ask."
```

## The Lighthouse

A locked-room mystery you play in the browser, in Chinese. Look over the scene, talk to people, press them on something they said, or put a clue next to it and ask them to explain. They answer from their own memory, or lie, and they remember what you asked.

```bash
uv venv .venv && uv pip install --python .venv/bin/python -e ".[api,dev]"
.venv/bin/loki web --backend mock   # free, but the characters are dull
.venv/bin/loki web                  # needs a DeepSeek key in .env.deepseek, stops at about ¥2 a game
```

## Where it stands

- With a fake model that breaks the rules on purpose, 50 of 50 games reach an ending and the audit finds nothing wrong.
- With a real model (deepseek-flash), all six test games reached an ending and passed the same audit. Reading them line by line still turned up 2 to 5 slips a game, such as a character mentioning something nobody had shown them. That is over the limit I set, so it doesn't count as solved. The latest fixes haven't been tried with a real model yet.
- The new conversation screen has only been tested with the fake model.
- Whether the stories are any good is a separate question, and still open. In a blind test the version where the hero succeeds was not the one I preferred.

Docs are in Chinese: [status](docs/narrative/status.md), [keeping the story straight](docs/narrative/legality.md), [the test world](docs/01-testbed.md), [design notes](docs/00-brainstorm.md).

[MIT](LICENSE)
