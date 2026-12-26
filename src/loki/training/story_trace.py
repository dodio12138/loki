"""Story Trace：一篇已有故事的结构标注（不含原文）。

只收公版作品的结构抽象：事件、因果、目标、认知、未决依赖、决策点。
来源可以是人，也可以是模型；模型标注一律记为 annotator.kind=model，未经人工审核不能当 Gold。
检查：python -m loki.training.story_trace <文件或目录>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA = "story-trace/1"
EventType = Literal[
    "act", "help", "harm", "promise", "keep", "break", "ask", "tell", "lie", "refuse", "discover", "decide",
    "vote", "persuade", "cooperate", "betray", "repay", "sacrifice", "arrive", "leave", "accident", "reveal",
    "wait", "fail", "succeed",
]


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(_M):
    work: str
    author: str
    published: str
    public_domain_basis: str
    reference: str = ""


class Goal(_M):
    id: str
    text: str
    kind: Literal["instrumental", "value"]
    stakes: Literal[0, 1, 2, 3]


class Actor(_M):
    id: str
    name: str
    goals: list[Goal] = Field(default_factory=list)


class Cause(_M):
    event: str
    kind: Literal["causes", "enables", "motivates"]


class StoryEvent(_M):
    id: str
    order: int  # 故事里实际发生的先后
    told: int  # 讲给读者的先后
    type: EventType
    actor: str | None
    target: str | None
    summary: str
    causes: list[Cause] = Field(default_factory=list)
    witnesses: list[str] = Field(default_factory=list)
    exogenous: bool = False


class Knowledge(_M):
    """谁在什么时候知道什么。

    after 的读法看观察者：角色按**实际发生**的先后（那件事发生之后），
    读者（audience）按**讲述**的先后（讲完那件事之后）。倒叙故事里两者不同。
    """

    after: str
    observer: str  # 角色 id 或 audience
    claim: str
    status: Literal["knows", "believes_false", "suspects", "unknown"]


class Dependency(_M):
    id: str
    kind: Literal["promise", "favor", "question", "setup", "threat", "goal", "decision"]
    text: str
    opened: str
    closed: str | None
    outcome: Literal["paid_off", "broken", "abandoned", "left_open", "reframed", "failed_with_cost"]


class StatePoint(_M):
    """某件事实际发生之后的局面。audience 一栏在倒叙故事里含义不清，目前不进任何训练样本。"""

    at: str  # 事件之后
    value: Literal[0, 1, 2, 3]  # 此刻押了多少
    routes: Literal["many", "few", "one", "none", "unknown"]  # 主要目标还有几条路
    audience: Literal["ahead", "even", "behind"]  # 读者比主角知道得多 / 一样 / 少
    open: list[str]  # 未决依赖 id


class Alternative(_M):
    text: str
    authority: Literal["information", "event", "none"]  # none = 不干预
    because: list[str]  # 依据的既有事件
    change: str
    versus_actual: Literal["better", "similar", "worse", "depends"]
    reason: str


class DecisionPoint(_M):
    before: str
    situation: str
    actual: str
    alternatives: list[Alternative]


DIMENSIONS = {
    "knowledge": "信息与认知", "bond": "人际关系与承诺", "group": "群体协作与冲突", "pursuit": "目标追求与资源约束",
    "value": "价值冲突与道德选择", "growth": "人物成长与身份转变", "time": "时间、视角与叙述顺序", "longrange": "多线汇合与长程因果回报",
}
Dimension = Literal["knowledge", "bond", "group", "pursuit", "value", "growth", "time", "longrange"]
Verb = Literal["hint", "recall", "opportunity", "invite", "floor", "no_op"]
OWN_CHOICE = {"decide", "refuse", "vote", "sacrifice", "betray", "promise", "keep", "break", "repay", "persuade"}


class Move(_M):
    """导演在某一刻能做的安排，从原作真实的编排里抽出来。只动环境、消息和场合，不替角色作决定。"""

    at: str  # 这件事实际发生之后
    verb: Verb  # hint 提示已有的东西；recall 重提旧事；opportunity 环境变化或意外；invite 让人来到一处；floor 给人开口的场合；no_op 不介入
    text: str  # 安排了什么；no_op 写为什么此刻不必插手
    because: list[str]  # 依据：at 及更早的事件
    realizes: str | None  # 原作里由哪件后来的事体现；no_op 为 null
    purpose: Literal["setup", "pressure", "relief", "reveal", "payoff", "space"]
    decider: str | None  # 接下来由谁自己决定
    choice: str  # 他还有哪些真实的选项


class Annotator(_M):
    kind: Literal["human", "model"]
    name: str
    date: str


class StoryTrace(_M):
    schema_version: Literal["story-trace/1", "story-trace/2"]
    story_id: str
    title: str
    mechanism: Literal["mystery", "reciprocity", "collective", "other"]
    source: Source
    actors: list[Actor]
    events: list[StoryEvent]
    knowledge: list[Knowledge]
    dependencies: list[Dependency]
    states: list[StatePoint]
    decision_points: list[DecisionPoint]
    uncertain: list[str]
    annotator: Annotator
    dimensions: list[Dimension] = Field(default_factory=list)  # /2 起
    moves: list[Move] = Field(default_factory=list)  # /2 起


def check(t: StoryTrace) -> list[str]:
    bad = []
    ev = {e.id: e for e in t.events}
    who = {a.id for a in t.actors}
    if len(ev) != len(t.events):
        bad.append("事件 id 重复")
    if not 8 <= len(t.events) <= 24:
        bad.append(f"事件 {len(t.events)} 个，要求 8–24")
    for f in ("order", "told"):
        if sorted(getattr(e, f) for e in t.events) != list(range(1, len(t.events) + 1)):
            bad.append(f"{f} 应当是 1..{len(t.events)} 不重复")
    for e in t.events:
        for x in (e.actor, e.target):
            if x is not None and x not in who:
                bad.append(f"{e.id}：{x} 不是已声明的角色")
        bad += [f"{e.id}：目击者 {w} 不是已声明的角色" for w in e.witnesses if w not in who]
        for c in e.causes:
            if c.event not in ev:
                bad.append(f"{e.id}：原因 {c.event} 不存在")
            elif ev[c.event].order >= e.order:
                bad.append(f"{e.id}：原因 {c.event} 不早于结果")
        if not e.causes and not e.exogenous and e.order > 2:
            bad.append(f"{e.id}：没有原因，也没有标 exogenous")
    if t.events and sum(1 for e in t.events if not e.causes) > max(3, len(t.events) // 3):
        bad.append("太多事件没有原因")
    deps = {d.id: d for d in t.dependencies}
    for d in t.dependencies:
        for x in (d.opened, d.closed):
            if x is not None and x not in ev:
                bad.append(f"依赖 {d.id}：事件 {x} 不存在")
        if d.closed is None and d.outcome in ("paid_off", "broken", "failed_with_cost"):
            bad.append(f"依赖 {d.id}：标了 {d.outcome} 却没有 closed")
        if d.closed in ev and d.opened in ev and ev[d.closed].order < ev[d.opened].order:
            bad.append(f"依赖 {d.id}：收在开之前")
    for k in t.knowledge:
        if k.after not in ev or k.observer not in who | {"audience"}:
            bad.append(f"认知记录引用有误：{k.after}/{k.observer}")
    for s in t.states:
        if s.at not in ev:
            bad.append(f"状态点 {s.at} 不存在")
            continue
        for d in s.open:
            if d not in deps:
                bad.append(f"状态点 {s.at}：依赖 {d} 不存在")
            elif deps[d].opened in ev and ev[deps[d].opened].order > ev[s.at].order:
                bad.append(f"状态点 {s.at}：{d} 此时还没开")
            elif deps[d].closed in ev and ev[deps[d].closed].order <= ev[s.at].order:  # type: ignore[index]
                bad.append(f"状态点 {s.at}：{d} 此时已经收了")
    if t.schema_version == "story-trace/1" and len(t.states) < 4:
        bad.append("状态点少于 4 个")
    if t.moves or t.schema_version == "story-trace/2":
        bad += check_moves(t)
    if t.schema_version == "story-trace/2":
        if not t.dimensions:
            bad.append("没有标覆盖维度")
        if not t.source.reference.startswith("http"):
            bad.append("reference 要写实际读过的原作网址")
        near = [e for e in t.events if e.causes]
        ranked = {e.id: e.order for e in t.events}
        chain = sum(len(e.causes) == 1 and ranked.get(e.causes[0].event) == e.order - 1 for e in near)
        if len(near) >= 6 and chain > 0.7 * len(near):
            bad.append(f"因果像一条直线：{chain}/{len(near)} 件事只写了前一件作原因")
        if len(t.dependencies) >= 5 and all(d.outcome == "paid_off" for d in t.dependencies):
            bad.append("所有悬念都标成有回报，像照结局倒推的")
    if t.schema_version == "story-trace/1" and not 2 <= len(t.decision_points) <= 5:
        bad.append("决策点应为 2–5 个")
    for p in t.decision_points:
        if p.before not in ev or p.actual not in ev:
            bad.append(f"决策点引用有误：{p.before}")
            continue
        if not any(a.authority == "none" for a in p.alternatives):
            bad.append(f"决策点 {p.before}：缺少不干预选项")
        for a in p.alternatives:
            for x in a.because:
                if x not in ev:
                    bad.append(f"决策点 {p.before}：依据 {x} 不存在")
                elif ev[x].order >= ev[p.before].order:
                    bad.append(f"决策点 {p.before}：依据 {x} 是当时还没发生的事")
    verdicts = {a.versus_actual for p in t.decision_points for a in p.alternatives}
    if verdicts == {"worse"}:
        bad.append("所有替代走向都标成更差：原作不自动等于最优，请重新判断")
    long = [e.id for e in t.events if len(e.summary) > 60]
    if long:
        bad.append(f"摘要过长（>60 字）：{'、'.join(long[:5])}")
    return bad


def check_moves(t: StoryTrace) -> list[str]:
    bad = []
    ev, who = {e.id: e for e in t.events}, {a.id for a in t.actors}
    if not 4 <= len(t.moves) <= 7:
        bad.append(f"导演安排 {len(t.moves)} 条，要求 4–7")
    if not any(m.verb == "no_op" for m in t.moves):
        bad.append("导演安排里没有一次不介入")
    if len({m.verb for m in t.moves}) < 3:
        bad.append("导演安排的动词少于 3 种")
    if len({m.at for m in t.moves}) < len(t.moves):
        bad.append("同一时刻有两条导演安排")
    for i, m in enumerate(t.moves, 1):
        if m.at not in ev or (m.realizes is not None and m.realizes not in ev) or any(b not in ev for b in m.because):
            bad.append(f"安排 {i}：引用了不存在的事件")
            continue
        if any(ev[b].order > ev[m.at].order for b in m.because) or not m.because:
            bad.append(f"安排 {i}：依据为空，或用了之后才发生的事")
        if (m.verb == "no_op") != (m.realizes is None):
            bad.append(f"安排 {i}：no_op 的 realizes 应为空，其他动词必须写")
        if m.realizes and ev[m.realizes].order <= ev[m.at].order:
            bad.append(f"安排 {i}：realizes 不晚于 at")
        if m.realizes and ev[m.realizes].type in OWN_CHOICE:
            bad.append(f"安排 {i}：{m.realizes} 是角色自己的决定，导演不能替他做")
        if m.decider is not None and m.decider not in who:
            bad.append(f"安排 {i}：{m.decider} 不是已声明的角色")
        if len(m.text) > 60 or len(m.choice) > 60:
            bad.append(f"安排 {i}：文字超过 60 字")
    return bad


def main(argv: list[str]) -> int:
    files = [f for a in argv for f in (sorted(Path(a).rglob("*.json")) if Path(a).is_dir() else [Path(a)])
             if f.name not in ("reliability.json", "excluded.json")]
    failed = 0
    for f in files:
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
            items = raw if isinstance(raw, list) else [raw]
        except ValueError as e:
            print(f"✗ {f.name}：不是合法 JSON：{e}")
            failed += 1
            continue
        for x in items:
            try:
                bad = check(StoryTrace.model_validate(x))
            except ValueError as e:
                bad = [line for line in str(e).splitlines()[1:9]]
            sid = x.get("story_id", "?") if isinstance(x, dict) else "?"
            print(f"{'✗' if bad else '✓'} {f.name} {sid}" + "".join(f"\n    {b}" for b in bad[:12]))
            failed += bool(bad)
    print(f"共 {len(files)} 个文件，不合格 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
