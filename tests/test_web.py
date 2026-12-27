"""网页版：命令解析、线程交接、字符画对齐。用 Mock 后端，不联网。"""

from __future__ import annotations

from loki.host.session import RunConfig
from loki.host.world import make_fog_harbor
from loki.web.art import SCENES, dw, scene, town_map
from loki.web.game import WebGame


def make_game(tmp_path, ticks: int = 40) -> WebGame:
    g = WebGame(RunConfig(seed=11, backend="mock", player="web"), tmp_path, {}, ticks=ticks)
    g.start()
    return g


def kinds(res) -> list[str]:
    return [o["k"] for o in res["out"]]


def test_instant_commands_do_not_advance_time(tmp_path):
    g = make_game(tmp_path)
    t0 = g.w.tick
    for line in ("观察", "地图", "状态", "人物", "笔记", "帮助", "look", "m"):
        res = g.command(line)
        assert "err" not in kinds(res), line
    assert g.w.tick == t0
    g.stop()


def test_go_variants_and_auto_look(tmp_path):
    g = make_game(tmp_path)
    for line, loc in (("去酒馆", "tavern"), ("go market", "market"), ("去 5", "slums"), ("前往 灯塔", "lighthouse")):
        res = g.command(line)
        assert g.w.player.location == loc, line
        assert "art" in kinds(res)  # 换了地点自动给出场景
    assert "err" in kinds(g.command("去 火星"))
    g.stop()


def test_npc_targets_and_wait(tmp_path):
    g = make_game(tmp_path)
    assert "err" in kinds(g.command("谈"))  # 港口有两个人，必须说是谁
    t0 = g.w.tick
    g.command("谈灰须")
    assert g.w.tick == t0 + 1
    g.command("谈 h")  # 用字母
    assert g.w.tick == t0 + 2
    g.command("等 3")
    assert g.w.tick <= t0 + 5
    g.stop()


def test_scene_and_map_alignment():
    w = make_fog_harbor(11)
    for loc in SCENES:
        w.player.location = loc
        art, legend = scene(w)
        assert "@" in art and legend[0] == "@ 你"
        assert not any(ch.isdigit() for ch in art)  # 槽位全部替换掉
    lines = town_map(w).splitlines()
    assert any("[1 港口]" in ln and "[6 旧灯塔]" in ln for ln in lines)
    assert dw("港口") == 4


def talk_game(tmp_path) -> WebGame:
    g = WebGame(RunConfig(seed=11, backend="mock", player="web", case="lighthouse", grounded=True), tmp_path, {})
    g.start()
    return g


def test_a_conversation_takes_one_hour(tmp_path):
    g = talk_game(tmp_path)
    g.command("检查 门闩")
    t0 = g.w.tick
    ctx = g.command("谈 海尔格")["ctx"]
    assert ctx["mode"] == "talk" and ctx["talk"]["npc"] == "helga" and g.w.tick == t0
    res = g.command("昨夜你在哪")
    said = res["ctx"]["case"]["statements"]["helga"]
    assert any("对账" in s["text"] for s in said) and any(o.get("say") for o in res["out"])
    clue = res["ctx"]["case"]["found"][0]
    res = g.command("", said=said[-1]["id"], clue=clue["id"])  # 对质
    ask = [e for e in g.session.loki.memory.chronicle if e.type == "ask"][-1]
    assert ask.data["how"] == "confront" and clue["text"] in ask.data["deed"] and res["ctx"]["talk"]["left"] == 3
    assert any("质问海尔格" in m.text for m in g.session.loki.ledger.people["helga"])  # 她记得被这样问过
    assert "err" in kinds(g.command(""))
    assert g.command("离开")["ctx"]["mode"] == "action" and g.w.tick == t0 + 1
    g.stop()


def test_someone_always_answers_and_talk_runs_out(tmp_path):
    g = talk_game(tmp_path)
    g.command("谈 鲁克")
    for i in range(5):
        res = g.command(f"第{i}句闲话")
        assert any(o.get("big") for o in res["out"])
    assert res["ctx"]["mode"] == "action" and any("不想再说" in o["t"] for o in res["out"])
    g.stop()


def test_whole_sentences_do_not_trip_single_character_topics(tmp_path):
    g = talk_game(tmp_path)
    g.w.npcs["pip"].relations["player"] = 0.9
    g.command("谈 皮普")
    g.command("你信不信我")
    assert not any(k.startswith("t") for k in g.w.case.resolved)
    g.stop()


def test_doubts_follow_what_was_found(tmp_path):
    from loki.host.case import load_case
    d = load_case("lighthouse")
    ids = set(d.all_obs())
    assert all(x.after in ids and set(x.until) <= ids for x in d.doubts)
    g = talk_game(tmp_path)
    assert g.context()["case"]["doubts"] == []
    ctx = g.command("检查 门闩")["ctx"]
    assert len(ctx["case"]["doubts"]) == 1 and ctx["case"]["question"]
    g.stop()


def test_a_talk_replays_step_by_step(tmp_path):
    from loki.core.journal import ReplaySource
    from loki.host.session import Session, load_run
    g = talk_game(tmp_path / "a")
    g.command("谈 海尔格")
    g.command("撞门的时候谁先进去")
    g.command("你在怕什么")
    g.command("离开")
    g.command("等")
    g.stop()
    g.thread.join(5)
    cfg, entries = load_run(tmp_path / "a")
    src = ReplaySource(entries)
    s = Session(cfg, tmp_path / "b", replay=src)
    for _ in range(src.until - s.start_tick):
        s.step()
    assert s.divergences == [] and s.ticks_done == 2


def test_case_scene_names_everything_to_examine():
    from loki.host.case import load_case
    w = make_fog_harbor(11, "lighthouse")
    art, _ = scene(w)
    assert all(t.name in art for t in load_case("lighthouse").examine.values()) and "H" in art


def test_page_never_gets_the_directors_notes_while_they_are_hidden(tmp_path):
    import argparse
    from loki.web.server import GameHost
    a = argparse.Namespace(seed=11, mask="trickster", pack="fog_harbor", backend="mock", case="lighthouse", out=str(tmp_path), ticks=168, no_director=True)
    h = GameHost(a, lambda kind: {})
    h.new()
    h.command("检查 门闩")
    assert any(o["k"] == "loki" for o in h.game.transcript)
    assert not any(o["k"] == "loki" for o in h.state()["out"])
    h.game.stop()
