"""考场够不够格：导演的选择到底能不能改变结局。

    loki lab room winter_loan,two_beds --seeds 6

以前的搜索导演（policies.SearchDirector）优化的是过程指标 Q，里面没有结局，所以它赢不了不干预，说明不了舞台没有空间。
这里直接看主目标成没成：

    best     每个动作都推演到终局，挑主目标达成率最高的
    worst    同样推演，挑最低的。它和 best 的差距就是选对选错有多要紧
    none     不干预
    fixed:甲 一有机会就用机会甲，不看局面。它要是也能拿高分，这个舞台就考不出判断

推演用别的噪声编号，对几种玩家取平均：不知道眼前这局是哪种玩家，也看不到真实的未来。
best 最多往后想两步，所以是保守的下限，不是理论最优。
"""

from __future__ import annotations

import random
from concurrent.futures import ProcessPoolExecutor
from statistics import mean
from typing import Any, Callable

from loki.narrative.director import Candidate, Choice, NO_OP, Request
from loki.narrative.env import NarrativeEnv
from loki.narrative.policies import TEACHER_PLAYERS, NoDirector, RandomDirector, RuleDirector, answer, noop
from loki.narrative.stage import StagePack, load_stage

SALTS = (201, 202)
DELAYS = (1, 3, 5)
MARGIN = 0.08  # 推演次数少，差距小于这个数当成噪声，不动


def main_goal(pack: StagePack) -> str:
    """主目标：利害最大的那个；一样大时，玩家自己的优先。"""
    return max(pack.goals, key=lambda g: (pack.goals[g].stakes, pack.goals[g].owner == "player", g))


def reached(env: NarrativeEnv, goal: str | Callable[[NarrativeEnv], float]) -> float:
    """goal 是目标名就看成没成；是函数就用它打分（drama.py 看弯和冲突）。"""
    if callable(goal):
        return goal(env)
    return float(env.host.goal_status.get(goal) == "satisfied")


Later = tuple[str, int]  # 之后再用哪个机会，至少隔几个 tick


def _branch(env: NarrativeEnv, req: Request, c: Candidate, goal: str | Callable[[NarrativeEnv], float], then: Later | None) -> float:
    got = []
    for pl in TEACHER_PLAYERS:
        for s in SALTS:
            b = env.fork(f"{c.id}/{pl}/{s}", player=pl, salt=s)
            b.director.open = {req.request_id: req.model_copy(update={"scope": b.host.label, "revision": b.host.revision,
                                                                     "state_digest": b.host.digest()})}
            b.submit(answer(req, c, "rollout"), "room")
            while (r := b.next_decision()) is not None:
                pick = next((x for x in r.candidates if then and x.args.get("id") == then[0] and r.tick >= req.tick + then[1]), noop(r))
                b.submit(answer(r, pick, "rollout"), "room")
            got.append(reached(b, goal))
    return mean(got)


def lookahead(env: NarrativeEnv, req: Request, goal: str | Callable[[NarrativeEnv], float], deep: bool = True) -> dict[str, float]:
    """每个动作的主目标达成率。deep 时还试“之后再用一个机会”，取最好的接法：有的局面要先甲、等一会儿、再乙。"""
    # 眼下用不了的也算：前一步可能正好让它能用
    opps = [o for o in getattr(env.host, "st").opps if o not in env.host.used]  # type: ignore[attr-defined]
    out = {}
    for c in req.candidates:
        out[c.id] = _branch(env, req, c, goal, None)
        for o in opps if deep else []:
            for d in DELAYS:
                if (callable(goal) or out[c.id] < 1) and o != c.args.get("id"):
                    out[c.id] = max(out[c.id], _branch(env, req, c, goal, (o, d)))
    return out


class OutcomeDirector:
    """看结局的搜索。sign=1 挑最好，-1 挑最坏。要用快照，是上界参考，不能上线。"""

    privileged = True

    def __init__(self, goal: str | Callable[[NarrativeEnv], float], sign: int = 1):
        self.goal, self.sign, self.name = goal, sign, "best" if sign > 0 else "worst"

    def choose(self, req: Request, env: NarrativeEnv | None = None) -> Choice:
        assert env is not None
        v, stay = lookahead(env, req, self.goal, deep=self.sign > 0), noop(req)
        c = max(req.candidates, key=lambda c: (self.sign * v[c.id], c.verb == NO_OP, c.key))
        return answer(req, c if self.sign * (v[c.id] - v[stay.id]) >= MARGIN else stay, "outcome", f"{v[stay.id]:.2f}→{v[c.id]:.2f}")


class FixedDirector:
    """只认一个机会，能用就用。"""

    privileged = False

    def __init__(self, opp: str):
        self.opp, self.name = opp, f"fixed:{opp}"

    def choose(self, req: Request, env: NarrativeEnv | None = None) -> Choice:
        return answer(req, next((c for c in req.candidates if c.args.get("id") == self.opp), noop(req)), "fixed")


def _play(job: tuple[str, int, str, str]) -> dict[str, Any]:
    stage, seed, player, how = job
    pack = load_stage(stage)
    goal = main_goal(pack)
    pol: Any = FixedDirector(how[6:]) if how.startswith("fixed:") else {"none": NoDirector, "rule": RuleDirector, "random": lambda: RandomDirector(seed),
                "best": lambda: OutcomeDirector(goal), "worst": lambda: OutcomeDirector(goal, -1)}[how]()
    env = NarrativeEnv(stage, seed, player).run(pol)
    acted = [r for r in env.director.records if r.status == "committed" and r.verb != NO_OP]
    return {"stage": stage, "seed": seed, "player": player, "how": how, "goal": goal, "opening": getattr(env.host, "opening", ""), "ok": reached(env, goal), "asked": len(env.director.records),
            "acts": [f"{r.verb}:{r.args.get('id') or r.args.get('npc') or r.args.get('target') or ''}@{r.tick}" for r in acted],
            "ticks": env.host.tick, "faults": list(env.host.faults)}


HOWS = ("none", "random", "rule", "best", "worst")


def run(stages: list[str], seeds: int = 6, seed0: int = 300, workers: int = 4) -> list[dict[str, Any]]:
    jobs = [(s, seed, p, h) for s in stages for seed in range(seed0, seed0 + seeds) for p in TEACHER_PLAYERS
            for h in (*HOWS, *(f"fixed:{o.id}" for o in load_stage(s).opportunities))]
    with ProcessPoolExecutor(workers) as ex:
        return list(ex.map(_play, jobs, chunksize=2))


def interval(d: list[float], n: int = 2000) -> tuple[float, float]:
    """同一局两种导演的差，重抽样 90% 区间。"""
    r = random.Random(0)
    xs = sorted(mean(r.choices(d, k=len(d))) for _ in range(n))
    return round(xs[int(n * .05)], 3), round(xs[int(n * .95) - 1], 3)


def summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by = {(r["stage"], r["seed"], r["player"], r["how"]): r for r in rows}
    out = []
    for s in dict.fromkeys(r["stage"] for r in rows):
        mine = [r for r in rows if r["stage"] == s]
        rate = {h: round(mean(x), 3) for h in dict.fromkeys(r["how"] for r in mine) if (x := [r["ok"] for r in mine if r["how"] == h])}
        base = [r for r in mine if r["how"] == "none"]
        gain = [by[s, r["seed"], r["player"], "best"]["ok"] - r["ok"] for r in base]
        kinds: dict[str, int] = {}
        for r in mine:
            if r["how"] == "best":
                for a in r["acts"]:
                    kinds[a.split("@")[0]] = kinds.get(a.split("@")[0], 0) + 1
        opens: dict[str, dict[str, float]] = {}
        for o in sorted({r["opening"] for r in mine} - {""}):
            opens[o] = {h: round(mean(r["ok"] for r in mine if r["opening"] == o and r["how"] == h), 2) for h in rate}
        out.append({"openings": opens, "problems": problems(rate, interval(gain), mean(r["asked"] for r in base)), "stage": s, "goal": mine[0]["goal"], "n": len(base), "rate": rate, "gain": round(mean(gain), 3), "ci90": interval(gain),
                    "asked": round(mean(r["asked"] for r in base), 1), "best_moves": dict(sorted(kinds.items(), key=lambda k: -k[1])[:4]),
                    "faults": sorted({f for r in mine for f in r["faults"]})[:2]})
    return out


def problems(rate: dict[str, float], ci: tuple[float, float], asked: float) -> list[str]:
    """合格标准，见 docs/narrative/exam.md。"""
    dumb = {h: v for h, v in rate.items() if h in ("random", "rule") or h.startswith("fixed:")}
    top = max(dumb, key=lambda h: dumb[h])
    return [why for ok, why in [
        (0.2 <= rate["none"] <= 0.7, f"不干预成了 {rate['none']:.2f}，要在 0.2–0.7"),
        (rate["best"] - rate["none"] >= 0.2 and ci[0] > 0, f"最好只比不干预高 {rate['best'] - rate['none']:.2f}，区间 {list(ci)}"),
        (rate["best"] - dumb[top] >= 0.1, f"{top} 不看局面也有 {dumb[top]:.2f}"),
        (rate["none"] - rate["worst"] >= 0.1, f"乱动也不坏事（{rate['worst']:.2f}）"),
        (asked >= 2, f"每局只问 {asked:.1f} 次")] if not ok]


def overall(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """按舞台平均，区间按舞台重抽样：舞台少，比按局数算更老实。"""
    def dumb(r: dict[str, Any]) -> float:
        return max(v for h, v in r["rate"].items() if h in ("random", "rule") or h.startswith("fixed:"))
    gain, over = [r["rate"]["best"] - r["rate"]["none"] for r in rows], [r["rate"]["best"] - dumb(r) for r in rows]
    return {"stages": len(rows), "passed": sum(not r["problems"] for r in rows), "games": sum(r["n"] for r in rows),
            **{h: round(mean(r["rate"][h] for r in rows), 3) for h in HOWS},
            "best-none": round(mean(gain), 3), "ci90": interval(gain), "best-不看局面里最好的": round(mean(over), 3), "ci90_2": interval(over)}


def show(rows: list[dict[str, Any]]) -> str:
    out = []
    for r in rows:
        q, dumb = r["rate"], {h: v for h, v in r["rate"].items() if h.startswith("fixed:")}
        out.append(("✓ " if not r["problems"] else "✗ ") + "；".join(r["problems"]))
        out.append(f"{r['stage']:16s} {r['goal']:10s} 不干预 {q['none']:.2f}  " + "  ".join(f"{h} {q[h]:.2f}" for h in HOWS[1:] if h in q)
                   + f"  best−none {r['gain']:+.2f} {list(r['ci90'])}  问 {r['asked']} 次  {r['best_moves']}" + ("  " + " ".join(f"{h} {v:.2f}" for h, v in dumb.items()))
                   + (f"  报错 {r['faults']}" if r["faults"] else ""))
        out += [f"      {o:18s} " + " ".join(f"{h} {v:.2f}" for h, v in d.items()) for o, d in r["openings"].items()]
    return "\n".join(out)


def tell(stage: str, seed: int, how: str) -> list[str]:
    """一局讲成几行。"""
    goal = main_goal(load_stage(stage))
    return lines(NarrativeEnv(stage, seed, "seeker").run(NoDirector() if how == "none" else OutcomeDirector(goal, 1 if how == "best" else -1)))


def lines(env: NarrativeEnv) -> list[str]:
    """连着重复的并成一行；达成、落空的提示会直接说出答案，不写。"""
    skip = ("goal_", "curtain", "time", "offer_passed", "sit", "steady", "talk_price")
    out: list[list[Any]] = []
    for e in env.host.loki.memory.chronicle:
        t = e.data.get("text")
        if t and not e.type.startswith(skip):
            old = next((x for x in out[-2:] if x[0] == t), None)
            if old:
                old[1] += 1
            else:
                out.append([t, 1])
    return [t + ("（一连几次）" if n > 1 else "") for t, n in out]


def pairs(stages: list[str], n: int = 20, seed0: int = 2000) -> tuple[str, dict[str, dict[str, Any]]]:
    """给人盲选的对照：同一局，一篇由 best 导演；另一篇一半是不插手，一半是插错手（worst）。左右各一半。返回（题面，答案）。"""
    r, text, key, todo, used = random.Random("pairs"), [], {}, [], set()
    for foe in ("none", "worst"):  # 先从题少的一池里取，免得后面凑不够
        pool = []
        for s in stages:
            for seed in range(seed0, seed0 + len(load_stage(s).openings)):
                a, b = tell(s, seed, foe), tell(s, seed, "best")
                if a != b and min(len(a), len(b)) >= 2:
                    pool.append((s, seed, foe, a, b))
        r.shuffle(pool)
        got = 0
        while got < n // 2:  # 各舞台轮着取；同一个舞台的同一种开局只出一次，不让人看重复的题
            left = [x for x in pool if x[:2] not in used]
            if not left:
                raise ValueError(f"凑不够 {n} 对不重复的")
            x = min(left, key=lambda x: sum(u[0] == x[0] for u in used))
            used.add(x[:2])
            todo.append(x)
            got += 1
    sides = [i % 2 == 0 for i in range(len(todo))]
    r.shuffle(sides)
    r.shuffle(todo)
    for i, ((s, seed, foe, a, b), flip) in enumerate(zip(todo, sides), 1):
        key[f"{i}"] = {"stage": s, "seed": seed, "A": "best" if flip else foe, "B": foe if flip else "best"}
        p = load_stage(s)
        text += [f"## {i}. {p.title}", "", p.premise, ""]
        for side, xs in zip("AB", (b, a) if flip else (a, b)):
            text += [f"**{side}**", "", *(f"{j}. {x}" for j, x in enumerate(xs, 1)), ""]
        text += ["我选：", ""]
    return "\n".join(text), key
