"""导演基线。B0 不干预、B1 随机合法、B2 固定规则、B3 有限搜索。"""

from __future__ import annotations

from statistics import mean
from typing import TYPE_CHECKING, Any

from loki.narrative.director import Candidate, Choice, NO_OP, Request
from loki.narrative.host import rng
from loki.narrative.metrics import measure

if TYPE_CHECKING:  # pragma: no cover
    from loki.narrative.env import NarrativeEnv


def answer(req: Request, c: Candidate, code: str, note: str = "") -> Choice:
    return Choice(request_id=req.request_id, session=req.session, candidate_id=c.id, cites=c.refs[:3],
                  reason_code=code, note=note)


def noop(req: Request) -> Candidate:
    return next(c for c in req.candidates if c.verb == NO_OP)


class NoDirector:
    name, privileged = "none", False

    def choose(self, req: Request, env: "NarrativeEnv | None" = None) -> Choice:
        return answer(req, noop(req), "none")


class RandomDirector:
    name, privileged = "random", False

    def __init__(self, seed: int = 0):
        self.seed = seed

    def choose(self, req: Request, env: "NarrativeEnv | None" = None) -> Choice:
        return answer(req, rng(self.seed, req.state_digest, req.request_id).choice(req.candidates), "random")


class RuleDirector:
    """手写规则：只看授权视图。没有明确理由就不插手。"""

    name, privileged = "rule", False

    def choose(self, req: Request, env: "NarrativeEnv | None" = None) -> Choice:
        p, by = req.view["projection"], {}
        for c in req.candidates:
            by.setdefault(c.verb, []).append(c)
        left, k = p["left"], p["K"]
        horizon = req.view["stage"]["horizon"]
        stall = "stall" in req.reasons
        late = left <= horizon * 0.45

        def first(*verbs: str) -> Candidate | None:
            return next((by[v][0] for v in verbs if v in by), None)

        if k["alive"] and k["alive"] > 1 and k["initial"] > 1 and (late or stall):
            pick = first("floor", "invite") if late else None
            pick = pick or first("hint", "opportunity", "invite")
            if pick:
                return answer(req, pick, "clue_path", "时间不多而线索还没收拢" if late else "调查停滞")
        overdue = [d for d in p["D"] if d["overdue"]]
        if overdue:
            ents = {e for d in overdue for e in d["entities"]}
            for v in ("invite", "recall", "hint"):
                pick = next((c for c in by.get(v, []) if ents & set(c.args.values())), None)
                if pick:
                    return answer(req, pick, "payoff_due", "有一笔旧账到期还没下文")
        blocked = [r for r in p["R"] if r["together"] is None]
        if blocked and (pick := first("opportunity")):
            return answer(req, pick, "unblock", "有目标眼下走不通")
        if stall and (pick := first("opportunity", "hint")):
            return answer(req, pick, "stall", "有一阵没有新事")
        return answer(req, noop(req), "let_it_play")


TEACHER_PLAYERS = ("seeker", "wanderer", "refuser")
MARGIN = 0.05


def rollout_values(env: "NarrativeEnv", req: Request, *, horizon: int = 8, salts: tuple[int, ...] = (101, 102),
                   players: tuple[str, ...] | None = None, keep: bool = False) -> dict[str, dict[str, Any]]:
    """同一快照下逐个候选推演。各候选用同一组 (玩家策略, 噪声编号)，可以成对比较。

    教师不知道真实玩家是哪种，所以对几种策略平均；噪声编号与真实那局不同，不会偷看实际未来。
    候选提交之后导演不再出手，评的是这一步本身的作用。
    """
    players = players or TEACHER_PLAYERS
    t0 = env.host.tick
    out: dict[str, dict[str, Any]] = {}
    for c in req.candidates:
        runs = []
        for pl in players:
            for s in salts:
                b = env.fork(f"{c.id}/{pl}/{s}", player=pl, salt=s)
                b.director.open = {req.request_id: req.model_copy(update={"scope": b.host.label,
                                                                         "revision": b.host.revision,
                                                                         "state_digest": b.host.digest()})}
                rec = b.submit(answer(req, c, "rollout"), "teacher")
                while not b.done and b.host.tick < t0 + horizon:
                    b.tick()
                m = measure(b, since=t0)
                run = {"player": pl, "salt": s, "Q": m["Q"], "committed": rec.status == "committed",
                       "components": {k: v["score"] for k, v in m["components"].items()},
                       "interventions": m["interventions"], "wasted": m["wasted"], "end_tick": b.host.tick,
                       "censored": not b.done, "outcome": b.host.outcome(), "digest": b.digest()}
                if keep:
                    run["events"] = [e.model_dump() for e in b.host.loki.memory.chronicle
                                     if e.tick > t0 or e.by_loki and e.tick == t0]
                runs.append(run)
        qs = [r["Q"] for r in runs if r["Q"] is not None]
        out[c.id] = {"Q": round(mean(qs), 4) if qs else None, "runs": runs}
    return out


class SearchDirector:
    """有限搜索：真的在分支里试一遍再选。用到宿主快照，是教师和上界参考，不是可上线的策略。"""

    name, privileged = "search", True

    def __init__(self, horizon: int = 8, salts: tuple[int, ...] = (101, 102), margin: float = 0.02):
        self.horizon, self.salts, self.margin = horizon, salts, margin

    def choose(self, req: Request, env: "NarrativeEnv | None" = None) -> Choice:
        assert env is not None
        vals = rollout_values(env, req, horizon=self.horizon, salts=self.salts)
        stay = noop(req)
        q0 = vals[stay.id]["Q"]
        ranked = sorted((c for c in req.candidates if vals[c.id]["Q"] is not None),
                        key=lambda c: (-vals[c.id]["Q"], c.key))
        best = ranked[0] if ranked else stay
        if best.verb != NO_OP and q0 is not None and vals[best.id]["Q"] - q0 < self.margin:
            best = stay  # 没有明显好处就不插手
        return answer(req, best, "search", f"推演差值 {round((vals[best.id]['Q'] or 0) - (q0 or 0), 3)}")


POLICIES = {"none": NoDirector, "random": RandomDirector, "rule": RuleDirector, "search": SearchDirector}
