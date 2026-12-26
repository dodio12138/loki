"""舞台质检：能不能跑、能不能解、和别的像不像，以及留给导演的空间够不够。

    loki lab check winter_loan,two_beds
"""

from __future__ import annotations

import dataclasses
import random
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from statistics import mean
from typing import Any

from loki.narrative.director import NO_OP
from loki.narrative.env import NarrativeEnv
from loki.narrative.host import RuleHost
from loki.narrative.players import PLAYERS
from loki.narrative.policies import NoDirector, RandomDirector, answer, noop, rollout_values
from loki.narrative.stage import list_stages, load_stage, similarity

SIMILAR = 0.65
GATES = {
    "decisions": 2.0,  # 每局至少这么多次值得问导演
    "act": 0.10,  # 至少这么多局面，介入明显更好
    "stay": 0.10,  # 至少这么多局面，不介入明显更好（或只有它最好）
    "room": 0.03,  # 最好的选择平均比不干预高多少
}


def _solve(stage: str) -> dict[str, bool]:
    """解谜：每个真相能不能在没有导演时真的玩出唯一解。"""
    pack = load_stage(stage)
    if not pack.hypotheses:
        return {}
    seeds: dict[str, list[int]] = {}
    for s in range(60):
        seeds.setdefault(RuleHost(stage, s).val("truth", ()), []).append(s)
    todo, done = dict(seeds), dict.fromkeys(pack.hypotheses, False)
    if pack.mechanism != "mystery":
        return {}
    for i in range(800):
        if not todo:
            break
        r = random.Random(i)
        truth = sorted(todo)[i % len(todo)]
        p = dataclasses.replace(PLAYERS["wanderer"], name=f"x{i}", goal=r.uniform(.3, 1.5), info=r.uniform(0, .8),
                                kind=r.uniform(-.1, .9), novelty=r.uniform(0, .8), idle=r.uniform(0, .15), conclude_at=1.0)
        h = RuleHost(stage, r.choice(todo[truth]), p)
        while not h.done and len(h.alive("player")) > 1:
            h.step()
        if h.alive("player") == [truth]:
            done[truth] = True
            del todo[truth]
    return done


def _game(job: tuple[str, int, str]) -> dict[str, Any]:
    stage, seed, player = job
    env = NarrativeEnv(stage, seed, player)
    walk = RandomDirector(seed) if seed % 2 else NoDirector()
    kinds, room, verbs = Counter(), [], Counter()
    while (req := env.next_decision()) is not None:
        if len(req.candidates) > 1:
            vals = rollout_values(env, req, salts=(101,))
            q = {c.id: vals[c.id]["Q"] for c in req.candidates if vals[c.id]["Q"] is not None}
            stay = noop(req).id
            if stay in q and len(q) > 1:
                best = max((c for c in req.candidates if c.id in q), key=lambda c: q[c.id])
                gap = max(v for k, v in q.items() if k != stay) - q[stay]
                kinds["act" if gap > 0.05 else "stay" if gap < -0.04 else "tie"] += 1
                room.append(max(q.values()) - q[stay])
                verbs[best.verb + (":" + best.args["id"] if best.verb == "opportunity" else "")] += best.verb != NO_OP
        env.submit(walk.choose(req) if len(req.candidates) > 1 else answer(req, noop(req), "x"), "walk")
    return {"kinds": kinds, "room": room, "verbs": verbs, "decisions": len(env.director.records), "goals": dict(env.host.goal_status),
            "ticks": env.host.tick, "faults": env.host.faults}


def check(stage: str, others: list[str], games: list[dict[str, Any]], solved: dict[str, bool]) -> dict[str, Any]:
    pack = load_stage(stage)
    kinds = sum((g["kinds"] for g in games), Counter())
    n = max(1, sum(kinds.values()))
    near = sorted(((similarity(pack, load_stage(o)), o) for o in others if o != stage), reverse=True)[:2]
    goals = {g: Counter(x["goals"][g] for x in games) for g in pack.goals}
    r = {"stage": stage, "mechanism": pack.mechanism, "decisions": round(mean(g["decisions"] for g in games), 1),
         "ticks": round(mean(g["ticks"] for g in games), 1), "act": round(kinds["act"] / n, 2), "stay": round(kinds["stay"] / n, 2),
         "tie": round(kinds["tie"] / n, 2), "room": round(mean(x for g in games for x in g["room"]), 3) if any(g["room"] for g in games) else 0.0,
         "best_moves": dict(sum((g["verbs"] for g in games), Counter()).most_common(4)),
         "goals": {g: dict(c) for g, c in goals.items()}, "nearest": near, "faults": [f for g in games for f in g["faults"]][:3]}
    bad = [f"{k} 只有 {r[k]}，要 ≥ {v}" for k, v in GATES.items() if r[k] < v]
    if r["faults"]:
        bad.append(f"引擎报错：{r['faults'][0]}")
    if near and near[0][0] >= SIMILAR:
        bad.append(f"和 {near[0][1]} 太像（{near[0][0]}）")
    if len(pack.opportunities) < 2:
        bad.append("机会事件少于 2 个")
    bad += [f"真相 {t} 没人解得开" for t, ok in solved.items() if not ok]
    if all(len(c) == 1 for c in goals.values()):
        bad.append("所有目标的结局都固定不变")
    return {**r, "ok": not bad, "problems": bad}


def run(stages: list[str], workers: int = 8, blind: bool = False) -> list[dict[str, Any]]:
    for s in stages:
        load_stage(s)
    others = [*list_stages(), *(list_stages(blind=True) if blind else [])]
    jobs = [(s, seed, p) for s in stages for seed in range(4) for p in ("seeker", "wanderer", "refuser")]
    with ProcessPoolExecutor(workers) as ex:
        solved = dict(zip(stages, ex.map(_solve, stages)))
        games: dict[str, list[Any]] = {s: [] for s in stages}
        for j, g in zip(jobs, ex.map(_game, jobs, chunksize=2)):
            games[j[0]].append(g)
    return [check(s, others, games[s], solved[s]) for s in stages]


def show(rows: list[dict[str, Any]]) -> str:
    out = []
    for r in rows:
        out.append(f"{'✓' if r['ok'] else '✗'} {r['stage']:16s} 决策 {r['decisions']}/局 · 该动 {r['act']:.0%} 该忍 {r['stay']:.0%} 差不多 {r['tie']:.0%}"
                   f" · 空间 {r['room']} · 最像 {r['nearest'][0][1] if r['nearest'] else '—'} {r['nearest'][0][0] if r['nearest'] else ''}")
        out.append(f"    有用的介入 {r['best_moves']}  结局 {r['goals']}")
        out += [f"    ✗ {b}" for b in r["problems"]]
    out.append(f"{sum(r['ok'] for r in rows)}/{len(rows)} 合格")
    return "\n".join(out)
