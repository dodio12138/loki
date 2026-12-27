"""记忆账本：谁知道什么、谁说过什么、多出来的事实怎么收。

开了它（RunConfig.grounded），故事要守四条规矩：
1. 人物的记忆由事件的在场名单自动生成，模型写不了：见过（saw）、听说（heard）、说过（said）、撒过的谎（lied）、本来就知道（knew）。
2. 台词要有依据：照记忆说（memory）要指出是自己的哪条记忆；否则标明是谎（lie）或猜测、表态（guess）。
   无论哪种，都不能带出没登记过的物证和人数。
3. 新事实要登记（add_fact）：挂在一条开着的线程上，同时最多欠 MAX_FACTS 件；命案里的物证只能由游戏给。
4. 了结要有凭据：close 必须指出玩家见过的哪件事了结了它，谎话和猜测不算。

程序核对的是编号、人名、物证词和人数，不理解句子的意思。指着一条记忆却说了别的，只能靠字面重合拦住一部分。
"""

from __future__ import annotations

import re
from typing import Any, Callable

from pydantic import BaseModel, Field

from loki.protocol import Event

MAX_FACTS = 2  # 同时欠着的新事实
CLOSING = 12  # 离结尾这么多小时以内，不许再开新线、添新事实
ITEM_LIFE = 48  # 放下的东西，占名额这么多小时
MAX_GUESS = 40  # 猜测、表态、打岔用不着长篇大论；写长了多半是在编往事
LINE_LIFE = 12  # 台词排上以后，这么多小时没机会说就作废

KINDS = {"knew": "本来就知道", "saw": "见过", "heard": "听说", "said": "说过", "lied": "撒过的谎"}
MODES = ("memory", "lie", "guess")

# 物证词：台词里出现、而说话人的记忆和公开的事里都没有，就算凭空多出来的东西
EVIDENCE = ("鞋", "靴", "袖口", "脚印", "指印", "手印", "血", "刀", "匕首", "棍", "绳", "麻线", "钥匙", "书信", "那封信", "一封信", "遗书",
            "纸", "名单", "账本", "日志", "口供", "告示", "灯油", "松脂", "油布", "油桶", "布包", "斗篷", "戒指", "瓶", "毒", "船票",
            "扣子", "铜扣", "外套", "衣裳", "制服", "簿子", "蓝布", "布片", "灯影", "柴堆", "租契",
            "暗门", "地道", "树洞", "铜牌", "铜币", "印章", "伤口", "箱子", "提着灯", "没点的灯", "一盏灯", "提灯")
_COUNT = re.compile(r"第[二三四五六七八九十\d]+(?:个|双|把|盏)|[两三四五六七八九十\d]+(?:个人|双|把|盏|张|封|艘|具|名|位)|[三四五六七八九十]个|[多少]了?一个")
_PAST = re.compile(r"看见|看到|听见|撞见|瞧见|认出|我数|亲眼|那晚|那夜|那天|的时候|先前|后来|昨夜|昨晚|当时|刚才|今早|有人(?:问|让|给|往|叫|来)")
_SELF = re.compile(r"我[^，。？！…—]{0,8}[了过](?![吗？?])")  # 自己做过的事
_CJK = re.compile(r"[\u4e00-\u9fff]+")
_COMMON = {"外乡", "乡人", "什么", "这个", "那个", "没有", "不是", "自己", "一个", "知道", "他们", "我们", "你们", "说过", "怎么", "还是", "已经", "就是", "的人", "关于", "是谁"}


def marks(text: str) -> set[str]:
    """一句话里能核对的具体东西：物证词和人数。"""
    return {w for w in EVIDENCE if w in text} | set(_COUNT.findall(text))


def grams(text: str) -> set[str]:
    return {run[i:i + 2] for run in _CJK.findall(text) for i in range(len(run) - 1)} - _COMMON


def related(a: str, b: str, names: list[str]) -> bool:
    """两段话是不是在说同一件事：同一个人名、同一样物证，或两处以上字面重合。"""
    return any(n in a and n in b for n in names) or bool(marks(a) & marks(b)) or len(grams(a) & grams(b)) >= 2


class Memo(BaseModel):
    id: str
    tick: int
    kind: str
    text: str
    event: str = ""  # 来自哪个事件；knew 没有
    stance: bool = False  # 他对外的说法：可以照着说，不能当成“想瞒的事”
    loose: bool = False  # 自己随口猜的、传的话：说过，但不等于知道


class Fact(BaseModel):
    """故事里多出来、游戏本来没有的事。登记了就是真的。"""

    id: str
    text: str
    known_by: str = ""
    thread: str = ""  # 欠在哪条线程上；放下的物品没有
    item: str = ""
    clears: str = ""  # 它若为真，就排除了谁的嫌疑
    tick: int = 0
    settled: str = ""  # 了结它的事件 id


class Ledger(BaseModel):
    people: dict[str, list[Memo]] = Field(default_factory=dict)
    facts: dict[str, Fact] = Field(default_factory=dict)
    public: str = ""  # 人人都知道的：开场交代过的事
    finds: list[str] = Field(default_factory=list)  # 玩家捡到的东西：没给谁看过，谁就不该提
    player: list[str] = Field(default_factory=list)  # 玩家亲历过的，低语和物品可以提
    rumors: dict[str, str] = Field(default_factory=dict)  # 传言 -> 来源的记忆编号；空 = 没来历
    sworn: str = ""  # 真凶已经照实情撒过谎：真相不能再换人
    rejected: list[str] = Field(default_factory=list)  # 上次被退回的提案，下次告诉模型

    # ---------------------------------------------------------- 记
    def remember(self, who: str, kind: str, text: str, tick: int, event: str = "", loose: bool = False,
                 stance: bool = False) -> None:
        mine = self.people.setdefault(who, [])
        if text and not any(m.text == text and m.kind == kind for m in mine):
            mine.append(Memo(id=f"{who}.{len(mine) + 1}", tick=tick, kind=kind, text=text, event=event, loose=loose, stance=stance))

    def absorb(self, events: list[Event], tell: Callable[[Event], str]) -> None:
        """事件发生了：在场的每个人各记一笔。没在场的人不会知道。"""
        for e in events:
            for f in self.facts.values():
                if f.item and e.type == "discover" and e.target == f.item and not f.settled:
                    f.settled = e.id
            if e.type == "discover" and e.data.get("desc") and e.data["desc"] not in self.finds:
                self.finds.append(e.data["desc"])
            text = tell(e)
            if not text:
                continue
            if ("player" in e.witnesses or e.actor == "player") and text not in self.player:
                self.player.append(text)
            speech = e.data.get("line") or e.data.get("rumor")
            for who in dict.fromkeys([*e.witnesses, *([e.actor] if e.actor else [])]):
                if who == "player":
                    continue
                if speech and who == e.actor:
                    self.remember(who, "lied" if e.data.get("mode") == "lie" else "said", str(speech), e.tick, e.id,
                                  loose=e.data.get("mode") == "guess" or "rumor" in e.data)
                else:
                    self.remember(who, "heard" if speech else "saw", text, e.tick, e.id)

    # ---------------------------------------------------------- 查
    def memo(self, mid: str) -> Memo | None:
        return next((m for m in self.people.get(mid.rsplit(".", 1)[0], []) if m.id == mid), None)

    def known_text(self, who: str) -> str:
        return self.public + "".join(m.text for m in self.people.get(who, []))

    def all_text(self) -> str:
        return self.public + "".join(self.player) + "".join(m.text for ms in self.people.values() for m in ms) + "".join(f.text for f in self.facts.values())

    def open_facts(self) -> list[Fact]:
        return [f for f in self.facts.values() if not f.settled]

    def owing(self, threads: dict[str, Any], now: int) -> list[Fact]:
        """占着名额的：线程还开着的，和放下不到两天还没人找到的东西。过了这个，名额放开，但结尾照样要交代。"""
        return [f for f in self.open_facts()
                if (now - f.tick < ITEM_LIFE if f.item else f.thread in threads and threads[f.thread].status == "open")]

    def view(self, who: str, now: int, k: int = 9, guilt: str = "") -> list[str]:
        """给模型看的个人记忆：本来就知道的、自己说过的优先，再加最近的见闻。"""
        mine = self.people.get(who, [])
        first = [m for m in mine if m.kind == "knew"][:4] + [m for m in mine if m.kind in ("said", "lied")][-3:]
        rest = [m for m in mine if m not in first][-max(0, k - len(first)):]
        return [f"{m.id} {KINDS[m.kind]}{f'（{now - m.tick}h前）' if m.event else ''}：{m.text[:60]}"
                for m in ([Memo(id=f"{who}.truth", tick=now, kind="knew", text=guilt)] if guilt else []) + sorted(first + rest, key=lambda m: int(m.id.rsplit('.', 1)[1]))]

    # ---------------------------------------------------------- 核对
    def check_line(self, who: str, line: str, mode: str, basis: str, names: list[str], guilt: str = "") -> str | None:
        """能不能说这句话。返回退回的理由。"""
        if mode not in MODES:
            return f"npc_say.mode={mode} 不认识"
        if mode == "memory":
            m = self.memo(basis)
            if m is None or not basis.startswith(who + "."):
                return f"npc_say：{who} 没有记忆 {basis or '（没填）'}，说不出这句话"
            if not related(line, m.text, names):
                return f"npc_say：台词和依据 {basis} 对不上"
            if m.loose:
                return f"npc_say：{basis} 是他自己随口说的，不等于他知道；要再说一遍态度，就用 guess"
            if m.kind == "lied":
                return f"npc_say：{basis} 是他撒过的谎，再说一遍也还是谎，mode 要写 lie"
        if mode == "lie":
            m = self.memo(basis) if basis.startswith(who + ".") else None
            hidden = guilt if basis == f"{who}.truth" else m.text if m else ""
            if m and (m.stance or m.kind in ("said", "lied")):
                return f"npc_say：{basis} 是他公开说过的话，没有什么好瞒的；照着说就用 memory，表态就用 guess"
            if not hidden:
                return f"npc_say：说谎要在 basis 写明瞒的是自己的哪条记忆（{basis or '没填'}）"
        if mode == "guess" and len(line) > MAX_GUESS:
            return f"npc_say：猜测和态度最多 {MAX_GUESS} 个字；要讲事情，就指出记忆"
        if mode == "guess" and (did := _SELF.search(line)):
            return f"npc_say：「{did.group()}」说的是自己做过的事，不能算猜测"
        known = self.known_text(who)
        for item in self.finds:
            if seen := {g for g in grams(item) - grams(self.public) if g in line and g not in known}:
                return f"npc_say：没人给 {who} 看过「{item}」，他不该提{'、'.join(sorted(seen))}"
        if mode == "guess" and (past := _PAST.search(line)):
            return f"npc_say：「{past.group()}」说的是发生过的事，不能算猜测；要么指出记忆，要么标成谎话"
        new = marks(line) - marks(self.known_text(who) + guilt)
        if new:
            return f"npc_say：{who} 不该知道{'、'.join(sorted(new))}，没登记过，也没人告诉过他"
        return None


class Closing(BaseModel):
    """收场时还欠着的账，逐条交代。"""

    lines: list[str] = Field(default_factory=list)


def epilogue(ledger: Ledger, threads: list[Any], heard: list[tuple[str, str, str]], name: Callable[[str], str],
             rumors: list[tuple[str, str]] = []) -> Closing:
    """heard：玩家听到过的谎话 [(谁, 台词, 瞒着的事)]；rumors：玩家听到过的传言 [(谁, 内容)]。"""
    out = []
    for who, hidden in dict.fromkeys((w, h) for w, _, h in heard):  # 同一个底细只揭一次
        said = "".join(f"「{line}」" for w, line, h in heard if (w, h) == (who, hidden))
        out.append(f"{name(who)}说过{said}——那是在瞒事。其实：{hidden.rstrip('。')}。")
    out += [f"{name(who)}传的「{text}」，没人说得出是从哪听来的。" for who, text in rumors if ledger.rumors.get(text) == ""]
    for f in ledger.open_facts():
        out.append(f"{f.text}，一直留在原处，没有人找到。" if f.item else f"{f.text}——这是真的，只是没有人查到底。")
    owed = {f.thread for f in ledger.open_facts()}
    out += [f"{t.desc.rstrip('？?。')}？到最后也没有说清。" for t in threads if t.status != "closed" and t.id not in owed]
    return Closing(lines=list(dict.fromkeys(out)))
