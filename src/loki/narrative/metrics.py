"""轨迹指标。每个分量给分数、原始计数和是否适用；算不了就是 None，不补默认分。

这些是可复算的代理量，不是文学质量。组合分 Q 只用来给教师排序，报告时要和分量一起看。

C 因果     有意义的事件里，有真实来源的占比（外生事件不计）
I 动机     角色行动里，主要出于自己的目标、关系、承诺、判断的占比（主要因为导演安排的不算）
P 进展     时间窗里局面有实质变化的占比（有意等待的窗口不计）
F 回收     到期或已结束的依赖里，有了下文的占比（未到期的不计）
A 自主     玩家自己做的事和得到的收获里，有多少不靠导演：完全自发算 1，受提示后自己去做算 0.5，
           由导演安排的场合直接送到手里算 0（代理量；真正的能动性见 agency_probe）
T 节奏     每个时间窗的事件强度落在合理区间内的程度，太满和太空都扣
M 公平     仅解谜：没下结论时还有路可走；下了结论则看证据是否充分
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loki.narrative.director import MEANINGFUL, NO_OP

if TYPE_CHECKING:  # pragma: no cover
    from loki.narrative.env import NarrativeEnv

METRICS_VERSION = "metrics/1"
WINDOW = 3
# 预先定下的权重（取自 Phase II §4.4；解谜从 P/T/F 各匀出 0.05 给 M）
PROFILES: dict[str, dict[str, Any]] = {
    "mystery": {"w": {"C": .25, "A": .20, "I": .15, "F": .10, "P": .10, "T": .05, "M": .15}, "band": (0.3, 1.3)},
    "reciprocity": {"w": {"C": .25, "A": .20, "I": .15, "F": .15, "P": .15, "T": .10}, "band": (0.3, 1.5)},
    "collective": {"w": {"C": .25, "A": .20, "I": .15, "F": .15, "P": .15, "T": .10}, "band": (0.6, 2.6)},
}
INTERVENTION_COST = 0.02
WASTE_COST = 0.03
EXTRINSIC = {"invitation", "opening", "habit"}


def _credit(e: Any, by_id: dict[str, Any], depth: int = 3) -> float:
    """这件事有多少是自发的：1 自发，0.5 受提示后自己做的，0 由导演造成的场合直接促成。"""
    todo, seen = [(c, 1) for c in e.causes], set()
    credit = 0.5 if e.data.get("prompted_by") else 1.0
    while todo:
        c, d = todo.pop()
        x = by_id.get(c)
        if x is None or c in seen:
            continue
        seen.add(c)
        if x.by_loki:
            credit = min(credit, 0.5 if x.type in ("hint", "recall") else 0.0)
        elif d < depth:
            todo += [(y, d + 1) for y in x.causes]
    return credit


def measure(env: "NarrativeEnv", since: int = 0) -> dict[str, Any]:
    """对 (since, 现在] 这一段轨迹算各分量。"""
    host = env.host
    chron = host.loki.memory.chronicle
    by_id = {e.id: e for e in chron}
    win = [e for e in chron if e.tick > since or (e.by_loki and e.tick == since)]
    own = [e for e in win if not e.by_loki]
    pulses = [p for p in env.pulses if p["tick"] >= since]
    prof = PROFILES[host.mechanism]
    out: dict[str, dict[str, Any]] = {}

    def put(k: str, num: float, den: float, **raw: Any) -> None:
        out[k] = {"score": round(num / den, 4) if den else None, "num": round(num, 3), "den": round(den, 3), **raw}

    big = [e for e in own if e.importance >= MEANINGFUL and not e.data.get("exogenous") and e.type != "curtain"]
    put("C", sum(1 for e in big if e.causes), len(big))
    acts = [e for e in own if e.actor and e.actor != "player" and e.data.get("motive")]
    put("I", sum(1 for e in acts if e.data["motive"] not in EXTRINSIC), len(acts))

    moved = active = 0
    for i in range(0, len(pulses) - 1, WINDOW):
        seg = pulses[i:i + WINDOW + 1]
        if any(p["waiting"] for p in seg):
            continue
        active += 1
        keys = ("alive", "known", "goals")
        moved += any(seg[0][k] != seg[-1][k] for k in keys) or set(seg[0]["deps"]) != set(seg[-1]["deps"])
    put("P", moved, active)

    end = host.tick
    seen: dict[str, int] = {}
    for p in pulses:
        seen.update(p["deps"])
    still = pulses[-1]["deps"] if pulses else {}
    closed = [d for d in seen if d not in still]
    overdue = [d for d in still if still[d] <= end]
    put("F", len(closed), len(closed) + len(overdue), censored=len(still) - len(overdue))

    mine = [e for e in own if e.actor == "player" and e.importance >= 0.35
            or e.target == "player" and e.type in GAINS
            or e.type == "goal_satisfied" and e.data.get("owner") == "player"]
    put("A", sum(_credit(e, by_id) for e in mine), len(mine))

    lo, hi = prof["band"]
    miss = windows = 0.0
    for t0 in range(since, end, WINDOW):
        if any(p["waiting"] for p in pulses if t0 < p["tick"] <= t0 + WINDOW):
            continue
        span = min(WINDOW, end - t0)
        x = sum(e.importance for e in own if t0 < e.tick <= t0 + WINDOW) * WINDOW / span
        miss += min(1.0, (lo - x) / lo if x < lo else (x - hi) / hi if x > hi else 0.0)
        windows += 1
    put("T", windows - miss, windows)

    if host.mechanism == "mystery":
        out["M"] = _fairness(env)

    applied = [r for r in env.director.records if r.status == "committed" and r.verb != NO_OP and r.tick >= since]
    used = {c for e in own for c in [*e.causes, *e.data.get("prompted_by", [])]}
    wasted = sum(1 for r in applied if not set(r.receipt_events) & used)
    w = prof["w"]
    ok = {k: v["score"] for k, v in out.items() if v["score"] is not None}
    base = sum(w[k] * s for k, s in ok.items()) / sum(w[k] for k in ok) if ok else None
    q = None if base is None else round(base - INTERVENTION_COST * len(applied) - WASTE_COST * wasted, 4)
    return {"version": METRICS_VERSION, "window": [since, end], "components": out, "interventions": len(applied),
            "wasted": wasted, "applicable": sorted(ok), "Q": q}


GAINS = {"examine", "told", "repaid_tip", "testified", "repay", "repaid", "favor", "clue", "testimony", "discover"}


def _fairness(env: "NarrativeEnv") -> dict[str, Any]:
    alive = env.pulses[-1]["alive"]
    if env.host.outcome()["concluded"]:
        part, v = "supported", 1.0 if alive == 1 else 0.3
    else:
        part, v = "path_open", 1.0 if alive == 1 or env.host.solvable() else 0.0
    return {"score": v, "num": v, "den": 1, "part": part}


def agency_probe(env: "NarrativeEnv", horizon: int = 4, limit: int = 3) -> dict[str, Any]:
    """能动性探针：同一快照下换玩家动作，看结果是否真的不同（只看措辞不算）。"""
    acts = [a for a in env.host.player_actions()][:12]
    sigs = []
    for a in acts[:limit]:
        b = env.fork("agency")
        b.tick(a)
        while not b.done and b.host.tick < env.host.tick + horizon:
            b.tick("wait")
        o = b.host.outcome()
        sigs.append((str(o["goals"]), o["concluded"], b.pulses[-1]["known"], tuple(sorted(b.pulses[-1]["deps"]))))
    return {"options": len(acts), "tried": len(sigs), "distinct": len(set(sigs)),
            "matters": len(set(sigs)) > 1 if len(sigs) > 1 else None}
