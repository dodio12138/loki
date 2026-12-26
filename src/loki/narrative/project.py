"""叙事投影：从宿主的真实状态和事件算出 V/R/K/D。只读，不写任何东西。

V 价值   谁在乎什么、押了多少（目标定义 + 目标状态）
R 可达   从现在起到收场，目标还走不走得通（宿主动作的松弛可达性）
K 认知   观察者凭手里的证据排除到了哪一步
D 依赖   已经发生、还没有下文的事：人情、承诺、表决、部分匹配的 motif
算不出来的写 None 并给原因。
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, NamedTuple

from loki.narrative.stage import Expr, PSEUDO, Ref

if TYPE_CHECKING:  # pragma: no cover
    from loki.narrative.host import RuleHost

DUE_AFTER = 8  # 没有明确期限的依赖，放多久算到期


def entropy(n: int) -> float | None:
    return round(math.log2(n), 3) if n > 0 else None


# ---------------------------------------------------------------- D


def dependencies(h: "RuleHost") -> list[dict[str, Any]]:
    f, src = h.scope.facts, h._src
    tick_of = h._tick_of
    out: dict[str, dict[str, Any]] = {}

    def add(did: str, kind: str, ents: list[str], refs: list[str], due: int | None) -> None:
        refs = [r for r in refs if r in tick_of]
        since = min((tick_of[r] for r in refs), default=0)
        out[did] = {"id": did, "kind": kind, "entities": ents, "refs": refs, "since": since,
                    "due": due if due is not None else since + DUE_AFTER}

    for (pred, args), v in f.items():
        if pred == "owes" and v is True:
            add(f"owes:{args[0]}>{args[1]}", "favor", list(args), [src.get((pred, args), "")], None)
        elif pred == "promise" and v in ("open", "broken"):
            add(f"{'promise' if v == 'open' else 'breach'}:{args[0]}>{args[1]}", "promise" if v == "open" else "breach", list(args),
                [src.get((pred, args), "")], f.get(("promise_due", args)) if v == "open" else None)
        elif pred == "decision.status" and v in ("open", "resolved"):
            voters = h.pack.decisions[args[0]].eligible
            add(f"decision:{args[0]}", "decision", [args[0], *voters], [src.get((pred, args), "")], None)
    for hit in h.loki.sifter.open_partials():
        if hit.pattern in ("reciprocity", "promise_arc", "betrayal_repair"):
            continue  # 已经由事实覆盖，不重复计
        ents = sorted(set(hit.bindings.values()))
        add(f"motif:{hit.pattern}:{'+'.join(ents)}", "motif", ents, hit.event_ids, None)
    return [out[k] for k in sorted(out)]


# ---------------------------------------------------------------- R


def reachable(h: "RuleHost", goals: list[str], actors: list[str], depth: int, *,
              truth_known: bool = False) -> dict[str, int | None]:
    """松弛可达性（忽略删除效果）：给出达成目标的步数下界；None = 在 depth 内连松弛版都走不通。

    actors 决定是“靠自己”还是“大家一起”；外生规则总是算在内。结果是下界，不是预测。
    默认不看真相：对玩家还排除不掉的每个假说都要走得通才算数，否则步数本身就会泄露答案。
    truth_known=True 只给离线指标用。
    """
    vals: dict[tuple, set] = {k: {v} for k, v in h.scope.facts.items()}
    todo: dict[str, int | None] = {g: None for g in goals}
    clue_of = h.st.clue_attr
    hyps = h.pack.hypotheses
    maybe = [h.scope.facts[("truth", ())]] if truth_known and hyps else h.alive("player") if hyps else []
    if hyps:
        vals[("truth", ())] = set(maybe)

    def attain(pred: str, args: tuple[str, ...], layer: int) -> set:
        if pred == "now":
            return {h.tick + layer}
        if pred == "left":
            return {h.horizon - h.tick - layer}
        if pred == "alive_n":
            got = {attr for c, attr in clue_of.items() if True in vals.get(("knows", (args[0], c)), ())}
            worst = max((sum(all(hyps[x][a] == hyps[t][a] for a in got) for x in hyps) for t in maybe), default=0)
            return set(range(worst, len(hyps) + 1))
        return vals.get((pred, args)) or {None}

    def rhs(v: Any, actor: str | None, b: dict[str, str], layer: int) -> set:
        if isinstance(v, Ref):
            return {(x or 0) + v.plus if v.plus else x for x in attain(v.pred, h._args(v.args, actor, b), layer)}
        return {h._rhs(v, actor, b)}

    def sat(e: Expr, actor: str | None, b: dict[str, str], layer: int) -> bool:
        xs, ys = attain(e.pred, h._args(e.args, actor, b), layer), rhs(e.value, actor, b, layer)
        if e.op == "=":
            return bool(xs & ys)
        if e.op == "!=":
            return any(x != y for x in xs for y in ys)
        xs2, ys2 = [x or 0 for x in xs], [y or 0 for y in ys]
        lo_x, hi_x, lo_y, hi_y = min(xs2), max(xs2), min(ys2), max(ys2)
        return {">=": hi_x >= lo_y, "<=": lo_x <= hi_y, ">": hi_x > lo_y, "<": lo_x < hi_y}[e.op]

    def check(layer: int) -> None:
        for g in goals:
            if todo[g] is None and all(sat(e, None, {}, layer) for e in h.st.goals[g][1]):
                todo[g] = layer

    check(0)
    pool = [g for a in actors for g in h.st.groundings[a]]
    rules = [(r, b) for r in h.st.rules if not r.spec.reset for b in (r.binds or ({},))
             if not (r.spec.once and f"{r.spec.id}:{','.join(b.values())}" in h.fired)]
    for layer in range(1, depth + 1):
        if all(v is not None for v in todo.values()):
            break
        new: dict[tuple, set] = {}
        for g in pool:
            if not all(sat(e, g.actor, g.bind, layer) for e in g.action.when):
                continue
            c = g.action.spec.contract
            if c == "enact":
                for (d, _), eff in h.st.enact.items():
                    if d == g.bind["d"]:
                        _relax(h, eff, g, attain, rhs, layer, new)
                new.setdefault(("decision.status", (g.bind["d"],)), set()).add("applied")
            elif c == "open":
                d = g.bind["d"]
                new.setdefault(("decision.status", (d,)), set()).add("open")
                for a in h.pack.decisions[d].eligible:
                    new.setdefault(("decision.eligible", (d, a)), set()).add(True)
                for o in h.pack.decisions[d].options:
                    new.setdefault(("decision.allowed", (d, o)), set()).add(True)
            elif c == "vote":
                new.setdefault(("decision.vote", (g.bind["d"], g.actor)), set()).add(g.bind["o"])
            elif c == "resolve":
                d = g.bind["d"]
                for o in h.pack.decisions[d].options:
                    if any(o in vals.get(("decision.vote", (d, a)), ()) for a in h.pack.decisions[d].eligible):
                        new.setdefault(("decision.result", (d,)), set()).add(o)
                        new.setdefault(("decision.status", (d,)), set()).add("resolved")
            elif c == "pledge":
                new.setdefault(("group.ack", (g.bind["g"], g.bind["q"], g.actor)), set()).add("accepted")
            for case in g.action.cases:
                if all(sat(e, g.actor, g.bind, layer) for e in case.when):
                    _relax(h, case.do, g, attain, rhs, layer, new)
        waiting_rule = False
        for r, b in rules:
            if r.spec.at is not None and h.tick + layer < r.spec.at:
                waiting_rule = True  # 到点才发生的事还没到
                continue
            if all(sat(e, None, b, layer) for e in r.when):
                _relax(h, r.do, _Rule(b), attain, rhs, layer, new)
        grew = False
        for k, s in new.items():
            cur = vals.setdefault(k, set() if k in h.scope.facts else {None})
            if not s <= cur:
                cur |= s
                grew = True
        check(layer)
        if not grew and not waiting_rule and not any(e.pred in PSEUDO for g in goals for e in h.st.goals[g][1]):
            break
    return todo


class _Rule(NamedTuple):
    bind: dict[str, str]
    actor: None = None


def _relax(h: "RuleHost", do: tuple[Expr, ...], g: Any, attain: Any, rhs: Any, layer: int, new: dict) -> None:
    for e in do:
        k = (e.pred, h._args(e.args, g.actor, g.bind))
        ys = rhs(e.value, g.actor, g.bind, layer)
        if e.op != "=":
            sign = 1 if e.op == "+=" else -1
            ys = {max(-9, min(9, (x or 0) + sign * (y or 0))) for x in attain(*k, layer) for y in ys}
        new.setdefault(k, set()).update(ys)


# ---------------------------------------------------------------- 投影与视图


def _knowledge(h: "RuleHost", who: str) -> dict[str, Any]:
    f = h.scope.facts
    known = h.known_clues(who)
    alive, total = h.alive(who), len(h.pack.hypotheses)
    heard = sorted(c for c in h.pack.clues if f.get(("heard", (who, c))) is not None)
    disputed = [c for c in heard if c in known and f[("heard", (who, c))] != f[("obs", (c,))]]
    return {"observer": who, "known": known, "heard": heard, "disputed": disputed,
            "leads": [c for c in h.pack.clues if c not in known and not f.get(("hidden", (c,)))],
            "alive": len(alive) if total else None, "initial": total or None,
            "entropy_bits": entropy(len(alive)) if total else None}


def project(h: "RuleHost") -> dict[str, Any]:
    """导演视角的 V/R/K/D。不含真相、线索内容、角色私下的打算。"""
    open_goals = [g for g, s in h.goal_status.items() if s == "open"]
    left = h.horizon - h.tick
    depth = min(left, 8)
    groups = h.pack.groups
    shared = [g for g in open_goals if h.pack.goals[g].owner in groups or h.pack.goals[g].owner == "player"]
    solo = reachable(h, shared, ["player"], depth) if shared else {}
    joint = reachable(h, open_goals, list(h.pack.actors), depth) if open_goals else {}
    v = [{"goal": g, "subject": s.owner, "status": h.goal_status[g], "stakes": s.stakes,
          "intentional_wait": h.waiting(g)} for g, s in h.pack.goals.items()]
    r = [{"goal": g, "alone": solo.get(g), "together": joint[g], "ticks_left": left,
          "basis": "relaxed_lower_bound"} for g in open_goals]
    f = h.scope.facts
    unknown = [c for c in h.pack.clues if f.get(("knows", ("player", c))) is not True]
    holders = [{"clue": c, "npc": a, "here": f.get(("at", (a,))) == f.get(("at", ("player",)))}
               for c in unknown for a in h.st.npcs if f.get(("knows", (a, c))) is True]
    return {"tick": h.tick, "left": left, "V": v, "R": r, "K": {**_knowledge(h, "player"), "holders": holders},
            "D": [{**d, "age": h.tick - d["since"], "overdue": h.tick > d["due"]} for d in dependencies(h)]}


def pulse(h: "RuleHost") -> dict[str, Any]:
    """每 tick 都记的轻量读数，用来画轨迹、算指标。"""
    deps = dependencies(h)
    return {"tick": h.tick, "alive": len(h.alive("player")) if h.pack.hypotheses else None,
            "known": len(h.known_clues("player")), "goals": dict(h.goal_status),
            "deps": {d["id"]: d["due"] for d in deps}, "waiting": any(h.waiting(g) for g in h.pack.waits)}


def _public(h: "RuleHost", e: Any) -> dict[str, Any]:
    return {"id": e.id, "tick": e.tick, "type": e.type, "actor": e.actor, "target": e.target,
            "place": e.location, "causes": e.causes, "by_director": e.by_loki}


SECRET = frozenset({"truth", "obs", "claim", "heard", "decision.vote", "sway", "concluded"})


def public_state(h: "RuleHost") -> dict[str, Any]:
    """导演看得到公开局面和谁知道什么，看不到真相、线索内容、个人看重程度、尚未公开的投票。"""
    return {f"{p}({','.join(a)})": v for (p, a), v in sorted(h.scope.facts.items(), key=str)
            if p not in SECRET and not p.startswith(("group.", "policy.", "decision.", "clock."))}


def view(h: "RuleHost", principal: str) -> dict[str, Any]:
    f, chron = h.scope.facts, h.loki.memory.chronicle
    if principal == "teacher":
        return {"truth": h.val("truth", ()), "facts": {f"{p}({','.join(a)})": v for (p, a), v in sorted(f.items(), key=str)},
                "projection": project(h), "outcome": h.outcome()}
    if principal == "director":
        return {"stage": {"mechanism": h.mechanism, "horizon": h.horizon}, "state": public_state(h),
                "events": [_public(h, e) for e in chron[-16:]], "offers": [dict(o) for o in h.offers],
                "hints": [x["target"] for x in h.hints], "projection": project(h)}
    if principal == "player" or principal.startswith("actor:"):
        who = "player" if principal == "player" else principal.split(":", 1)[1]
        if who not in h.pack.actors:
            raise ValueError(f"没有这个主体：{who}")
        here = f.get(("at", (who,)))
        return {"who": who, "at": here, "present": [a for a in h._present(here) if a != who],
                "events": [{**_public(h, e), "text": e.data.get("text", "")} for e in chron if who in e.witnesses][-24:],
                "clues": {c: f[("obs", (c,))] for c in h.known_clues(who)},
                "heard": {c: f[("heard", (who, c))] for c in h.pack.clues if f.get(("heard", (who, c))) is not None},
                "alive": h.alive(who) if h.pack.hypotheses else None,
                "has": {r: n for r in h.st.by_type.get("res", []) if (n := f.get(("has", (who, r))))},
                "goals": {g: h.goal_status[g] for g, s in h.pack.goals.items() if s.owner == who}}
    raise ValueError(f"未知视角 {principal}")
