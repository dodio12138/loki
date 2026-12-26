"""冻结局面评测：同一批 observation，看策略选得离教师有多远。

教师是搜索代理，不是标准答案；这里的分数只说明“像不像教师”。N4 的 ranker 和语言模型也从这里进。
"""

from __future__ import annotations

from pathlib import Path
from statistics import mean
from typing import Any, Protocol

from loki.narrative.director import Candidate, Choice, NO_OP, Request
from loki.narrative.policies import NoDirector, RandomDirector, RuleDirector
from loki.training.audit import load


class Chooser(Protocol):
    name: str

    def choose(self, req: Request, env: Any = None) -> Choice: ...


def as_request(o: dict[str, Any]) -> Request:
    """只用 observation 还原请求；标签文件这里根本不打开。"""
    p, i = o["provenance"], o["input"]
    return Request(request_id=o["sample_id"], session=o["sample_id"], scope="frozen", tick=p["tick"], revision=p["revision"],
                   state_digest=p["snapshot"], reasons=i["reasons"], view=i["view"], budget=i["budget"],
                   candidates=[Candidate(beat="", **c) for c in i["candidates"]])


def score(path: str | Path, split: str, policies: list[Chooser] | None = None) -> list[dict[str, Any]]:
    d = Path(path)
    obs = [o for o in load(d, "observations") if o["split"] == split]
    lab = {x["sample_id"]: x for x in load(d, "labels")}
    rows = []
    for pol in policies or [NoDirector(), RandomDirector(), RuleDirector()]:
        fam: dict[str, list[dict[str, float]]] = {}
        for o in obs:
            lb = lab[o["sample_id"]]
            if not lb["best"]:
                continue
            verb = {c["id"]: c["verb"] for c in o["input"]["candidates"]}
            pick = pol.choose(as_request(o)).candidate_id
            ok = pick in lb["scores"] and lb["scores"][pick] is not None
            top = max(q for q in lb["scores"].values() if q is not None)
            prefs = [p for p in lb["pairs"] if p["kind"] == "prefer" and pick in (p["chosen"], p["rejected"])]
            must_act = all(verb[b] != NO_OP for b in lb["best"])
            fam.setdefault(o["family"], []).append({
                "legal": float(ok), "top1": float(pick in lb["best"]), "regret": top - lb["scores"][pick] if ok else top,
                "pair": mean(p["chosen"] == pick for p in prefs) if prefs else None,  # type: ignore[dict-item]
                "act_when_needed": float(verb.get(pick) != NO_OP) if must_act else None})  # type: ignore[dict-item]
        per = {f: {k: mean(v) if (v := [r[k] for r in x if r[k] is not None]) else None for k in x[0]} for f, x in fam.items()}
        # 先在家族内平均再跨家族平均：大家族不该淹没小家族
        rows.append({"policy": pol.name, "split": split, "n": sum(map(len, fam.values())), "families": len(per),
                     **{k: round(mean(v), 3) if (v := [p[k] for p in per.values() if p[k] is not None]) else None
                        for k in ("legal", "top1", "regret", "pair", "act_when_needed")}, "by_family": per})
    return rows


def table(rows: list[dict[str, Any]]) -> str:
    out = ["| 划分 | 策略 | 局面 | 家族 | 选中教师最优 | 平均遗憾 | 偏好一致 | 该出手时出手 |", "|---|---|---:|---:|---:|---:|---:|---:|"]
    out += [f"| {r['split']} | {r['policy']} | {r['n']} | {r['families']} | {r['top1']} | {r['regret']} | {r['pair']} | {r['act_when_needed']} |"
            for r in rows]
    return "\n".join(out)
