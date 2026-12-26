"""只在训练集上诊断：信号学不学得到、差在模型还是差在故事家族太少。不碰验证集和测试集。"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path
from statistics import mean
from typing import Any

import numpy as np

from loki.training.features import _CAND0, VERBS
from loki.training.n4 import dataset
from loki.training.ranker import Config, Constant, Group, Ranker, evaluate

MODELS = {"线性": Config(hidden=(), tau=.05, pair=0.0, decay=.01), "线性+局面交叉": Config(hidden=(), tau=.05, pair=0.0, decay=.03),
          "网络16": Config(hidden=(16,), tau=.05, pair=0.0, decay=.001)}


def crossed(g: Group, cols: list[str]) -> Group:
    """局面 × 动词 的交叉特征：让线性模型也能学“什么时候该做哪种事”。"""
    n = len(cols) - len(_CAND0)
    st, verb = g.x[:, :n], g.x[:, [cols.index(f"verb.{v}") for v in VERBS]]
    return replace(g, x=np.concatenate([g.x, (st[:, :, None] * verb[:, None, :]).reshape(len(g.x), -1)], axis=1))


def _load(path: str, model: str) -> tuple[list[Group], list[str]]:
    d, cols = dataset(path, ("train",), MODELS[model])
    if model == "线性+局面交叉":
        n = len(cols) - len(_CAND0)
        return [crossed(g, cols) for g in d], cols + [f"{s}*{v}" for s in cols[:n] for v in VERBS]
    return d, cols


def _job(a: tuple[str, str, str, int, int]) -> dict[str, Any]:
    path, model, held, k, rep = a
    d, cols = _load(path, model)
    if held == "@seeds":  # 同样的家族、没见过的种子
        seeds = json.loads((Path(path) / "manifest.json").read_text())["seeds"]
        prov = {json.loads(x)["sample_id"]: json.loads(x)["provenance"]["seed"] for x in (Path(path) / "observations.jsonl").open(encoding="utf-8")}
        tr, te = [g for g in d if prov[g.sid] < seeds[1] - 4], [g for g in d if prov[g.sid] >= seeds[1] - 4]
        m = Ranker(MODELS[model], cols).fit(tr)
        return {"model": model, "held": held, "r": evaluate(m, te), "none": evaluate(Constant(cols), te)}
    others = sorted({g.family for g in d} - {held})
    pick = set(np.random.default_rng(100 * rep + k).choice(others, min(k, len(others)), replace=False))
    te = [g for g in d if g.family == held]
    m = Ranker(MODELS[model], cols).fit([g for g in d if g.family in pick])
    gaps = [(float(np.delete(s, g.noop).max() - s[g.noop]), float(g.q[int(np.argmax(np.where(np.arange(len(s)) == g.noop, -np.inf, np.where(np.isnan(g.q), -np.inf, s))))]),
             float(g.q[g.noop]), float(np.nanmax(g.q))) for g in te if (s := m.score(g.x)) is not None and not np.isnan(g.q[g.noop])]
    return {"model": model, "held": held, "k": k, "rep": rep, "r": evaluate(m, te), "none": evaluate(Constant(cols), te), "gaps": gaps}


def _gated(rows: list[dict[str, Any]], margins: list[float]) -> dict[str, float]:
    """只有把握超过门槛才出手。门槛用其他家族定，再用在被留出的家族上。"""
    def regret(r: dict[str, Any], m: float) -> float:
        return mean(top - (q if gap > m else q0) for gap, q, q0, top in r["gaps"])
    out = {}
    for r in rows:
        best = min(margins, key=lambda m: mean(regret(o, m) for o in rows if o is not r))
        out[r["held"]] = regret(r, best)
    return out


def main(path: str, out: str, workers: int = 12) -> None:
    fams = sorted({g.family for g in dataset(path, ("train",), Config())[0]})
    ks = [3, 6, 12, 18]
    jobs = [(path, m, "@seeds", 0, 0) for m in MODELS] + \
        [(path, m, f, k, r) for m in MODELS for f in fams for k in ks for r in range(1 if k == 18 else 3)]
    with ProcessPoolExecutor(workers) as ex:
        res = list(ex.map(_job, jobs))
    rep: dict[str, Any] = {"same_families_new_seeds": {}, "families_curve": {}, "gated": {}, "none": {}}
    for r in res:
        if r["held"] == "@seeds":
            rep["same_families_new_seeds"][r["model"]] = {k: round(r["r"][k], 4) for k in ("regret", "top1", "pair", "act_when_needed", "stay_when_best")}
            rep["none"]["same_families_new_seeds"] = round(r["none"]["regret"], 4)
    rows = [r for r in res if r["held"] != "@seeds"]
    rep["none"]["held_out_family"] = round(mean(r["none"]["regret"] for r in rows if r["k"] == 18 and r["model"] == "线性"), 4)
    for m in MODELS:
        rep["families_curve"][m] = {}
        for k in ks:
            x = [r for r in rows if r["model"] == m and r["k"] == k]
            rep["families_curve"][m][k] = {"regret": round(mean(r["r"]["regret"] for r in x), 4),
                                           "worse_than_none": round(mean(r["r"]["regret"] > r["none"]["regret"] + .001 for r in x), 2),
                                           "median_gain": round(float(np.median([r["none"]["regret"] - r["r"]["regret"] for r in x])), 4)}
        full = [r for r in rows if r["model"] == m and r["k"] == 18]
        g = _gated(full, [0.0, .25, .5, 1.0, 1.5, 2.0, 3.0])
        none = {r["held"]: r["none"]["regret"] for r in full}
        rep["gated"][m] = {"regret": round(mean(g.values()), 4), "worse_than_none": round(mean(g[f] > none[f] + .001 for f in g), 2),
                           "median_gain": round(float(np.median([none[f] - g[f] for f in g])), 4)}
    Path(out).write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
