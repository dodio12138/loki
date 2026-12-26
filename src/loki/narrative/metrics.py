"""轨迹指标。每个分量给分数、原始计数和是否适用；算不了就是 None，不补默认分。

这些是可复算的代理量，不是文学质量。组合分 Q 只用来给教师排序，报告时要和分量一起看。

C 因果     有意义的事件里，由故事内的事引出的占比（外生事件、只由导演引出的事件都不计入分母）
I 动机     角色行动里，去掉导演给的机会后自己仍有理由（目标、关系、承诺、判断）的占比
P 进展     时间窗里局面有实质变化的占比：认知、目标变了，或一件未了的事有了下文。
           新开一件事不算，失约也不算；有意等待的窗口不计
F 回收     已经了结或到期的依赖里，真正有了下文的占比；失约、赖账、过期算没回收，未到期的不计
A 能动性   玩家自己做的事 / (自己做的 + 导演安排的场合直接送到手里的 + 导演拿走选项的次数)。
           顺着提示去做仍算自己做的：提示没有替他选（代理量；反事实能动性见 agency_probe）
T 节奏     每个时间窗的事件强度落在合理区间内的程度，太满和太空都扣
M 公平     仅解谜：没下结论时还有路可走；下了结论则看证据是否充分
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loki.narrative.director import MEANINGFUL, NO_OP

if TYPE_CHECKING:  # pragma: no cover
    from loki.narrative.env import NarrativeEnv

METRICS_VERSION = "metrics/3"
WINDOW = 3
# 预先定下的权重（取自 Phase II §4.4；解谜从 P/T/F 各匀出 0.05 给 M）
PROFILES: dict[str, dict[str, Any]] = {
    "mystery": {"w": {"C": .25, "A": .20, "I": .15, "F": .10, "P": .10, "T": .05, "M": .15}, "band": (0.3, 1.3)},
    "reciprocity": {"w": {"C": .25, "A": .20, "I": .15, "F": .15, "P": .15, "T": .10}, "band": (0.3, 1.5)},
    "collective": {"w": {"C": .25, "A": .20, "I": .15, "F": .15, "P": .15, "T": .10}, "band": (0.6, 2.6)},
}
INTERVENTION_COST = 0.02
WASTE_COST = 0.03
SILENT = {"offer_passed", "curtain"}  # 机会没人接、落幕：不算发生了什么


def _handed(e: Any, by_id: dict[str, Any], depth: int = 2) -> bool:
    """玩家没动手、由导演造成的场合直接送来的收获（邀请来的、让他开口的）。"""
    if e.actor == "player":
        return False
    todo = [(c, 1) for c in e.causes]
    while todo:
        c, d = todo.pop()
        x = by_id.get(c)
        if x is not None and x.by_loki and x.type not in ("hint", "recall"):
            return True
        if x is not None and d < depth:
            todo += [(y, d + 1) for y in x.causes]
    return False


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

    def by_story(e: Any) -> bool | None:
        # 提示不算来由：本来没来由的事，提示一下还是没来由
        src = [by_id[c] for c in e.causes if c in by_id and by_id[c].type not in ("hint", "recall")]
        if src and all(x.by_loki for x in src):
            return None
        return any(not x.by_loki for x in src)

    big = [v for e in own if e.importance >= MEANINGFUL and not e.data.get("exogenous") and e.type not in SILENT
           and (v := by_story(e)) is not None]
    put("C", sum(big), len(big))
    acts = [e for e in own if e.actor and e.actor != "player" and "own_reason" in e.data]
    put("I", sum(1 for e in acts if e.data["own_reason"]), len(acts))

    moved = active = 0
    for i in range(0, len(pulses) - 1, WINDOW):
        seg = pulses[i:i + WINDOW + 1]
        if any(p["waiting"] for p in seg):
            continue
        active += 1
        keys = ("alive", "known", "goals")
        moved += any(seg[0][k] != seg[-1][k] for k in keys) or any("paid" in p["closed"].values() for p in seg[1:])
    put("P", moved, active)

    end = host.tick
    closed = [how for p in pulses if p["tick"] > since for how in p["closed"].values()]
    still = pulses[-1]["deps"] if pulses else {}
    overdue = [d for d in still if still[d] <= end]
    put("F", closed.count("paid"), len(closed) + len(overdue), broken=closed.count("broken"),
        expired=closed.count("expired"), censored=len(still) - len(overdue))

    mine = sum(1 for e in own if e.actor == "player" and e.importance >= 0.35)
    handed = sum(1 for e in own if e.target == "player" and e.type in GAINS and _handed(e, by_id))
    removed = sum(1 for e in win if e.by_loki and e.data.get("options_delta", 0) < 0)
    put("A", mine, mine + handed + removed, handed=handed, removed=removed)

    lo, hi = prof["band"]
    miss = windows = 0.0
    for t0 in range(since, end, WINDOW):
        if any(p["waiting"] for p in pulses if t0 < p["tick"] <= t0 + WINDOW):
            continue
        span = min(WINDOW, end - t0)
        x = sum(e.importance for e in own if t0 < e.tick <= t0 + WINDOW and e.type not in SILENT) * WINDOW / span
        miss += min(1.0, (lo - x) / lo if x < lo else (x - hi) / hi if x > hi else 0.0)
        windows += 1
    put("T", windows - miss, windows)

    if host.mechanism == "mystery":
        out["M"] = _fairness(env)

    applied = [r for r in env.director.records if r.status == "committed" and r.verb != NO_OP and r.tick >= since]
    used = {c for e in own if e.type not in SILENT for c in [*e.causes, *e.data.get("prompted_by", [])]}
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


def agency_probe(env: "NarrativeEnv", horizon: int = 8, limit: int = 5) -> dict[str, Any]:
    """能动性探针：同一快照、同一噪声，只换玩家这一步，看之后的局面是否真的不同。

    之后玩家都不再动手，所以差别只能来自这一步。只比较状态，不比较措辞；走动本身不算后果。
    """
    kinds: dict[str, Any] = {}
    for a in env.host.player_actions():
        kinds.setdefault(a[0] if isinstance(a[0], str) else a.action.spec.id, a)  # 每种动作取一个
    acts = [a for k, a in kinds.items() if k not in ("move", "wait")][:limit]
    marks = []
    for a in ["wait", *acts]:
        b = env.fork("agency")
        b.tick(a)
        while not b.done and b.host.tick < env.host.tick + horizon:
            b.tick("wait")
        marks.append(b.host.consequences())
    return {"options": len(acts), "distinct": len(set(marks)), "matters": len(set(marks)) > 1 if acts else None}
