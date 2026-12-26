"""小 ranker：给每个候选打一个分，选最高的。numpy 实现，CPU 几秒训完。

学的是教师在同一局面里的相对判断：软目标（按得分）+ 成对偏好（按把握加权）。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

from loki.narrative.director import Choice, NO_OP, Request
from loki.narrative.metrics import INTERVENTION_COST, PROFILES, WASTE_COST
from loki.training.features import FEATURES_VERSION, GROUPS, featurize, names


@dataclass(frozen=True)
class Config:
    hidden: tuple[int, ...] = (32,)  # 空 = 线性
    tau: float = 0.05  # 软目标的温度
    pair: float = 1.0  # 成对损失的权重
    cost_only: float = 0.5  # 只差在介入成本上的偏好对降权
    decay: float = 1e-3
    lr: float = 3e-3
    epochs: int = 40
    batch: int = 64
    seed: int = 0
    drop: tuple[str, ...] = ()  # 去掉哪些特征组（消融）
    no_component: tuple[str, ...] = ()  # 标签里去掉哪些指标分量（消融）


@dataclass
class Group:
    """一个局面：候选特征 + 教师得分 + 偏好对。"""

    sid: str
    family: str
    split: str
    ids: list[str]
    x: np.ndarray
    q: np.ndarray  # 没有得分的为 nan
    pairs: list[tuple[int, int, float]] = field(default_factory=list)  # (赢, 输, 权重)
    noop: int = 0


def build(obs: list[dict[str, Any]], labels: dict[str, Any], cfg: Config, rolls: dict[tuple[str, str], list[Any]] | None = None) -> list[Group]:
    out = []
    for o in obs:
        lb = labels[o["sample_id"]]
        ids, rows = featurize(o["input"])
        scores, pairs = lb["scores"], lb["pairs"]
        if cfg.no_component:
            assert rolls is not None
            scores, pairs = rescore(o, lb, cfg.no_component, rolls)
        q = np.array([np.nan if scores[i] is None else scores[i] for i in ids], dtype=float)
        if np.isnan(q).all():
            continue
        at = {i: n for n, i in enumerate(ids)}
        ps = [(at[p["chosen"]], at[p["rejected"]], p["agree"] * (cfg.cost_only if p["cost_only"] else 1.0))
              for p in pairs if p["kind"] == "prefer"]
        out.append(Group(o["sample_id"], o["family"], o["split"], ids, np.array(rows), q, ps,
                         next(n for n, c in enumerate(o["input"]["candidates"]) if c["verb"] == NO_OP)))
    return out


def rescore(o: dict[str, Any], lb: dict[str, Any], drop: tuple[str, ...], rolls: dict[tuple[str, str], list[Any]]) -> tuple[dict[str, Any], list[Any]]:
    """去掉某些指标分量后重算教师得分和偏好对。规则和 dataset.py 一样，只是权重里少了这几项。"""
    from loki.training.dataset import _pair
    mech = o["input"]["view"]["stage"]["mechanism"]
    w = {k: v for k, v in PROFILES[mech]["w"].items() if k not in drop}
    vals = {}
    for i in lb["scores"]:
        runs = []
        for r in rolls[o["sample_id"], i]:
            ok = {k: r["components"][k] for k in w if r["components"].get(k) is not None}
            q = sum(w[k] * s for k, s in ok.items()) / sum(w[k] for k in ok) if ok else None
            q = None if q is None else q - INTERVENTION_COST * r["interventions"] - WASTE_COST * r["wasted"]
            runs.append({**r, "Q": q})
        vals[i] = {"runs": runs}
    scores = {i: float(np.mean(qs)) if (qs := [r["Q"] for r in v["runs"] if r["Q"] is not None]) else None for i, v in vals.items()}
    ids = list(scores)
    return scores, [_pair(a, b, vals, mech) for n, a in enumerate(ids) for b in ids[n + 1:]]


class Ranker:
    def __init__(self, cfg: Config, cols: list[str]):
        self.cfg, self.cols = cfg, cols
        gone = tuple(p for g in cfg.drop for p in GROUPS[g])
        self.keep = np.array([not c.startswith(gone) if gone else True for c in cols])
        self.w: list[np.ndarray] = []
        self.b: list[np.ndarray] = []
        self.mu = self.sd = np.zeros(0)
        self.history: list[float] = []

    @property
    def params(self) -> int:
        return int(sum(w.size + b.size for w, b in zip(self.w, self.b)))

    # ------------------------------------------------------------ 前向与梯度
    def _norm(self, x: np.ndarray) -> np.ndarray:
        return (x[:, self.keep] - self.mu) / self.sd

    def _forward(self, x: np.ndarray) -> tuple[np.ndarray, list[np.ndarray]]:
        hs = [x]
        for i, (w, b) in enumerate(zip(self.w, self.b)):
            z = hs[-1] @ w + b
            hs.append(np.maximum(z, 0) if i < len(self.w) - 1 else z)
        return hs[-1][:, 0], hs

    def score(self, x: np.ndarray) -> np.ndarray:
        return self._forward(self._norm(np.atleast_2d(x)))[0]

    @staticmethod
    def loss(s: np.ndarray, g: Group, cfg: Config) -> tuple[float, np.ndarray]:
        """一个局面的损失和对得分的梯度。"""
        ok = ~np.isnan(g.q)
        d = np.zeros_like(s)
        z = s[ok] - s[ok].max()
        p = np.exp(z) / np.exp(z).sum()
        t = np.exp((g.q[ok] - g.q[ok].max()) / cfg.tau)
        t /= t.sum()
        total = float(-(t * np.log(p + 1e-12)).sum())
        d[ok] = p - t
        if g.pairs and cfg.pair:
            n = sum(w for _, _, w in g.pairs)
            for a, b, w in g.pairs:
                m = s[a] - s[b]
                total += cfg.pair * w / n * float(np.logaddexp(0, -m))
                k = -cfg.pair * w / n / (1 + np.exp(np.clip(m, -50, 50)))
                d[a] += k
                d[b] -= k
        return total, d

    # ------------------------------------------------------------ 训练
    def fit(self, data: list[Group]) -> "Ranker":
        cfg = self.cfg
        r = np.random.default_rng(cfg.seed)
        allx = np.concatenate([g.x for g in data])[:, self.keep]
        self.mu, self.sd = allx.mean(0), allx.std(0)
        self.sd[self.sd < 1e-6] = 1.0
        sizes = [int(self.keep.sum()), *cfg.hidden, 1]
        self.w = [r.normal(0, np.sqrt(2 / a), (a, b)) if i < len(sizes) - 2 else np.zeros((a, b))
                  for i, (a, b) in enumerate(zip(sizes, sizes[1:]))]
        self.b = [np.zeros(b) for b in sizes[1:]]
        # 补齐成 (局面, 候选, 特征)，一批一起算；和逐局面的 loss() 等价（有测试核对）
        c = max(len(g.ids) for g in data)
        X, T = np.zeros((len(data), c, sizes[0])), np.zeros((len(data), c))
        ok, W = np.zeros((len(data), c), bool), np.zeros((len(data), c, c))
        for i, g in enumerate(data):
            n = len(g.ids)
            X[i, :n] = self._norm(g.x)
            ok[i, :n] = ~np.isnan(g.q)
            q = np.where(ok[i, :n], g.q, -np.inf)
            t = np.exp((q - np.nanmax(g.q)) / cfg.tau)
            T[i, :n] = t / t.sum()
            total = sum(w for _, _, w in g.pairs)
            for a, b, w in g.pairs:
                if total and cfg.pair:
                    W[i, a, b] += cfg.pair * w / total
        # 每个家族总权重相同：样本多的家族不该说了算
        count: dict[str, int] = {}
        for g in data:
            count[g.family] = count.get(g.family, 0) + 1
        wt = np.array([len(data) / len(count) / count[g.family] for g in data])
        ps = self.w + self.b
        m, v, step = [np.zeros_like(p) for p in ps], [np.zeros_like(p) for p in ps], 0
        for ep in range(cfg.epochs):
            order, run = r.permutation(len(data)), 0.0
            lr = cfg.lr * (0.5 + 0.5 * np.cos(np.pi * ep / cfg.epochs))
            for at in range(0, len(order), cfg.batch):
                pick = order[at:at + cfg.batch]
                s, hs = self._forward(X[pick].reshape(-1, sizes[0]))
                s, mask, w = s.reshape(len(pick), c), ok[pick], W[pick]
                z = np.where(mask, s, -np.inf)
                z -= z.max(1, keepdims=True)
                p = np.exp(z)
                p /= p.sum(1, keepdims=True)
                gap = s[:, :, None] - s[:, None, :]
                k = w / (1 + np.exp(np.clip(gap, -50, 50)))
                d = np.where(mask, p - T[pick], 0.0) - k.sum(2) + k.sum(1)
                run += float((wt[pick] * (-(T[pick] * np.log(p + 1e-12)).sum(1) + (w * np.logaddexp(0, -gap)).sum((1, 2)))).sum())
                d2 = (d * wt[pick][:, None] / len(pick)).reshape(-1, 1)
                gw, gb = [], []
                for i in range(len(self.w) - 1, -1, -1):
                    gw.insert(0, hs[i].T @ d2 + cfg.decay * self.w[i])
                    gb.insert(0, d2.sum(0))
                    if i:
                        d2 = (d2 @ self.w[i].T) * (hs[i] > 0)
                step += 1
                for par, gr, a, b in zip(ps, gw + gb, m, v):
                    a += 0.1 * (gr - a)
                    b += 0.001 * (gr * gr - b)
                    par -= lr * (a / (1 - 0.9 ** step)) / (np.sqrt(b / (1 - 0.999 ** step)) + 1e-8)
            self.history.append(run / len(data))
        return self

    # ------------------------------------------------------------ 存取
    def save(self, path: str | Path, **extra: Any) -> None:
        d = {"kind": "ranker", "features": FEATURES_VERSION, "config": asdict(self.cfg), "cols": self.cols, "params": self.params,
             "mu": self.mu.tolist(), "sd": self.sd.tolist(), "w": [w.tolist() for w in self.w], "b": [b.tolist() for b in self.b], **extra}
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "Ranker":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        if d["features"] != FEATURES_VERSION:
            raise ValueError(f"模型用的是 {d['features']}，当前是 {FEATURES_VERSION}")
        cfg = Config(**{k: tuple(v) if isinstance(v, list) else v for k, v in d["config"].items()})
        m = cls(cfg, d["cols"])
        m.mu, m.sd = np.array(d["mu"]), np.array(d["sd"])
        m.w, m.b = [np.array(w) for w in d["w"]], [np.array(b) for b in d["b"]]
        return m


class Ensemble:
    """几个种子的平均。"""

    def __init__(self, models: list[Ranker]):
        self.models, self.cols, self.params = models, models[0].cols, sum(m.params for m in models)

    def score(self, x: np.ndarray) -> np.ndarray:
        out = np.zeros(len(np.atleast_2d(x)))
        for m in self.models:
            s = m.score(x)
            out += s - s.mean()
        return out / len(self.models)


class RankerDirector:
    """把 ranker 接到导演接口上。只看请求，碰不到宿主。"""

    privileged = False

    def __init__(self, model: Ranker | Ensemble, name: str = "ranker"):
        self.model, self.name = model, name

    def choose(self, req: Request, env: Any = None) -> Choice:
        inp = {"reasons": req.reasons, "budget": req.budget, "view": req.view,
               "candidates": [c.model_dump(include={"id", "verb", "args", "refs", "effects"}) for c in req.candidates]}
        ids, rows = featurize(inp)
        s = self.model.score(np.array(rows))
        best = int(np.argmax(s))
        noop = next(i for i, c in enumerate(req.candidates) if c.verb == NO_OP)
        if s[best] - s[noop] <= 1e-9:
            best = noop
        c = req.candidates[best]
        return Choice(request_id=req.request_id, session=req.session, candidate_id=c.id, cites=c.refs[:3], reason_code="ranker",
                      note=f"比不干预高 {s[best] - s[noop]:.2f}")


def evaluate(model: Any, data: list[Group]) -> dict[str, Any]:
    """按家族算选中率、遗憾、偏好一致、该出手时出手、不该出手时忍住。"""
    fam: dict[str, list[dict[str, Any]]] = {}
    for g in data:
        s = np.where(np.isnan(g.q), -np.inf, model.score(g.x))
        k = int(np.argmax(s))
        top = np.nanmax(g.q)
        lost = {b for _, b, _ in g.pairs}
        best = {i for i in range(len(g.ids)) if not np.isnan(g.q[i]) and top - g.q[i] <= 0.02 and i not in lost}
        fam.setdefault(g.family, []).append({
            "top1": float(k in best) if best else None, "regret": float(top - g.q[k]),
            "pair": float(np.mean([s[a] > s[b] for a, b, _ in g.pairs])) if g.pairs else None,
            "act_when_needed": float(k != g.noop) if best and g.noop not in best else None,
            "stay_when_best": float(k == g.noop) if best == {g.noop} else None, "act": float(k != g.noop)})
    per = {f: {m: float(np.mean(v)) if (v := [r[m] for r in rows if r[m] is not None]) else None for m in rows[0]} for f, rows in fam.items()}
    macro = {m: float(np.mean(v)) if (v := [p[m] for p in per.values() if p[m] is not None]) else None
             for m in ("top1", "regret", "pair", "act_when_needed", "stay_when_best", "act")}
    return {**macro, "n": len(data), "families": len(per), "by_family": per}


class Constant:
    """永远不干预。和 ranker 用同一套评测，保证可比。"""

    def __init__(self, cols: list[str]):
        self.col = cols.index("verb.no_op")

    def score(self, x: np.ndarray) -> np.ndarray:
        return np.atleast_2d(x)[:, self.col]


def loso(data: list[Group], cfg: Config, cols: list[str]) -> dict[str, Any]:
    """留一家族交叉验证：每次拿一个家族完全不参与训练，只用来考。"""
    out: dict[str, Any] = {}
    for f in sorted({g.family for g in data}):
        m = Ranker(cfg, cols).fit([g for g in data if g.family != f])
        out[f] = evaluate(m, [g for g in data if g.family == f])["by_family"][f]
    macro = {m: float(np.mean(v)) if (v := [p[m] for p in out.values() if p[m] is not None]) else None
             for m in ("top1", "regret", "pair", "act_when_needed", "stay_when_best", "act")}
    return {**macro, "by_family": out}


__all__ = ["Config", "Constant", "Ensemble", "Group", "Ranker", "RankerDirector", "build", "evaluate", "loso", "names", "replace"]
