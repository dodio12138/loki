"""灯塔密室：解法空间自洽、线索收窄、Loki 改倾向、指认判定、整局流程。"""

from __future__ import annotations

import tempfile
from pathlib import Path

from loki.host.case import Case, CaseState, fits, load_case
from loki.host.session import RunConfig, Session
from loki.host.world import make_fog_harbor
from loki.web.game import WebGame


def all_keys(d):
    return [(k, t.obs) for k, t in d.examine.items()] + [(f"t{i}", t.obs) for i, t in enumerate(d.testimony)]


def test_every_solution_is_covered_and_solvable():
    d = load_case("lighthouse")
    for key, obs in all_keys(d):
        for sol in d.solution_ids:
            assert any(fits(sol, o) for o in obs), (key, sol)
    for sol in d.solution_ids:
        c = Case(CaseState(id="lighthouse", favorite=sol))
        for key, obs in all_keys(d):
            c.reveal(key, obs)
        assert c.alive() == [sol]  # 全部线索揭示后，真相唯一
        assert sol in c.alive()


def test_reveal_is_stable_and_steer_respects_clues():
    d = load_case("lighthouse")
    c = Case(CaseState(id="lighthouse", favorite="vex/M1"))
    first = c.reveal("bolt", d.examine["bolt"].obs)
    assert first.id == "bolt.string"
    c.s.favorite = "helga/M2"  # 即使倾向变了，同一处再查结果不变
    assert c.reveal("bolt", d.examine["bolt"].obs).id == "bolt.string"
    c.s.favorite = "vex/M1"
    assert c.steer("helga/M2", 10) is not None  # 门闩已证明是 M1：不能再倾向 M2
    assert c.steer("rook/M1", 10) is None and c.s.favorite == "rook/M1"


def test_judge_endings():
    c = Case(CaseState(id="lighthouse", favorite="orsa/M3"))
    assert c.judge("orsa", "M3") == "thin"  # 一条线索都没查
    for key in ("bolt", "lamp", "stairs"):
        c.reveal(key, c.d.examine[key].obs)
    assert c.judge("orsa", "M3") == "truth"
    assert c.judge("orsa", "M2") == "wrong_how"
    assert c.judge("helga", "M3") == "wrong_who"
    assert c.judge("none", "M4") == "false_mercy"
    m4 = Case(CaseState(id="lighthouse", favorite="none/M4"))
    assert m4.judge("none", "M4") == "last_lamp"
    assert m4.judge("helga", "M2") == "wrong_who"


def test_world_setup_and_steer_verb_only_with_case():
    w = make_fog_harbor(11, "lighthouse")
    assert not w.npcs["greybeard"].alive and w.player.location == "lighthouse"
    assert w.case.favorite in load_case("lighthouse").solution_ids
    s = Session(RunConfig(seed=11, case="lighthouse"), Path(tempfile.mkdtemp()))
    assert "steer_truth" in {v.name for v in s.adapter.affordances()}
    assert "case" in s.adapter.snapshot(["player"])
    s2 = Session(RunConfig(seed=11), Path(tempfile.mkdtemp()))
    assert "steer_truth" not in {v.name for v in s2.adapter.affordances()}


def test_scripted_detective_reaches_an_ending():
    s = Session(RunConfig(seed=11, case="lighthouse"), Path(tempfile.mkdtemp()))
    for _ in range(200):
        s.step()
        if s.over:
            break
    assert s.over and s.world.case.ending
    assert s.world.case.revealed  # 自动侦探确实查到了东西


def test_web_case_commands(tmp_path):
    g = WebGame(RunConfig(seed=11, backend="mock", player="web", case="lighthouse"), tmp_path, {})
    g.start()
    kinds = lambda r: [o["k"] for o in r["out"]]  # noqa: E731
    assert "clue" in kinds(g.command("检查 门闩"))
    assert "say" in kinds(g.command("问 海尔格 撞门"))  # 海尔格上午还在现场
    assert "menu" in kinds(g.command("线索"))
    assert "ask" in kinds(g.command("指认 维克丝 1"))  # 先要确认
    assert g.command("否")["ctx"]["mode"] == "action"
    g.command("指认 维克丝 1")
    res = g.command("是")
    assert res["ctx"]["mode"] == "over" and "ending" in kinds(res)


def test_web_reexamine_is_free_and_unknown_target_searches(tmp_path):
    from loki.host.world import Item
    g = WebGame(RunConfig(seed=11, backend="mock", player="web", case="lighthouse"), tmp_path, {})
    g.start()
    g.command("检查 灯")
    t = g.w.tick
    res = g.command("检查 灯")  # 第二次：不花时间，回显
    assert g.w.tick == t and any("没有新发现" in o["t"] for o in res["out"])
    # Loki 藏在油桶后的东西：「检查 油桶」会翻找出来
    g.w.items["item.token"] = Item(id="item.token", desc="一枚神殿旧铜牌", holder="lighthouse",
                                   hidden=True, placed_by_loki=True)
    res = g.command("检查 油桶")
    assert "item.token" in g.w.player.inventory
    assert any("铜牌" in o["t"] for o in res["out"])
    assert any("提示" in o["t"] for o in g.command("提示")["out"])
