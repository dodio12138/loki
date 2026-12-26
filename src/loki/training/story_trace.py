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


class Annotator(_M):
    kind: Literal["human", "model"]
    name: str
    date: str


class StoryTrace(_M):
    schema_version: Literal["story-trace/1"]
    story_id: str
    title: str
    mechanism: Literal["mystery", "reciprocity", "collective"]
    source: Source
    actors: list[Actor]
    events: list[StoryEvent]
    knowledge: list[Knowledge]
    dependencies: list[Dependency]
    states: list[StatePoint]
    decision_points: list[DecisionPoint]
    uncertain: list[str]
    annotator: Annotator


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
    if len(t.states) < 4:
        bad.append("状态点少于 4 个")
    if not 2 <= len(t.decision_points) <= 5:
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
    if verdicts <= {"worse"}:
        bad.append("所有替代走向都标成更差：原作不自动等于最优，请重新判断")
    long = [e.id for e in t.events if len(e.summary) > 60]
    if long:
        bad.append(f"摘要过长（>60 字）：{'、'.join(long[:5])}")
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
