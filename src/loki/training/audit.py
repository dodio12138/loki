"""数据审计：解析、引用、划分、泄漏、分布、可重放。任何一项不过就返回非零。"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from loki.narrative.director import NO_OP
from loki.narrative.host import sha
from loki.training.dataset import SPLITS, one_run, render_prompt

SECRET = re.compile(r"truth\(|obs\(|claim\(|heard\(|decision\.vote|sway\(|concluded|favorite|\"Q\"|margin|chosen|rejected|"
                    r"score|label|teacher|salt|player_policy|seeker|wanderer|refuser|outcome")


def load(d: Path, name: str) -> list[dict[str, Any]]:
    return [json.loads(x) for x in (d / f"{name}.jsonl").read_text(encoding="utf-8").splitlines() if x]


def audit(path: str | Path, replay_n: int = 24, workers: int = 8) -> dict[str, Any]:
    d = Path(path)
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    obs, labels, rolls = load(d, "observations"), load(d, "labels"), load(d, "rollouts")
    und, gold, sft, pref, rej = (load(d, n) for n in ("understanding", "gold", "sft", "preferences", "rejected"))
    bad: list[str] = []
    by = {o["sample_id"]: o for o in obs}

    def need(ok: bool, msg: str) -> None:
        if not ok and len(bad) < 40:
            bad.append(msg)

    # 解析与引用
    need(len(by) == len(obs), "sample_id 重复")
    need({x["sample_id"] for x in labels} == set(by), "标签和观察对不上")
    for lb in labels:
        ids = {c["id"] for c in by[lb["sample_id"]]["input"]["candidates"]}
        need(set(lb["scores"]) == ids, f"{lb['sample_id']}：候选和得分对不上")
        need(sum(c["verb"] == NO_OP for c in by[lb["sample_id"]]["input"]["candidates"]) == 1, f"{lb['sample_id']}：NO_OP 数量不对")
        for p in lb["pairs"]:
            need({p["a"], p["b"]} <= ids and (p["kind"] != "prefer" or {p["chosen"], p["rejected"]} == {p["a"], p["b"]}), f"{lb['sample_id']}：偏好对引用有误")
    for o in obs:
        known = {e["id"] for e in o["input"]["view"]["events"]}
        for c in o["input"]["candidates"]:
            need(all(r in known or _older(r, known) for r in c["refs"]), f"{o['sample_id']}：依据 {c['refs']} 不存在")
    per = Counter((r["sample_id"], r["candidate"]) for r in rolls)
    want = len(man["teacher"]["players"]) * len(man["teacher"]["salts"])
    need(all(v == want for v in per.values()), "有候选的推演次数不齐")
    need(all(r["committed"] for r in rolls), "推演里有候选没有落地")
    need(all(not x["legal"] for x in rej), "非法反例里混进了合法动作")
    for g in gold:
        ids = {e["id"] for e in g["events"]}
        tick = {e["id"]: e["tick"] for e in g["events"]}
        need(all(c in ids and tick[c] <= e["tick"] for e in g["events"] for c in e["causes"]), f"{g['gold_id']}：因果引用有误")
        need(all(x["proof"] is None or x["proof"] in ids for x in g.get("goals", [])), f"{g['gold_id']}：目标证据有误")
    need(all(u["answer"] in u["input"]["options"] for u in und), "理解题答案不在选项里")

    # 划分
    fam_split = defaultdict(set)
    for rows in (obs, und, gold, sft, pref):
        for x in rows:
            fam_split[x["family"]].add(x["split"])
    need(all(len(v) == 1 for v in fam_split.values()), "同一家族跨了划分")
    sig = defaultdict(set)
    for f, s in man["structures"].items():
        sig[s].add(next(k for k, v in SPLITS.items() if f in v))
    need(all(len(v) == 1 for v in sig.values()), "同构的家族跨了划分")
    inputs = defaultdict(set)
    for o in obs:
        inputs[sha(_anonymous(o["input"]))].add(o["split"])
    need(all(len(v) == 1 for v in inputs.values()), "抹掉名字后有相同输入跨了划分")

    # 泄漏
    for o in obs:
        t = json.dumps(o["input"], ensure_ascii=False)
        m = SECRET.search(t)
        need(m is None, f"{o['sample_id']}：输入里出现 {m.group(0) if m else ''}")
    for x in sft:
        need(x["prompt"] == render_prompt(by[x["sample_id"]]["input"]) and not SECRET.search(x["prompt"]), f"{x['sample_id']}：提示词有泄漏")
    n = min(len(o["input"]["candidates"]) for o in obs)
    # 最优候选的展示位置应当和随机摆放一样：观察值与期望值比，允许 3.5 个标准差
    hit = expect = var = 0.0
    for lb in labels:
        ids = [c["id"] for c in by[lb["sample_id"]]["input"]["candidates"]]
        if not lb["best"] or not set(lb["best"]) <= set(ids):
            continue
        front = len(ids) // 2
        p_front = front / len(ids)
        hit += sum(ids.index(b) < front for b in lb["best"]) / len(lb["best"])
        expect += p_front
        var += p_front * (1 - p_front) / len(lb["best"])
    z = (hit - expect) / max(1e-9, var ** 0.5)
    need(abs(z) < 3.5, f"最优候选偏向某些位置：z={z:.2f}")

    # 可重放：抽样整局重跑，输入、得分和快照都要一致
    runs = sorted({(o["family"], o["provenance"]["seed"], o["provenance"]["player_policy"]) for o in obs})
    step = max(1, len(runs) // max(1, replay_n))
    checked = 0
    picked = [{"family": f, "seed": s, "player": p} for f, s, p in runs[::step][:replay_n]]
    lab = {x["sample_id"]: x for x in labels}
    with ProcessPoolExecutor(workers) as ex:
        reruns = list(ex.map(one_run, picked))
    for again in reruns:
        for o, lb in zip(again["obs"], again["labels"]):
            if o["sample_id"] in by:
                need(o == by[o["sample_id"]] and json.loads(json.dumps(lb)) == lab[o["sample_id"]], f"{o['sample_id']}：重跑结果不同")
                checked += 1

    verb = {o["sample_id"]: {c["id"]: c["verb"] for c in o["input"]["candidates"]} for o in obs}
    kinds = Counter(p["kind"] for lb in labels for p in lb["pairs"])
    best = Counter("no_op" if NO_OP in (vs := {verb[lb["sample_id"]].get(i, "?") for i in lb["best"]}) and len(vs) == 1 else
                   "tie_with_no_op" if NO_OP in vs else "act" if vs else "none" for lb in labels)
    outcomes = Counter(g["status"] for x in gold for g in x.get("goals", []))
    return {
        "ok": not bad, "problems": bad, "rows": {k: v["rows"] for k, v in man["files"].items()},
        "samples_by_split": dict(Counter(o["split"] for o in obs)),
        "samples_by_mechanism": dict(Counter(o["input"]["view"]["stage"]["mechanism"] for o in obs)),
        "samples_by_family": dict(sorted(Counter(o["family"] for o in obs).items())),
        "candidates_per_sample": round(sum(len(o["input"]["candidates"]) for o in obs) / len(obs), 2), "min_candidates": n,
        "pairs": dict(kinds), "best": dict(best),
        "preferences": {"total": sum(p["kind"] == "prefer" for p in pref), "cost_only": sum(p.get("cost_only", False) for p in pref),
                        "noop_chosen": sum(p.get("noop_side") == "chosen" for p in pref),
                        "noop_rejected": sum(p.get("noop_side") == "rejected" for p in pref),
                        "basis": dict(Counter(b for p in pref for b in p.get("basis", [])).most_common())},
        "verbs_best": dict(Counter(verb[lb["sample_id"]].get(i, "?") for lb in labels for i in lb["best"])),
        "understanding_tasks": dict(Counter(u["task"] for u in und)),
        "understanding_majority": {t: round(max(Counter(u["answer"] for u in und if u["task"] == t).values()) / sum(u["task"] == t for u in und), 2)
                                   for t in {u["task"] for u in und}},
        "goal_outcomes": dict(outcomes), "best_position_z": round(z, 2), "replayed_samples": checked,
        "duplicates_dropped": man["duplicates_dropped"], "faults": len(man["faults"]),
    }


def _older(ref: str, known: set[str]) -> bool:
    """依据可以早于视图里最近 16 条事件。"""
    return bool(known) and ref < max(known)


def _anonymous(x: Any) -> Any:
    """把名字替换成出现顺序编号，用来发现换皮重复。"""
    names: dict[str, str] = {}

    def walk(v: Any) -> Any:
        if isinstance(v, dict):
            return {k if k in KEEP else walk(k): walk(y) for k, y in sorted(v.items())}
        if isinstance(v, list):
            return [walk(y) for y in v]
        if isinstance(v, str):
            return names.setdefault(v, f"n{len(names)}")
        return v

    return walk(x)


KEEP = {"view", "projection", "candidates", "events", "V", "R", "K", "D", "state", "reasons", "budget", "stage"}
