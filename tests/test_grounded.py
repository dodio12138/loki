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
    games = [rehearse(seed) for seed in range(6)]
    for r in games:
        assert r["bad"] == [] and r["ending"] and r["rejected"] > 0
    assert sum(r["n"]["台词·memory"] for r in games) >= 10  # 不是靠什么都不许说过关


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


def _judged(d, verdicts):
    s = new()
    return s.loki.validator.validate(d, s.world.tick, 6, verdicts)


def test_one_bad_line_does_not_take_the_good_one_with_it():
    from loki.core import judge
    from loki.protocol import Beat, Decision, DossierNote, VerbCall
    say = lambda t: VerbCall(verb="npc_say", args={"npc": "helga", "line": t, "tone": "", "mode": "guess", "basis": ""})  # noqa: E731
    d = Decision(beats=[Beat(id="b", kind="setup", summary="", verbs=[say("他塞给我的。"), say("你问错人了。")])],
                 dossier_notes=[DossierNote(entity="pip", note="遗书交出去了"), DossierNote(entity="pip", note="可能在怕谁")])
    todo = judge.items(d)
    assert [k for k, _, _ in todo] == ["beat:0:0", "beat:0:1", "note:0", "note:1"]
    v = judge.verdicts(todo, judge.Faults(faults=[judge.Fault(n=1, why="没来历"), judge.Fault(n=3, why="没发生过"), judge.Fault(n=99, why="乱写")]))
    out, notes = _judged(d, v)
    assert [c.args["line"] for c in out.beats[0].verbs] == ["你问错人了。"] and [n.note for n in out.dossier_notes] == ["可能在怕谁"]
    assert sum(n.startswith("审稿退回") for n in notes) == 2


def test_judge_failure_lets_nothing_through_and_replays_without_a_model(tmp_path):
    from loki.backends.base import BackendError
    from loki.backends.mock import MockBackend
    from loki.core.judge import Fault, Faults

    class Judged(MockBackend):
        name, can_judge, calls = "judged", True, 0

        def generate(self, task, wake, system, user, out_model):
            if task != "judge":
                return super().generate(task, wake, system, user, out_model)
            Judged.calls += 1
            if Judged.calls % 2:
                raise BackendError("断网")
            return Faults(faults=[Fault(n=1, why="没来历")])
    b = Judged()
    s = Session(RunConfig(seed=5, case="lighthouse", grounded=True, backend="judged"), tmp_path / "a", backends={"T1": b, "T2": b, "T3": b})
    while not s.over:
        s.step()
    s.finish()
    assert Judged.calls > 3 and audit(s)[0] == []
    _, entries = load_run(s.out_dir)
    assert any(e.get("verdicts") for e in entries if e["k"] == "model")
    src, before = ReplaySource(entries), Judged.calls
    again = Session(s.cfg, tmp_path / "b", replay=src)
    for _ in range(src.until - again.start_tick):
        again.step()
    assert again.divergences == [] and Judged.calls == before


def test_own_loose_talk_is_not_knowledge():
    led = Ledger(public="")
    led.remember("mira", "said", "礁石上那根杖，沾着泥。", 5, "e1", loose=True)
    assert "随口" in (led.check_line("mira", "礁石上那根杖，我见过。", "memory", "mira.1", []) or "")


def test_rejected_line_gets_one_rewrite_from_real_memory(tmp_path):
    from loki.backends.mock import MockBackend
    from loki.core.judge import Faults, Line, Lines
    from loki.protocol import Beat, Decision, VerbCall
    tasks = []

    class Drafts(MockBackend):
        name, can_judge = "drafts", True

        def generate(self, task, wake, system, user, out_model):
            tasks.append(task)
            if task == "reflect":
                return super().generate(task, wake, system, user, out_model)
            if task == "judge":
                return Faults(faults=[])
            if task == "rewrite":
                assert "名单" in user and "helga.1 本来就知道：我是港务长" in user
                return Lines(lines=[Line(n=1, line="我是港务长，这里我说了算。", tone="冷", mode="memory", basis="helga.1")])
            return Decision(beats=[Beat(id="b", kind="setup", summary="", verbs=[VerbCall(verb="npc_say", args={
                "npc": "helga", "line": "名单在我手里。", "tone": "", "mode": "guess", "basis": ""})])])
    b = Drafts()
    s = Session(RunConfig(seed=5, case="lighthouse", grounded=True), tmp_path / "a", backends={"T1": b, "T2": b, "T3": b})
    events, rec = s.step()
    assert rec["decision"]["beats"][0]["verbs"][0]["args"]["line"] == "我是港务长，这里我说了算。"
    assert tasks[:4] == ["decide", "judge", "rewrite", "judge"]
    s.finish()
    entries = load_run(s.out_dir)[1]
    assert next(e for e in entries if e["k"] == "model")["drafted"] == 1


def test_public_stance_is_nothing_to_hide_and_finds_stay_private():
    led = Ledger(public="灰须死在灯塔。奥尔莎是神殿祭司。")
    led.remember("dorran", "knew", "关于「昨夜」，我对外都这么说：我早早睡了。", 6, stance=True)
    led.remember("helga", "saw", "外乡人进了港务所", 6, "e0")
    assert "没有什么好瞒" in (led.check_line("dorran", "我睡得早。", "lie", "dorran.1", []) or "")
    assert led.check_line("dorran", "我早早睡了。", "memory", "dorran.1", []) is None
    assert led.check_line("dorran", "行，我进去了。", "guess", "", [])  # 自己做过的事不是猜测
    find = Event(id="e1", tick=9, type="discover", actor="player", target="i", witnesses=["player"], data={"desc": "一只炉沿沾血的神殿铜香炉"})
    led.absorb([find], lambda e: "外乡人找到了一只炉沿沾血的神殿铜香炉")
    assert "没人给 helga 看过" in (led.check_line("helga", "香炉是神殿的，你去敲门。", "guess", "", []) or "")
    show = Event(id="e2", tick=10, type="show", actor="player", target="helga", witnesses=["player", "helga"], data={})
    led.absorb([show], lambda e: "外乡人拿一只炉沿沾血的神殿铜香炉给海尔格看")
    assert led.check_line("helga", "香炉是神殿的，你去敲门。", "guess", "", []) is None


def test_player_can_flag_an_odd_line_for_free(tmp_path):
    import json
    from loki.web.game import WebGame
    g = WebGame(RunConfig(seed=11, player="web", case="lighthouse", grounded=True), tmp_path, {})
    g.start()
    g.command("问 海尔格 撞门")
    t = g.w.tick
    g.command("不对 她怎么会知道")
    got = json.loads((tmp_path / "flags.jsonl").read_text(encoding="utf-8"))
    assert g.w.tick == t and got["why"] == "她怎么会知道" and any("海尔格" in x for x in got["near"])
