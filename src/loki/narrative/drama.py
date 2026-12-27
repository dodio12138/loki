"""第二把尺子：不看成败，看弯和冲突。定义和标准见 docs/narrative/exam.md。

    python -m loki.narrative.drama --seeds 5 --seed0 300

    弯    好消息和坏消息来回换了几次
    冲突  有几种人和人当面撞上的事
    戏    弯 + 冲突

每种事件是好是坏，写在 packs/narrative/drama/_marks.json，同一种事只算第一次。
"""

from __future__ import annotations

import argparse
import json
import random
from concurrent.futures import ProcessPoolExecutor
from statistics import mean
from typing import Any

from loki.narrative.director import NO_OP
from loki.narrative.env import NarrativeEnv
from loki.narrative.policies import TEACHER_PLAYERS, NoDirector, RandomDirector
from loki.narrative.room import OutcomeDirector, interval, main_goal, reached
from loki.narrative.stage import PACKS_DIR, list_stages, load_stage

MARKS: dict[str, dict[str, list[str]]] = json.loads((PACKS_DIR / "drama" / "_marks.json").read_text(encoding="utf-8"))
HOWS = ("none", "random", "best", "drama")


def shape(stage: str, types: list[str]) -> tuple[int, int]:
    """（弯，冲突）"""
    m, seen, signs = MARKS[stage], set(), []
    for t in types:
        if t not in seen:
            seen.add(t)
            if t in m["up"] or t in m["down"]:
                signs.append(t in m["up"])
    return sum(a != b for a, b in zip(signs, signs[1:])), len(seen & set(m["clash"]))


def of(env: NarrativeEnv) -> tuple[int, int]:
    return shape(env.host.stage_id, [e.type for e in env.host.loki.memory.chronicle])


def score(env: NarrativeEnv) -> float:
    return float(sum(of(env)))


QUIET = ("goal_", "curtain", "time", "offer_passed", "sit", "steady", "beat", "wait_cough", "stalled")


def lines(env: NarrativeEnv) -> list[str]:
    """讲成几行。同一句话，中间没出好事坏事就不重复讲，免得“埋头修泵”刷屏。"""
    m = MARKS[env.host.stage_id]
    out: list[str] = []
    told: dict[str, int] = {}
    turn = 0
    for e in env.host.loki.memory.chronicle:
        t = e.data.get("text")
        if not t or e.type.startswith(QUIET):
            continue
        if e.type in m["up"] or e.type in m["down"]:
            turn += 1
        elif told.get(t) == turn:
            continue
        told[t] = turn
        out.append(t)
    return out


def director(stage: str, seed: int, how: str) -> Any:
    return {"none": NoDirector, "random": lambda: RandomDirector(seed), "drama": lambda: OutcomeDirector(score),
            "best": lambda: OutcomeDirector(main_goal(load_stage(stage)))}[how]()


def play(job: tuple[str, int, str, str]) -> dict[str, Any]:
    stage, seed, player, how = job
    env = NarrativeEnv(stage, seed, player).run(director(stage, seed, how))
    bends, clash = of(env)
    return {"stage": stage, "seed": seed, "player": player, "how": how, "opening": getattr(env.host, "opening", ""), "bends": bends, "clash": clash, "ok": reached(env, main_goal(load_stage(stage))),
            "acts": [f"{r.args.get('id') or r.verb}@{r.tick}" for r in env.director.records if r.status == "committed" and r.verb != NO_OP],
            "lines": lines(env), "faults": list(env.host.faults)}


def run(stages: list[str], seeds: int, seed0: int, workers: int = 4) -> list[dict[str, Any]]:
    jobs = [(s, x, p, h) for s in stages for x in range(seed0, seed0 + seeds) for p in TEACHER_PLAYERS for h in HOWS]
    with ProcessPoolExecutor(workers) as ex:
        return list(ex.map(play, jobs))


def summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for s in dict.fromkeys(r["stage"] for r in rows):
        by = {h: [r for r in rows if r["stage"] == s and r["how"] == h] for h in HOWS}
        t = {h: {k: round(mean(r[k] for r in x), 2) for k in ("bends", "clash", "ok")} for h, x in by.items()}
        gain = [a["bends"] + a["clash"] - b["bends"] - b["clash"] for a, b in zip(by["drama"], by["none"])]
        d = t["drama"]
        bad = [why for ok, why in [(d["bends"] >= 2, f"只弯 {d['bends']} 次"), (d["clash"] >= 1, f"只有 {d['clash']} 场冲突"),
                                   (mean(gain) >= 1.5, f"只比不插手多 {mean(gain):.2f}"), (0 < d["ok"] < 1, f"结局只有一种（达成 {d['ok']}）")] if not ok]
        out.append({"stage": s, "n": len(gain), "table": t, "gain": round(mean(gain), 2), "ci90": interval([float(g) for g in gain]), "problems": bad,
                    "faults": sorted({f for x in by.values() for r in x for f in r["faults"]})[:2]})
    return out


def pairs(rows: list[dict[str, Any]], each: int = 6, gap: int = 3) -> tuple[str, dict[str, dict[str, Any]]]:
    """考尺子的盲选题：同舞台、同开局、同结局、长短最多差一行，只有“戏”差得多。返回（题面，答案）。"""
    rnd, todo = random.Random("drama-pairs"), []
    for s in dict.fromkeys(r["stage"] for r in rows):
        mine = list({tuple(r["lines"]): r for r in rows if r["stage"] == s}.values())
        pool = [(hi, lo) for hi in mine for lo in mine if hi["opening"] == lo["opening"] and hi["ok"] == lo["ok"]
                and abs(len(hi["lines"]) - len(lo["lines"])) <= 1 and sum(shape_of(hi)) - sum(shape_of(lo)) >= gap]
        rnd.shuffle(pool)
        got: list[tuple[dict[str, Any], dict[str, Any]]] = []

        def cost(p: tuple[dict[str, Any], dict[str, Any]]) -> tuple[bool, int, float]:
            near = [len(set(x["lines"]) & set(y["lines"])) / len(set(x["lines"]) | set(y["lines"])) for q in got for x in p for y in q]
            worst = max(near, default=0)
            return worst > .7, sum(q[0]["opening"] == p[0]["opening"] for q in got), worst  # 先避开和前面太像的，再让开局轮着来
        while len(got) < each:
            left = [p for p in pool if all(x is not y for q in got for x in p for y in q)]
            if not left:
                raise ValueError(f"{s} 凑不够 {each} 对")
            got.append(min(left, key=cost))
        todo += got
    sides = [i % 2 == 0 for i in range(len(todo))]
    rnd.shuffle(sides)
    rnd.shuffle(todo)
    text, key = [], {}
    for i, ((hi, lo), flip) in enumerate(zip(todo, sides), 1):
        a, b = (hi, lo) if flip else (lo, hi)
        key[f"{i}"] = {"stage": hi["stage"], "opening": hi["opening"], "ok": hi["ok"], "high": "A" if flip else "B",
                       **{k: {"seed": r["seed"], "bends": r["bends"], "clash": r["clash"], "lines": len(r["lines"])} for k, r in (("A", a), ("B", b))}}
        p = load_stage(hi["stage"])
        text += [f"## {i}. {p.title}", "", p.premise, ""]
        for side, r in (("A", a), ("B", b)):
            text += [f"**{side}**", "", *(f"{j}. {x}" for j, x in enumerate(r["lines"], 1)), ""]
        text += ["我选：", ""]
    return "\n".join(text), key


def shape_of(r: dict[str, Any]) -> tuple[int, int]:
    return r["bends"], r["clash"]


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--seeds", type=int, default=5)
    a.add_argument("--seed0", type=int, default=300)
    a.add_argument("--out")
    q = a.parse_args()
    rows = run(list_stages(drama=True), q.seeds, q.seed0)
    got = summary(rows)
    for r in got:
        print("✗ " + "；".join(r["problems"]) if r["problems"] else "✓", json.dumps(r, ensure_ascii=False))
    if q.out:
        with open(q.out, "w", encoding="utf-8") as f:
            json.dump({"seed0": q.seed0, "seeds": q.seeds, "summary": got, "rows": rows}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
