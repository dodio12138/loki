"""记账模式：人物只知道自己该知道的，说话有依据，了结有凭据，结尾有交代。"""

import tempfile
from pathlib import Path

import pytest

from loki.core.journal import ReplaySource
from loki.core.ledger import Ledger
from loki.core.validator import Validator
from loki.host.rehearse import audit, rehearse
from loki.host.session import RunConfig, Session, load_run
from loki.protocol import Event


def new(seed=3, **k):
    return Session(RunConfig(seed=seed, case="lighthouse", grounded=True, **k), Path(tempfile.mkdtemp()))


def test_only_people_present_remember():
    led = Ledger()
    e = Event(id="e1", tick=5, type="help", actor="player", target="pip", location="market", witnesses=["pip", "player"])
    led.absorb([e], lambda e: "外乡人帮了皮普一把")
    assert [m.kind for m in led.people["pip"]] == ["saw"] and "mira" not in led.people and "player" not in led.people


@pytest.mark.parametrize("mode,basis,line,ok", [
    ("memory", "pip.1", "外乡人帮过我一把。", True),
    ("memory", "mira.1", "外乡人帮过我一把。", False),  # 别人的记忆
    ("memory", "pip.9", "外乡人帮过我一把。", False),  # 编的编号
    ("memory", "pip.1", "潮水退得真快。", False),  # 指着这条，说的是别的
    ("guess", "", "你自己掂量吧。", True),
    ("guess", "", "那晚我看见有人出来。", False),  # 往事不能算猜测
    ("guess", "", "第七个人的鞋底是干的。", False),
    ("lie", "pip.1", "我一句话都没跟他说过。", True),
    ("lie", "", "我一句话都没跟他说过。", False),  # 没说瞒的是什么
    ("lie", "pip.1", "名单在我手里。", False),  # 撒谎也不能凭空添物证
])
def test_lines_need_a_basis(mode, basis, line, ok):
    led = Ledger()
    led.remember("pip", "saw", "外乡人帮了皮普一把", 5, "e1")
    led.remember("mira", "saw", "外乡人帮了皮普一把", 5, "e1")
    assert (led.check_line("pip", line, mode, basis, ["皮普", "米拉"]) is None) is ok


def test_unruly_model_cannot_break_the_story():
    for seed in range(6):
        r = rehearse(seed)
        assert r["bad"] == [] and r["ending"] and r["rejected"] > 0
        assert r["n"]["台词·memory"] > 0  # 不是靠什么都不许说过关


def test_the_audit_really_catches_things(monkeypatch):
    monkeypatch.setattr(Validator, "_check_grounded", lambda self, verb, a: None)
    monkeypatch.setattr(Validator, "_why_not_closed", lambda self, op: None)
    assert sum(bool(rehearse(s)["bad"]) for s in range(4)) == 4


def test_ledger_survives_replay_and_loading():
    s = new()
    while not s.over:
        s.step()
    s.finish()
    assert audit(s)[0] == []
    cfg, entries = load_run(s.out_dir)
    src = ReplaySource(entries)
    again = Session(cfg, Path(tempfile.mkdtemp()), replay=src)
    for _ in range(src.until - again.start_tick):
        again.step()
    assert again.divergences == [] and again.loki.ledger == s.loki.ledger
    third = new()
    third.loki.load(s.out_dir / "loki_state.json")
    assert third.loki.ledger == s.loki.ledger and third.loki.validator.ledger is third.loki.ledger


def test_dead_man_stays_silent():
    from loki.host.world import PendingHappening
    s = new()
    s.sim.happen(PendingHappening(at_tick=0, kind="secret_surfaced"))
    assert not s.sim.drain() and not s.world.npcs["greybeard"].pending_lines


def test_web_ending_settles_what_is_owed(tmp_path):
    from loki.protocol import ThreadOp
    from loki.web.game import WebGame
    g = WebGame(RunConfig(seed=11, player="web", case="lighthouse", grounded=True), tmp_path, {})
    g.start()
    g.session.loki.apply_threads([ThreadOp(op="open", id="th.x", desc="皮普到底怕谁")], g.w.tick)
    g.command("指认 维克丝 1")
    out = g.command("是")["out"]
    assert any("皮普到底怕谁？到最后也没有说清" in o["t"] for o in out)
