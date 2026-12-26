"""小 ranker：特征不含名字、梯度正确、学得动、接得上导演接口。"""

import json
import re

import pytest

np = pytest.importorskip("numpy")

from loki.narrative.director import NO_OP  # noqa: E402
from loki.narrative.env import NarrativeEnv  # noqa: E402
from loki.narrative.policies import answer, noop  # noqa: E402
from loki.training.features import _Scene, featurize, names  # noqa: E402
from loki.training.ranker import Config, Constant, Ensemble, Group, Ranker, RankerDirector, evaluate, loso  # noqa: E402


def inputs(stage, seed=2, player="wanderer", n=5):
    env, out = NarrativeEnv(stage, seed, player), []
    while (r := env.next_decision()) is not None and len(out) < n:
        out.append({"reasons": r.reasons, "budget": r.budget, "view": r.view, "candidates": [c.model_dump() for c in r.candidates]})
        env.submit(answer(r, noop(r), "x"), "t")
    return out


STAGES = ["archive_room", "winter_loan", "bell_cat", "two_beds", "fog:lighthouse"]


@pytest.mark.parametrize("stage", STAGES)
def test_features_do_not_depend_on_names(stage):
    """把所有实体换成无意义的名字，特征一个数都不变。"""
    for inp in inputs(stage):
        ids, rows = featurize(inp)
        s = _Scene(inp)
        ents = s.actors | s.unknown | s.known | {str(v) for v in s.f.get("at", {}).values()}
        ents |= {a for p in s.f.values() for k in p for a in k} | {str(v) for p in ("where", "source", "site") for v in s.f.get(p, {}).values()}
        ents |= {e for d in s.deps for e in d["entities"]} | {v["goal"] for v in s.p["V"]}
        ents -= {"player", "", "None"}
        text = json.dumps(inp, ensure_ascii=False)
        for i, e in enumerate(sorted(ents, key=len, reverse=True)):
            text = re.sub(rf"(?<![\w.]){re.escape(e)}(?![\w.])", f"zz{i}q", text)
        ids2, rows2 = featurize(json.loads(text))
        assert ids == ids2 and rows == rows2


def test_feature_rows_line_up_and_stay_bounded():
    for st in STAGES:
        for inp in inputs(st, n=3):
            ids, rows = featurize(inp)
            assert len(ids) == len(rows) and {len(r) for r in rows} == {len(names(inp))}
            assert np.abs(np.array(rows)).max() <= 1.0


def test_opening_and_closing_a_door_look_different():
    env = NarrativeEnv("two_beds", 1)
    req = env.next_decision()
    inp = {"reasons": req.reasons, "budget": 4, "view": req.view, "candidates": [c.model_dump() for c in req.candidates]}
    ids, rows = featurize(inp)
    by = {c["args"].get("id"): dict(zip(names(inp), r)) for c, r in zip(inp["candidates"], rows)}
    assert by["stocktake"]["o.opens"] == 1 and by["stocktake"]["o.use_supply"] == 1
    assert by["curfew"]["o.closes"] == 1 and by["curfew"]["o.opens"] == 0


def toy(n=120, d=6, seed=0, fams=4):
    r = np.random.default_rng(seed)
    w = np.array([1.5, -1, 0, 0, .5, 0])
    out = []
    for i in range(n):
        x = r.normal(size=(4, d))
        q = x @ w * 0.1
        ps = [(a, b, 1.0) for a in range(4) for b in range(4) if q[a] - q[b] > 0.05]
        out.append(Group(f"s{i}", f"f{i % fams}", "train", ["a", "b", "c", "d"], x, q, ps, 0))
    return out


def test_gradient_matches_finite_difference():
    cfg = Config()
    g = toy(1)[0]
    g.q[2] = np.nan
    s = np.array([0.3, -0.2, 0.9, 0.1])
    _, d = Ranker.loss(s, g, cfg)
    for i in range(4):
        e = np.zeros(4)
        e[i] = 1e-5
        num = (Ranker.loss(s + e, g, cfg)[0] - Ranker.loss(s - e, g, cfg)[0]) / 2e-5
        assert abs(num - d[i]) < 1e-5


def test_batched_training_matches_the_per_sample_loss():
    """向量化的一步更新，等于逐局面 loss() 梯度的加权平均。"""
    data = toy(5)
    data[1] = Group("s1", "f1", "train", ["a", "b", "c"], data[1].x[:3], data[1].q[:3], [(0, 1, 1.0), (2, 1, .5)], 0)
    data[2].q[0] = np.nan
    cfg = Config(hidden=(), epochs=1, batch=99, decay=0.0)
    m = Ranker(cfg, [f"x{i}" for i in range(6)]).fit(data)
    zero = Ranker(cfg, m.cols)
    zero.mu, zero.sd, zero.w, zero.b = m.mu, m.sd, [np.zeros((6, 1))], [np.zeros(1)]
    n = {f: sum(g.family == f for g in data) for f in {g.family for g in data}}
    grad, total = np.zeros(6), 0.0
    for g in data:
        one, d = Ranker.loss(zero.score(g.x), g, cfg)
        w = len(data) / len(n) / n[g.family]
        grad += w * zero._norm(g.x).T @ d / len(data)
        total += w * one
    assert abs(m.history[0] - total / len(data)) < 1e-9
    assert np.allclose(m.w[0][:, 0], -cfg.lr * grad / (np.abs(grad) + 1e-8), atol=1e-6)  # Adam 第一步


@pytest.mark.parametrize("hidden", [(), (16,)])
def test_learns_a_simple_rule_and_generalizes(hidden):
    cols = [f"x{i}" for i in range(6)]
    m = Ranker(Config(hidden=hidden, epochs=60), cols).fit(toy())
    assert m.history[-1] < m.history[0]
    assert evaluate(m, toy(seed=9))["pair"] > 0.9


def test_training_is_deterministic_and_saves(tmp_path):
    cols = [f"x{i}" for i in range(6)]
    a, b = (Ranker(Config(epochs=5), cols).fit(toy()) for _ in range(2))
    x = toy(3, seed=5)[0].x
    a.save(tmp_path / "m.json")
    assert np.array_equal(a.score(x), b.score(x)) and np.allclose(Ranker.load(tmp_path / "m.json").score(x), a.score(x))


def test_loso_never_trains_on_the_family_it_scores(monkeypatch):
    seen = []
    real = Ranker.fit

    def spy(self, data):
        seen.append({g.family for g in data})
        return real(self, data)

    monkeypatch.setattr(Ranker, "fit", spy)
    r = loso(toy(40), Config(epochs=1), [f"x{i}" for i in range(6)])
    assert [{"f0", "f1", "f2", "f3"} - s for s in seen] == [{f} for f in sorted(r["by_family"])]


def test_noop_constant_is_the_do_nothing_baseline():
    inp = inputs("winter_loan", n=1)[0]
    cols = names(inp)
    _, rows = featurize(inp)
    k = int(np.argmax(Constant(cols).score(np.array(rows))))
    assert inp["candidates"][k]["verb"] == NO_OP


def test_ranker_runs_as_a_director():
    inp = inputs("winter_loan", n=1)[0]
    cols = names(inp)
    r = np.random.default_rng(0)
    m = Ranker(Config(), cols)
    m.mu, m.sd = np.zeros(len(cols)), np.ones(len(cols))
    m.w, m.b = [r.normal(size=(len(cols), 1))], [np.zeros(1)]
    env = NarrativeEnv("winter_loan", 1, "wanderer").run(RankerDirector(Ensemble([m, m])))
    assert env.director.records and all(x.status == "committed" and not x.fallback for x in env.director.records)
    assert any(x.verb != NO_OP for x in env.director.records)
