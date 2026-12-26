"""导出人工审核小样：把局面、候选和教师判断排成人能读的样子。

先看局面和候选、自己选，再看文末的教师答案。
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from loki.narrative.host import sha
from loki.narrative.stage import load_stage
from loki.training.audit import load


def pick(obs: list[dict[str, Any]], labels: dict[str, Any], n: int) -> list[dict[str, Any]]:
    """每个训练家族轮流出一题，“该介入 / 不该介入 / 差不多”各占约三分之一。"""
    def kind(o: dict[str, Any]) -> str:
        v = {c["id"]: c["verb"] for c in o["input"]["candidates"]}
        b = {v[i] == "no_op" for i in labels[o["sample_id"]]["best"]}
        return "tie" if len(b) != 1 else "stay" if True in b else "act"

    pool: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for o in obs:
        if o["split"] == "train" and not o["family"].startswith("fog:"):
            pool[kind(o), o["family"]].append(o)
    out, used = [], defaultdict(int)
    for i in range(n):
        k = ("act", "stay", "tie")[i % 3]
        fams = sorted((f for (kk, f), v in pool.items() if kk == k and v), key=lambda f: (used[f], sha([k, f])))
        if fams:
            used[fams[0]] += 1
            v = pool[k, fams[0]]
            out.append(v.pop(int(sha([i, fams[0]]), 16) % len(v)))
    return out


def write(path: str | Path, out: str | Path, n: int = 24) -> int:
    d = Path(path)
    obs, labels = load(d, "observations"), {x["sample_id"]: x for x in load(d, "labels")}
    gold = {(g["family"], g["provenance"]["seed"], g["provenance"]["player_policy"]): g for g in load(d, "gold")}
    rows = pick(obs, labels, n)
    a = ["# 人工审核小样", "", f"{len(rows)} 个局面，全部来自训练集。先看局面，自己选一个（或写“差不多”“信息不够”），再对照文末的教师判断。",
         "教师是有限搜索加代理指标，**不是标准答案**；你的判断和它不同，正是我们想知道的。", ""]
    b = ["", "---", "", "# 教师判断", ""]
    for i, o in enumerate(rows, 1):
        p, lb = o["provenance"], labels[o["sample_id"]]
        pack = load_stage(o["family"])
        g = gold[o["family"], p["seed"], p["player_policy"]]
        a += [f"## {i}. {pack.title}（第 {p['tick']} / {pack.horizon} 刻）", "", f"> {pack.premise}", "", "刚发生的事："]
        # 只列决策输入里真的有的事：同一刻里导演后来做的不能算进来
        seen = {e["id"] for e in o["input"]["view"]["events"]}
        a += [f"- t{e['tick']} {e['text']}" for e in g["events"] if e["id"] in seen and e["text"] and e["type"] != "move"][-8:] or ["- （还没有）"]
        a += ["", "导演可以："]
        a += [f"- **{c['id']}** {c['text']}" for c in o["input"]["candidates"]]
        a += ["", "我选：____　理由：____", ""]
        text = {c["id"]: c["text"] for c in o["input"]["candidates"]}
        prefer = sorted((x for x in lb["pairs"] if x["kind"] == "prefer"), key=lambda x: -x["margin"])[:2]
        b += [f"**{i}.** 最优：{'、'.join(f'{x} {text[x]}' for x in lb['best']) or '判断不了'}。"
              + "；".join(f"{x['chosen']} 胜 {x['rejected']}（差 {x['margin']}，因为 {'/'.join(x['basis'])}）" for x in prefer), ""]
    Path(out).write_text("\n".join(a + b) + "\n", encoding="utf-8")
    return len(rows)
