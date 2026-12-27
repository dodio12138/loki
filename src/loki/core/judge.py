"""审稿：词表认不出来的，交给模型逐句核对。

写稿和审稿分开：审稿只看“这个人记得什么、真的发生过什么”，不管精不精彩。
结论跟着模型输出一起写进 journal，重放时直接用，不再问模型。审不成就当全都没过：宁可少说一句。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SYSTEM = """\
你是审稿人。故事好不好看不归你管，你只挑没来历的内容。每条都有编号和种类，逐条对照给你的“记忆”和“真的发生过的事”。

- 照记忆说：内容必须都在依据那条记忆里。语气、态度、骂人、反问可以加；多出来的人、物、时间、经过不行。
- 括号里的动作、神情随便写，不用有来历。
- 猜测：可以反问、表态、威胁、拒绝、打岔、猜。不能把一件事当成发生过的或确实有的来说，除非在说话人的记忆或公开的事里。
  例：“他塞给我的，说等灯亮了再给”说了一件发生过的事，记忆里没有，就不行。
- 说谎：可以否认、歪曲记忆里有的事。不能借说谎添出没有过的人、物、约定。说的其实是真话，也不行。
- 传言：可以是错的、夸大的，但说的人、物得是有的；标了来源的，要和来源对得上。
- 低语：可以打谜语，不能点出没有出现过的东西或没发生过的事。
- 新事实：不能和真相、公开的事、任何人的记忆冲突。
- 笔记、进展：是导演记给自己看的账，写成发生过的，就必须真的发生过。“可能”“像是”“想”这样的判断可以。提案被退回的事等于没发生；这一批里的台词还没说出口，也不算发生过。
- 同一个人的话，和他自己以前说过的打架，不行（说谎除外）。先说没见过、没去过，后面又说见过、去过，就是打架。
- 说话人不该知道玩家手里有什么、在哪找到的，除非玩家给他看过或有人告诉过他。
- “二十年前那晚”和“昨夜”是两件事，说混了不行。
- 约好了将来要做的事（几点在哪见），游戏里没有这回事，不行。

只列出不行的，写编号和理由（20 字以内，指出是哪件事没来历）。都行就给空列表。不要因为含糊、难听或无聊就退。"""


class Fault(BaseModel):
    model_config = ConfigDict(extra="forbid")

    n: int = Field(description="有问题的那条的编号")
    why: str = Field(description="哪件事没来历或对不上，20 字以内")


class Faults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    faults: list[Fault] = Field(description="只列有问题的；没有就给空列表")


REWRITE = """\
你替导演改台词。下面几句被退回了，因为里面有没来历的内容。只用给你的记忆、公开的事和真的发生过的事重写，不许添任何新的人、物、经过、约定。

- 最好的写法是照记忆说（mode=memory，basis 填那条记忆的编号）：把他真的见过、听过的事，用他的口气讲出来，可以只讲一半，可以讲得不情愿。
- 或者说谎（mode=lie，basis 填他想瞒的那条记忆，不能是他公开说过的话）：只否认或歪曲已有的事。
- 或者猜测、反问、表态（mode=guess，basis 留空）：最多 40 个字，不讲发生过的事。
- 玩家刚问了话的，要让人听得出是在回答这句话。
- 不要和他以前说过的话重复，也不要打架。台词简短，符合人物。
- 实在没什么可说，line 留空。"""


class Line(BaseModel):
    model_config = ConfigDict(extra="forbid")

    n: int = Field(description="被退的那句的编号")
    line: str = Field(description="重写后的台词；不说就留空")
    tone: str
    mode: Literal["memory", "lie", "guess"]
    basis: str


class Lines(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lines: list[Line]


def speech(out: Any) -> dict[str, dict[str, Any]]:
    """台词的键 -> 它的参数（可以就地改）。"""
    return {f"beat:{i}:{j}": c.args for i, b in enumerate(getattr(out, "beats", [])) for j, c in enumerate(b.verbs) if c.verb == "npc_say"}


def rewrite_prompt(back: list[tuple[str, dict[str, Any], str]], context: str, asked: str) -> str:
    return (context + (f"\n\n# 玩家刚才\n{asked}" if asked else "") + "\n\n# 被退回的台词\n"
            + "\n".join(f"{n}. {a.get('npc')}：「{a.get('line')}」 退回理由：{why}" for n, (_, a, why) in enumerate(back, 1)))


def items(out: Any, only: set[str] | None = None) -> list[tuple[str, str, str]]:
    """一次输出里要审的内容：[(键, 说话人, 描述)]。键用来把结论对回原处。"""
    got: list[tuple[str, str, str]] = []
    kinds = {"memory": "照记忆说", "lie": "说谎", "guess": "猜测"}
    for i, b in enumerate(getattr(out, "beats", [])):
        for j, c in enumerate(b.verbs):
            a, key = c.args, f"beat:{i}:{j}"
            if c.verb == "npc_say":
                src = f"，依据 {a.get('basis')}" if a.get("basis") else ""
                got.append((key, a.get("npc", ""), f"{a.get('npc')} {kinds.get(a.get('mode'), '？')}{src}：「{a.get('line')}」"))
            elif c.verb == "spread_rumor":
                got.append((key, a.get("npc", ""), f"{a.get('npc')} 传言，来源 {a.get('basis') or '没有'}：「{a.get('content')}」"))
            elif c.verb == "add_fact":
                got.append((key, a.get("known_by", ""), f"新事实（{a.get('known_by')} 知道）：{a.get('text')}"))
            elif c.verb == "place_item":
                got.append((key, "", f"新放一件东西（算新事实）在 {a.get('holder')}：{a.get('desc')}"))
    if getattr(out, "whisper", ""):
        got.append(("whisper", "", f"低语：{out.whisper}"))
    got += [(f"note:{i}", "", f"笔记（{n.entity}）：{n.note}") for i, n in enumerate(out.dossier_notes)]
    got += [(f"op:{i}", "", f"{'新悬念' if o.op == 'open' else '进展'}（{o.id}）：{o.desc}") for i, o in enumerate(out.thread_ops) if o.op != "abandon"]
    return [x for x in got if only is None or x[0] in only]


def prompt(todo: list[tuple[str, str, str]], context: str) -> str:
    return context + "\n\n# 要审的\n" + "\n".join(f"{n}. {text}" for n, (_, _, text) in enumerate(todo, 1))


def verdicts(todo: list[tuple[str, str, str]], faults: Faults) -> dict[str, str]:
    out: dict[str, str] = {}
    for f in faults.faults:
        if 1 <= f.n <= len(todo):
            key, _, text = todo[f.n - 1]
            out.setdefault(key, f"{text[:28]}…——{f.why[:40]}")
    return out
