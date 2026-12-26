"""N4 第一步：训练和评测小 ranker。方案见 eval/narrative/n4_ranker_plan.json。

select   留一家族交叉验证选配置（只碰训练集）
final    按选定配置训练五个种子，保存
test     测试集一次性评测 + 消融
closed   放回真实环境，和基线逐局配对比较
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path
from statistics import mean
from typing import Any

import numpy as np

from loki.narrative.env import NarrativeEnv
from loki.narrative.metrics import measure
from loki.narrative.policies import POLICIES
from loki.training.audit import load
from loki.training.dataset import SPLITS
from loki.training.ranker import Config, Constant, Ensemble, Ranker, RankerDirector, build, evaluate, loso, names, replace

PLAN = Path("eval/narrative/n4_ranker_plan.json")
_DATA: dict[str, Any] = {}


def dataset(path: str, splits: tuple[str, ...], cfg: Config, rolls: bool = False) -> tuple[list[Any], list[str]]:
    """splits 之外的样本读进来就丢，不参与任何计算。"""
    key = (path, splits, cfg.cost_only, cfg.no_component)
    if key not in _DATA:
        d = Path(path)
        obs = [o for o in load(d, "observations") if o["split"] in splits]
        want = {o["sample_id"] for o in obs}
        labels = {x["sample_id"]: x for x in load(d, "labels") if x["sample_id"] in want}
        rs: dict[tuple[str, str], list[Any]] | None = None
        if rolls:
            rs = defaultdict(list)
            for r in load(d, "rollouts"):
                if r["sample_id"] in want:
                    rs[r["sample_id"], r["candidate"]].append(r)
        _DATA[key] = (build(obs, labels, cfg, rs), names(obs[0]["input"]))
    return _DATA[key]


def _cv(job: tuple[str, Config]) -> dict[str, Any]:
    path, cfg = job
    data, cols = dataset(path, ("train",), cfg)
    r = loso(data, cfg, cols)
    r["params"] = Ranker(cfg, cols).fit(data[:8]).params
    return r


def select(path: str, out: str, workers: int = 12) -> dict[str, Any]:
    g = json.loads(PLAN.read_text(encoding="utf-8"))["selection"]["grid"]
    grid = [Config(hidden=tuple(h), tau=t, pair=p, decay=d) for h, t, p, d in product(g["hidden"], g["tau"], g["pair"], g["decay"])]
    t0 = time.time()
    with ProcessPoolExecutor(workers) as ex:
        res = list(ex.map(_cv, [(path, c) for c in grid]))
    data, cols = dataset(path, ("train",), grid[0])
    none = evaluate(Constant(cols), data)
    low = min(r["regret"] for r in res)
    best = min((i for i, r in enumerate(res) if r["regret"] <= low + 0.001), key=lambda i: (res[i]["params"], res[i]["regret"]))
    rows = [{"hidden": c.hidden, "tau": c.tau, "pair": c.pair, "decay": c.decay, "params": r["params"],
             **{k: r[k] for k in ("regret", "top1", "pair", "act_when_needed", "stay_when_best", "act")} | {"pair_weight": c.pair}} for c, r in zip(grid, res)]
    rep = {"none": {k: v for k, v in none.items() if k != "by_family"}, "chosen": rows[best], "config": vars(grid[best]) | {},
           "grid": sorted(rows, key=lambda r: r["regret"]), "chosen_by_family": res[best]["by_family"], "none_by_family": none["by_family"],
           "seconds": round(time.time() - t0, 1)}
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / "select.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return rep


def chosen(out: str) -> Config:
    c = json.loads((Path(out) / "select.json").read_text(encoding="utf-8"))["config"]
    return Config(**{k: tuple(v) if isinstance(v, list) else v for k, v in c.items()})


def final(path: str, out: str) -> Ensemble:
    cfg = chosen(out)
    data, cols = dataset(path, ("train",), cfg)
    ms = [Ranker(replace(cfg, seed=s), cols).fit(data) for s in range(5)]
    for s, m in enumerate(ms):
        m.save(Path(out) / f"ranker_s{s}.json", data=path, samples=len(data))
    return Ensemble(ms)


def load_final(out: str) -> Ensemble:
    return Ensemble([Ranker.load(p) for p in sorted(Path(out).glob("ranker_s*.json"))])


def _boot(a: dict[str, Any], b: dict[str, Any], n: int = 2000) -> list[float]:
    """regret 相对下降的 95% 区间，按家族重采样。"""
    fams = sorted(a)
    r = np.random.default_rng(0)
    xs = []
    for _ in range(n):
        k = r.choice(len(fams), len(fams))
        x, y = (mean(d[fams[i]]["regret"] for i in k) for d in (a, b))
        xs.append(1 - x / y if y else 0.0)
    return [round(float(np.quantile(xs, q)), 3) for q in (0.025, 0.975)]


def _variant(job: tuple[str, str, Config]) -> tuple[str, dict[str, Any]]:
    path, name, cfg = job
    rolls = bool(cfg.no_component)
    data, cols = dataset(path, ("train",), cfg, rolls)
    # 训练标签可以变，考试标签永远是原来的
    exam, _ = dataset(path, ("test",), replace(cfg, no_component=()))
    return name, evaluate(Ensemble([Ranker(replace(cfg, seed=s), cols).fit(data) for s in range(3)]), exam)


def test(path: str, out: str, workers: int = 8) -> dict[str, Any]:
    from loki.training.frozen import score
    cfg, model = chosen(out), load_final(out)
    data, cols = dataset(path, ("test",), cfg)
    mine, none = evaluate(model, data), evaluate(Constant(cols), data)
    single = [evaluate(m, data) for m in model.models]
    rows = score(path, "test")
    rule = next(r for r in rows if r["policy"] == "rule")
    frozen = {r["policy"]: {k: r[k] for k in ("top1", "regret", "pair", "act_when_needed", "legal")} for r in
              [*rows, *score(path, "test", [RankerDirector(model)])]}
    val, _ = dataset(path, ("val",), cfg)
    variants = {"无 V": replace(cfg, drop=("V",)), "无 R": replace(cfg, drop=("R",)), "无 K": replace(cfg, drop=("K",)),
                "无 D": replace(cfg, drop=("D",)), "无机制标记": replace(cfg, drop=("mechanism",)),
                "标签去掉能动性 A": replace(cfg, no_component=("A",)), "去掉 cost_only": replace(cfg, cost_only=0.0)}
    with ProcessPoolExecutor(workers) as ex:
        abl = dict(ex.map(_variant, [(path, k, c) for k, c in variants.items()]))

    def slim(r: dict[str, Any]) -> dict[str, Any]:
        return {k: None if v is None else round(v, 4) if isinstance(v, float) else v for k, v in r.items() if k != "by_family"}

    rep = {"config": vars(cfg) | {}, "params_each": model.models[0].params, "test": {"ranker": slim(mine), "none": slim(none), "rule": slim(rule)},
           "single_seed_regret": [round(s["regret"], 4) for s in single], "frozen": frozen,
           "regret_drop": {"vs_none": round(1 - mine["regret"] / none["regret"], 3), "vs_none_ci95": _boot(mine["by_family"], none["by_family"]),
                           "vs_rule": round(1 - mine["regret"] / rule["regret"], 3), "vs_rule_ci95": _boot(mine["by_family"], rule["by_family"])},
           "by_family": {f: {"ranker": slim(mine["by_family"][f]), "none_regret": round(none["by_family"][f]["regret"], 4),
                             "rule_regret": round(rule["by_family"][f]["regret"], 4)} for f in mine["by_family"]},
           "val": {"ranker": slim(evaluate(model, val)), "none": slim(evaluate(Constant(cols), val))},
           "ablation": {k: slim(v) for k, v in abl.items()}}
    (Path(out) / "test.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return rep


# ---------------------------------------------------------------- 闭环


def _play(job: tuple[str, str, int, str, str]) -> dict[str, Any]:
    stage, pol, seed, player, out = job
    p = RankerDirector(load_final(out)) if pol == "ranker" else POLICIES[pol](seed) if pol == "random" else POLICIES[pol]()
    env = NarrativeEnv(stage, seed, player).run(p)
    m = measure(env)
    recs = env.director.records
    return {"stage": stage, "policy": pol, "seed": seed, "player": player, "Q": m["Q"],
            "components": {k: v["score"] for k, v in m["components"].items()}, "interventions": m["interventions"], "wasted": m["wasted"],
            "goals": mean(s == "satisfied" for s in env.host.outcome()["goals"].values()),
            "committed": sum(r.status == "committed" for r in recs), "records": len(recs), "fallback": sum(r.fallback for r in recs)}


def closed(out: str, workers: int = 12, stages: list[str] | None = None, name: str = "closed_loop") -> dict[str, Any]:
    plan = json.loads(PLAN.read_text(encoding="utf-8"))["closed_loop"]
    stages = stages or SPLITS["test"]
    jobs = [(s, p, seed, pl, out) for s in stages for p in plan["policies"] for seed in range(100, 110) for pl in plan["players"]]
    with ProcessPoolExecutor(workers) as ex:
        rows = list(ex.map(_play, jobs, chunksize=4))
    base = {(r["stage"], r["seed"], r["player"]): r for r in rows if r["policy"] == "none"}

    def val(r: dict[str, Any], k: str) -> float | None:
        return r[k] if k in r else r["components"].get(k)

    keys = ("goals", "F", "P", "C", "A", "I", "T", "M", "interventions", "wasted", "Q")
    rep: dict[str, Any] = {"games": len(jobs), "policies": {}}
    for p in plan["policies"]:
        mine = [r for r in rows if r["policy"] == p]
        lv, df, ci = {}, {}, {}
        for k in keys:
            per, dif = [], []
            for s in stages:
                x = [v for r in mine if r["stage"] == s and (v := val(r, k)) is not None]
                d = [v - b for r in mine if r["stage"] == s and (v := val(r, k)) is not None
                     and (b := val(base[r["stage"], r["seed"], r["player"]], k)) is not None]
                if x:
                    per.append(mean(x))
                if d:
                    dif.append(mean(d))
            lv[k] = round(mean(per), 3) if per else None
            df[k] = round(mean(dif), 3) if dif else None
            if dif:
                g = np.random.default_rng(0)
                b = [np.mean(g.choice(dif, len(dif))) for _ in range(2000)]
                ci[k] = [round(float(np.quantile(b, q)), 3) for q in (0.025, 0.975)]
        rep["policies"][p] = {"level": lv, "vs_none": df, "ci95": ci, "commit_rate": round(sum(r["committed"] for r in mine) / max(1, sum(r["records"] for r in mine)), 4),
                              "fallback": sum(r["fallback"] for r in mine),
                              "by_stage": {s: {k: round(mean(v), 3) for k in ("goals", "interventions", "Q") if (v := [val(r, k) for r in mine if r["stage"] == s and val(r, k) is not None])} for s in stages}}
    (Path(out) / f"{name}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return rep


if __name__ == "__main__":
    import sys
    fn, args = sys.argv[1], sys.argv[2:]
    r = {"select": select, "final": final, "test": test, "closed": closed}[fn](*args)
    print("ok" if fn == "final" else json.dumps(r, ensure_ascii=False)[:200])
