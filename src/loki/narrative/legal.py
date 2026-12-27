"""故事讲得通吗：不看好坏，只查一局里有没有不合法的地方。

    python -m loki.narrative.legal --seeds 5

    报错      引擎自己记下的错误
    没讲完    时间到了，主目标还悬着
    没下文    导演触发的机会，之后没有任何人、任何事因它而起
    不该知道  人物照着一件事行动，可那件事发生时他不在场，也不在那个地方看得见结果
    隔空      对着一个不在同一处的人做事

前两种和后两种是硬伤；没下文不算错，只说明导演白忙了一次。只读编年史和事实来源，不改世界，也不替导演做决定。
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from typing import Any, NamedTuple

from loki.narrative.env import NarrativeEnv
from loki.narrative.policies import NoDirector, RandomDirector, RuleDirector
from loki.narrative.room import main_goal
from loki.narrative.stage import Ref, list_stages, load_stage

HARD = ("报错", "没讲完", "不该知道", "隔空")
FAR_OK = {"invite", "promise", "vote", "resolve", "open"}  # 不必当面


class Issue(NamedTuple):
    kind: str
    tick: int
    who: str
    what: str
    why: str


def _reads(host: Any, action: str) -> set[str]:
    """这个动作的条件里读了哪些谓词。"""
    out: set[str] = set()
    for a in host.st.actions:
        if a.spec.id == action:
            for e in [*a.when, *(x for c in a.cases for x in c.when)]:
                out.add(e.pred)
                if isinstance(e.value, Ref):
                    out.add(e.value.pred)
    return out - {"at"}


def check(env: NarrativeEnv) -> list[Issue]:
    h = env.host
    log = h.loki.memory.chronicle
    by = {e.id: e for e in log}
    out = [Issue("报错", h.tick, "", f, "") for f in h.faults]
    goal = main_goal(h.pack)
    if h.goal_status[goal] == "open":
        out.append(Issue("没讲完", h.tick, "", goal, h.ended or "时间到"))
    used = {c for e in log for c in e.causes}
    for e in log:
        if e.by_loki and e.type.startswith("opportunity") and e.id not in used and e.tick < h.horizon - 1:
            out.append(Issue("没下文", e.tick, "导演", str(e.data.get("text")), ""))
        act = e.data.get("action")
        if not act or not e.actor:
            continue
        if e.actor != "player":
            preds = _reads(h, act)
            for c in e.causes:
                src = by.get(c)
                if src is None or e.actor in src.witnesses or src.actor == e.actor:
                    continue
                facts = sorted({k[0] for k, _ in h.scope.events[c].writes if k[0] in preds and k[0] not in h.pack.visible
                                and (k[0] == "decision.vote" or not k[0].startswith(("decision.", "group.")))  # 开会、表决结果，规矩上要通知到人
                                and not (set(k[1]) & set(e.witnesses))}) if c in h.scope.events else []  # 说的是眼前这个人，看得出来
                if facts and src.location != e.location:
                    out.append(Issue("不该知道", e.tick, e.actor, act, f"{'、'.join(facts)} ← {src.type}@{src.location}"))
        n = e.data.get("args", {}).get("n")
        if n and n in h.pack.actors and act not in FAR_OK and n not in e.witnesses:
            out.append(Issue("隔空", e.tick, e.actor, act, n))
    return out


def play(job: tuple[str, int, str, str]) -> dict[str, Any]:
    stage, seed, player, how = job
    pol: Any = {"none": NoDirector, "rule": RuleDirector, "random": lambda: RandomDirector(seed)}[how]()
    env = NarrativeEnv(stage, seed, player).run(pol)
    return {"stage": stage, "seed": seed, "player": player, "how": how, "ended": env.host.ended or "时间到", "acts": sum(e.by_loki for e in env.host.loki.memory.chronicle),
            "issues": [i._asdict() for i in check(env)]}


def run(stages: list[str], seeds: int = 5, seed0: int = 0, workers: int = 4) -> list[dict[str, Any]]:
    jobs = [(s, x, p, how) for s in stages for x in range(seed0, seed0 + seeds) for p in ("seeker", "wanderer") for how in ("none", "rule", "random")]
    with ProcessPoolExecutor(workers) as ex:
        return list(ex.map(play, jobs, chunksize=8))


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--seeds", type=int, default=5)
    a.add_argument("--seed0", type=int, default=0)
    a.add_argument("--out")
    q = a.parse_args()
    rows = run([*list_stages(), *list_stages(exam=True), *list_stages(drama=True)], q.seeds, q.seed0)
    print(f"{len(rows)} 局，没有硬伤的 {sum(not any(i['kind'] in HARD for i in r['issues']) for r in rows)}")
    games, stages = defaultdict(int), defaultdict(set)
    for r in rows:
        for k in {i["kind"] for i in r["issues"]}:
            games[k] += 1
            stages[k].add(r["stage"])
    for k in sorted(games, key=lambda k: -games[k]):
        print(f"  {k}  {games[k]} 局，{len(stages[k])} 个舞台")
        for (s, w, y), n in Counter((r["stage"], i["what"], i["why"]) for r in rows for i in r["issues"] if i["kind"] == k).most_common(14):
            print(f"      {n:4d}  {s}  {w}  {y}")
    if q.out:
        with open(q.out, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)


if __name__ == "__main__":
    main()
