"""把 Story Trace 变成训练样本：结构理解题和决策偏好。

来源是模型标注（ChatGPT），用户 2026-12-26 决定可以进训练集。规则：
- 每条都带 label_source="model:<标注模型>"，和真实宿主推演（search_proxy）分开统计，便于做消融；
- 不进 Gold；
- 划分按故事，一篇故事的所有样本只在一个集合里；
- 决策题的输入只有决策点之前已经讲过、且已经发生的事，以及候选文字。标注者写的评价、理由、预期变化都不进输入。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from loki.narrative.host import rng, sha
from loki.training.story_trace import DecisionPoint, StoryTrace, check

SCHEMA = "story-samples/1"
SPLIT_AT = (0.70, 0.85)  # 训练 70% / 验证 15% / 测试 15%，每种机制各自切


def load_traces(d: str | Path) -> tuple[list[StoryTrace], list[str]]:
    good, bad = [], []
    for f in sorted(Path(d).rglob("*.json")):
        raw = json.loads(f.read_text(encoding="utf-8"))
        for x in raw if isinstance(raw, list) else [raw]:
            t = StoryTrace.model_validate(x)
            problems = check(t)
            if problems:
                bad.append(f"{t.story_id}：{problems[0]}")
            else:
                good.append(t)
    return good, bad


def split_stories(ts: list[StoryTrace]) -> dict[str, str]:
    out = {}
    for mech in ("mystery", "reciprocity", "collective"):
        ids = sorted((t.story_id for t in ts if t.mechanism == mech), key=lambda s: sha(["story-split", s]))
        for i, s in enumerate(ids):
            at = (i + 0.5) / len(ids)
            out[s] = "train" if at < SPLIT_AT[0] else "val" if at < SPLIT_AT[1] else "test"
    return out


def _line(t: StoryTrace, e: Any) -> str:
    return f"{e.id} {e.summary}"


def decision_rows(t: StoryTrace, split: str) -> list[dict[str, Any]]:
    out = []
    for n, p in enumerate(t.decision_points):
        out.append(_decision(t, split, n, p))
    return [x for x in out if x]


def _decision(t: StoryTrace, split: str, n: int, p: DecisionPoint) -> dict[str, Any] | None:
    ev = {e.id: e for e in t.events}
    cut = ev[p.before]
    past = [e for e in sorted(t.events, key=lambda e: e.told) if e.order < cut.order and e.told < cut.told]
    seen = {e.id for e in past}
    opts = [{"text": ev[p.actual].summary, "refs": [c.event for c in ev[p.actual].causes if c.event in seen], "v": "actual",
             "authority": "event"}]
    opts += [{"text": a.text, "refs": [b for b in a.because if b in seen], "v": a.versus_actual, "authority": a.authority}
             for a in p.alternatives]
    if len(past) < 2:
        return None
    rng(t.story_id, n, "order").shuffle(opts)
    ids = [f"c{i}" for i in range(len(opts))]
    actual = next(i for i, o in zip(ids, opts) if o["v"] == "actual")
    pairs = []
    for i, o in zip(ids, opts):
        if o["v"] == "better":
            pairs.append({"kind": "prefer", "chosen": i, "rejected": actual})
        elif o["v"] == "worse":
            pairs.append({"kind": "prefer", "chosen": actual, "rejected": i})
        elif o["v"] in ("similar", "depends"):
            pairs.append({"kind": "tie" if o["v"] == "similar" else "depends", "a": actual, "b": i})
    better = [i for i, o in zip(ids, opts) if o["v"] == "better"]
    ties = [i for i, o in zip(ids, opts) if o["v"] == "similar"]
    open_deps = [d.text for d in t.dependencies if d.opened in seen and (d.closed is None or d.closed not in seen)]
    return {
        "item_id": "s_" + sha([t.story_id, p.before, n]), "schema": SCHEMA, "split": split, "family": f"story.{t.story_id}",
        "task": "story_decision", "label_source": f"model:{t.annotator.name}",
        "provenance": {"kind": "story_trace", "work": t.source.work, "author": t.source.author,
                       "license": "public domain work; structural abstraction only", "basis": t.source.public_domain_basis},
        "input": {"mechanism": t.mechanism, "events": [_line(t, e) for e in past], "open": open_deps,
                  "candidates": [{"id": i, "text": o["text"], "authority": o["authority"], "refs": o["refs"]}
                                 for i, o in zip(ids, opts)]},
        "label": {"best": sorted(better or [actual, *ties]), "pairs": pairs},
    }


def understanding_rows(t: StoryTrace, split: str) -> list[dict[str, Any]]:
    ev = {e.id: e for e in t.events}
    by_order = sorted(t.events, key=lambda e: e.order)
    told = sorted(t.events, key=lambda e: e.told)
    r = rng(t.story_id, "understanding")
    out: list[dict[str, Any]] = []

    def add(task: str, q: str, ans: str, options: list[str], log: list[Any]) -> None:
        opts = sorted(set(options))
        if ans not in opts or len(opts) < 2:
            return
        r.shuffle(opts)
        out.append({"item_id": "su_" + sha([t.story_id, task, q]), "schema": SCHEMA, "split": split,
                    "family": f"story.{t.story_id}", "task": task, "label_source": f"model:{t.annotator.name}",
                    "provenance": {"kind": "story_trace", "work": t.source.work, "author": t.source.author},
                    "input": {"log": [_line(t, e) for e in log], "question": q, "options": opts}, "answer": ans})

    for e in by_order:
        if not e.causes:
            continue
        true = {c.event for c in e.causes}
        near = [x.id for x in by_order if x.order < e.order and x.id not in true]
        add("direct_cause", f"哪一件是 {e.id} 的直接原因？", e.causes[0].event, [e.causes[0].event, *r.sample(near, min(3, len(near)))], by_order)
        add("cause_kind", f"{e.causes[0].event} 对 {e.id} 起的是什么作用？", {"causes": "直接造成", "enables": "让它成为可能", "motivates": "给了动机"}[e.causes[0].kind],
            ["直接造成", "让它成为可能", "给了动机"], by_order)
    names = {"paid_off": "有了回报", "broken": "被违背", "abandoned": "被放下了", "left_open": "一直悬着", "reframed": "被重新解释", "failed_with_cost": "付出代价后落空"}
    for d in t.dependencies:
        add("dependency_outcome", f"「{d.text}」最后怎样？", names[d.outcome], list(names.values()), told)
    st = {"knows": "知道", "believes_false": "信以为真，其实是假的", "suspects": "有所怀疑", "unknown": "不知道"}
    who = {a.id: a.name for a in t.actors} | {"audience": "读者"}
    for k in t.knowledge:
        log = [e for e in by_order if e.order <= ev[k.after].order]
        add("belief_state", f"到 {k.after} 为止，{who[k.observer]}对「{k.claim}」是什么状态？", st[k.status], list(st.values()), log)
    flips = [(a, b) for a in told for b in told if a.told < b.told and a.order > b.order]
    if flips:
        a, b = r.choice(flips)
        add("told_order", f"讲述里 {a.id} 在 {b.id} 之前。实际上哪件先发生？", b.id, [a.id, b.id], told)
    return out


def build(d: str | Path) -> dict[str, Any]:
    ts, bad = load_traces(d)
    split = split_stories(ts)
    dec = [x for t in ts for x in decision_rows(t, split[t.story_id])]
    und = [x for t in ts for x in understanding_rows(t, split[t.story_id])]
    return {"decisions": dec, "understanding": und, "splits": split, "bad": bad,
            "annotators": sorted({t.annotator.name for t in ts}), "stories": len(ts)}
