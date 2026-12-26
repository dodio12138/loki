"""把决策输入变成数字特征，给小 ranker 用。

只读 observation["input"]，和语言模型看到的是同一份内容。
特征里没有任何名字：实体只按类型和它在局面里的关系出现，所以换个故事也能用。
"""

from __future__ import annotations

import re
from typing import Any

from loki.narrative.stage import parse

FEATURES_VERSION = "features/1"
MECHS = ("mystery", "reciprocity", "collective")
REASONS = ("stall", "refusal", "breach", "bond", "decision", "knowledge", "goal_changed", "disturbance", "dependency_due")
DEPS = ("favor", "promise", "breach", "decision", "motif", "question")
VERBS = ("no_op", "hint", "recall", "opportunity", "invite", "floor")
TYPES = ("clue", "actor", "place", "task", "res")
REFUSED = {"refused", "favor_refused", "offer_passed", "declined", "dont_know"}
KIND = {"help", "keep", "repay", "repaid", "repaid_tip", "promise", "mended", "favor"}
QUIET = {"move", "hint", "recall", "invite", "floor", "offer_passed", "dont_know"}
_KEY = re.compile(r"^([\w.]+)\((.*)\)$")


class _Scene:
    """一个局面的索引：谁在哪、谁缺什么、什么东西在哪儿。全部来自视图。"""

    def __init__(self, inp: dict[str, Any]):
        self.inp, self.v, self.p = inp, inp["view"], inp["view"]["projection"]
        self.f: dict[str, dict[tuple[str, ...], Any]] = {}
        for k, val in self.v["state"].items():
            m = _KEY.match(k)
            if m:
                self.f.setdefault(m.group(1), {})[tuple(x for x in m.group(2).split(",") if x)] = val
        self.tick, self.left = self.p["tick"], self.p["left"]
        self.horizon = self.v["stage"]["horizon"]
        k = self.p["K"]
        self.unknown = {*k["leads"], *(h["clue"] for h in k["holders"])}
        self.known = set(k["known"])
        self.holders = {}
        for h in k["holders"]:
            self.holders.setdefault(h["npc"], []).append(h["clue"])
        self.here = self.get("at", "player")
        self.actors = {a[0] for a in self.f.get("at", {})}
        self.deps = self.p["D"]
        self.events = self.v["events"]

    def get(self, pred: str, *args: str) -> Any:
        return self.f.get(pred, {}).get(args)

    def type_of(self, x: str) -> str:
        if x in self.actors:
            return "actor"
        if x in self.unknown or x in self.known or (x,) in self.f.get("where", {}) or (x,) in self.f.get("guarded", {}):
            return "clue"
        if (x,) in self.f.get("progress", {}) or (x,) in self.f.get("site", {}):
            return "task"
        if (x,) in self.f.get("source", {}) or any(a[-1] == x for p in ("needs", "has") for a in self.f.get(p, {})):
            return "res"
        return "place"

    def recent(self, n: int) -> list[dict[str, Any]]:
        return [e for e in self.events if e["tick"] > self.tick - n]

    def trust(self, a: str, b: str = "player") -> float:
        return float(self.get("trust", a, b) or 0)

    def needs(self, a: str) -> list[str]:
        return [k[1] for k, v in self.f.get("needs", {}).items() if k[0] == a and v is True]

    def use_of(self, place: str) -> dict[str, float]:
        """一个地方对玩家有什么用。"""
        src = [r[0] for r, p in self.f.get("source", {}).items() if p == place and (self.get("stock", r[0]) or 0) > 0]
        wanted = {r for a in self.actors for r in self.needs(a)}
        return {
            "clues": float(sum(1 for c, p in self.f.get("where", {}).items() if p == place and c[0] in self.unknown)),
            "supply": float(any(r in wanted for r in src)),
            "task": float(any(p == place and (self.get("progress", t[0]) or 0) < (self.get("required", t[0]) or 0)
                              for t, p in self.f.get("site", {}).items())),
            "people": float(sum(1 for a, p in self.f.get("at", {}).items() if p == place and a[0] != "player")),
            "player": float(self.here == place),
        }


def _clip(x: float, hi: float = 1.0) -> float:
    return max(-hi, min(hi, x))


def state_features(s: _Scene) -> dict[str, float]:
    p, k, h = s.p, s.p["K"], max(1, s.horizon)
    out: dict[str, float] = {f"mech.{m}": float(s.v["stage"]["mechanism"] == m) for m in MECHS}
    out |= {"t.done": s.tick / h, "t.left": min(1.0, s.left / 20), "budget": s.inp["budget"] / 4}
    why = [r.split(":")[0] for r in s.inp["reasons"]]
    out |= {f"why.{r}": float(r in why) for r in REASONS}
    out |= {"K.applies": float(k["alive"] is not None), "K.alive": (k["alive"] or 0) / max(1, k["initial"] or 1),
            "K.solved": float(k["alive"] == 1), "K.bits": (k["entropy_bits"] or 0) / 3, "K.leads": min(1.0, len(k["leads"]) / 5),
            "K.known": min(1.0, len(k["known"]) / 5), "K.disputed": float(bool(k["disputed"])),
            "K.holders_here": min(1.0, sum(x["here"] for x in k["holders"]) / 2),
            "K.holders_away": min(1.0, sum(not x["here"] for x in k["holders"]) / 3)}
    for d in DEPS:
        out[f"D.{d}"] = min(1.0, sum(x["kind"] == d for x in s.deps) / 2)
    out |= {"D.overdue": min(1.0, sum(x["overdue"] for x in s.deps) / 2),
            "D.age": min(1.0, max((x["age"] for x in s.deps), default=0) / 12),
            "D.soon": float(any(0 <= x["due"] - s.tick <= 2 for x in s.deps))}
    mine = [x for x in p["V"] if x["status"] == "open"]
    out |= {"V.open": min(1.0, len(mine) / 4), "V.stakes": max((x["stakes"] for x in mine), default=0.0),
            "V.player_open": float(any(x["subject"] == "player" for x in mine)),
            "V.done": min(1.0, sum(x["status"] == "satisfied" for x in p["V"]) / 3),
            "V.failed": min(1.0, sum(x["status"] == "failed" for x in p["V"]) / 2),
            "V.waiting": float(any(x["intentional_wait"] for x in p["V"]))}
    r = p["R"]
    near = [x["together"] for x in r if x["together"] is not None]
    solo = [x["alone"] for x in r if x["alone"] is not None]
    out |= {"R.blocked": min(1.0, sum(x["together"] is None for x in r) / 2), "R.any": float(bool(near)),
            "R.near": min(1.0, min(near, default=9) / 8), "R.solo": float(bool(solo)),
            "R.slack": _clip((s.left - max(near, default=0)) / 12)}
    loud = [e for e in s.events if e["type"] not in QUIET and not e["by_director"]]
    r3 = s.recent(3)
    out |= {"E.busy": min(1.0, sum(e in loud for e in r3) / 5),
            "E.silence": min(1.0, (s.tick - max((e["tick"] for e in loud), default=0)) / 6),
            "E.refused": min(1.0, sum(e["type"] in REFUSED for e in r3) / 3), "E.kind": min(1.0, sum(e["type"] in KIND for e in r3) / 2),
            "E.player": min(1.0, sum(e["actor"] == "player" for e in r3) / 4),
            "E.directed": min(1.0, sum(e["by_director"] for e in s.events) / 3)}
    shut = [a[0] for a, v in s.f.get("open", {}).items() if v is False]
    out |= {"W.shut": min(1.0, len(shut) / 2), "W.shut_useful": float(any(sum(list(s.use_of(x).values())[:3]) > 0 for x in shut)),
            "W.need_others": min(1.0, sum(bool(s.needs(a)) for a in s.actors if a != "player") / 3),
            "W.need_player": float(bool(s.needs("player"))),
            "W.can_help": float(any(r in s.needs(a) and (s.get("has", "player", r) or 0) > 0 for a in s.actors - {"player"} for r in s.needs(a))),
            "W.work_left": min(1.0, sum(max(0, (s.get("required", t[0]) or 0) - v) for t, v in s.f.get("progress", {}).items()) / 6),
            "W.company": min(1.0, s.use_of(s.here)["people"] / 3) if s.here else 0.0, "W.offers": float(bool(s.v["offers"])),
            "W.hints": float(bool(s.v["hints"]))}
    return out


_CAND0 = [f"verb.{v}" for v in VERBS] + [f"to.{t}" for t in TYPES] + [
    "c.in_dep", "c.dep_overdue", "c.dep_age", "c.refs", "c.touched", "c.refused_lately", "c.here", "c.trust", "c.needs",
    "c.can_help", "c.holds_unknown", "c.guard_gap", "c.is_lead", "c.lead_here", "c.lead_guard", "c.lead_shut", "c.has_needed",
    "c.work_gap", "c.work_skilled", "o.opens", "o.closes", "o.reveals", "o.adds_need", "o.other", "o.already",
    "o.use_clues", "o.use_supply", "o.use_task", "o.use_people", "o.on_player"]


def candidate_features(s: _Scene, c: dict[str, Any]) -> dict[str, float]:
    x = dict.fromkeys(_CAND0, 0.0)
    x[f"verb.{c['verb']}"] = 1.0
    a = c["args"]
    if c["verb"] == "no_op":
        return x
    who = a.get("npc") or a.get("target") or ""
    if c["verb"] != "opportunity":
        kind = s.type_of(who)
        x[f"to.{kind}"] = 1.0
        ds = [d for d in s.deps if who in d["entities"]]
        x |= {"c.in_dep": float(bool(ds)), "c.dep_overdue": float(any(d["overdue"] for d in ds)),
              "c.dep_age": min(1.0, max((d["age"] for d in ds), default=0) / 12),
              "c.touched": min(1.0, sum(who in (e["actor"], e["target"]) for e in s.recent(5)) / 4),
              "c.refused_lately": float(any(e["type"] in REFUSED and who in (e["actor"], e["target"]) for e in s.recent(4)))}
        if kind == "actor":
            clues = s.holders.get(who, [])
            gaps = [s.trust(who) - (s.get("guarded", q) or 0) for q in ([a["clue"]] if "clue" in a else clues)]
            needs = s.needs(who)
            x |= {"c.here": float(s.get("at", who) == s.here), "c.trust": _clip(s.trust(who) / 4),
                  "c.needs": float(bool(needs)), "c.can_help": float(any((s.get("has", "player", r) or 0) > 0 for r in needs)),
                  "c.holds_unknown": float(bool(clues)), "c.guard_gap": _clip(max(gaps, default=0) / 3),
                  "c.has_needed": float(any((s.get("has", who, r) or 0) > 0 for r in s.needs("player")))}
        elif kind == "clue":
            hold = [n for n, cs in s.holders.items() if who in cs]
            where = s.get("where", who)
            guard = s.get("guarded", who) or 0
            x |= {"c.is_lead": 1.0, "c.lead_here": float(where == s.here and where is not None or any(s.get("at", n) == s.here for n in hold)),
                  "c.lead_guard": _clip(max((s.trust(n) - guard for n in hold), default=0) / 3),
                  "c.lead_shut": float(where is not None and s.get("open", where) is False), "c.holds_unknown": float(bool(hold))}
        elif kind == "task":
            gap = (s.get("required", who) or 0) - (s.get("progress", who) or 0)
            x |= {"c.work_gap": min(1.0, gap / 5), "c.here": float(s.get("site", who) == s.here),
                  "c.work_skilled": float(any(k[1] == who for k, v in s.f.get("skill", {}).items() if v))}
    x["c.refs"] = min(1.0, len(c["refs"]) / 3)
    for t in c.get("effects", []):
        e = parse(t)
        x["o.already"] = max(x["o.already"], float(s.get(e.pred, *e.args) == e.value))
        if e.pred == "open" and e.args:
            x["o.opens" if e.value is True else "o.closes"] = 1.0
            for k, v in s.use_of(e.args[0]).items():
                key = "o.on_player" if k == "player" else f"o.use_{k}"
                x[key] = min(1.0, v / (3 if k in ("clues", "people") else 1))
        elif e.pred == "hidden":
            x["o.reveals" if e.value is False else "o.closes"] = 1.0
        elif e.pred == "needs":
            x["o.adds_need"] = 1.0
        else:
            x["o.other"] = 1.0
    return x


def featurize(inp: dict[str, Any]) -> tuple[list[str], list[list[float]]]:
    """返回 (候选编号, 每个候选一行特征)。"""
    s = _Scene(inp)
    st = state_features(s)
    rows = []
    for c in inp["candidates"]:
        rows.append([*st.values(), *candidate_features(s, c).values()])
    return [c["id"] for c in inp["candidates"]], rows


def names(inp: dict[str, Any]) -> list[str]:
    return [*state_features(_Scene(inp)), *_CAND0]


# 消融用的特征组
GROUPS = {"V": ("V.",), "R": ("R.",), "K": ("K.", "c.holds_unknown", "c.guard_gap", "c.is_lead", "c.lead"), "D": ("D.", "c.in_dep", "c.dep"),
          "mechanism": ("mech.",)}
