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
