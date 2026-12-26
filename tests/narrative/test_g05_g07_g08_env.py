"""G05 / G07 / G08：快照、分岔、回放、提交流程、异步、基线。"""

import json
import threading
import time

import pytest

from loki.core.journal import Divergence
from loki.narrative.director import (
    AsyncDirector, Choice, Composition, DirectorRuntime, NO_OP, Step, compile_composition,
)
from loki.narrative.env import NarrativeEnv, replay
from loki.narrative.policies import NoDirector, POLICIES, RandomDirector, RuleDirector, SearchDirector, answer, noop

STAGES = ["archive_room", "winter_loan", "jury_room", "fog:lighthouse"]


def at_decision(stage="winter_loan", seed=1, player="seeker", n=1, **kw):
    env = NarrativeEnv(stage, seed, player, **kw)
    for i in range(n):
        req = env.next_decision()
        if i < n - 1:
            env.submit(answer(req, noop(req), "x"), "t")
    return env, req


# ---------------------------------------------------------------- G05


@pytest.mark.parametrize("stage", STAGES)
def test_same_snapshot_action_and_seed_repeat(stage):
    env, req = at_decision(stage, n=2)
    for c in req.candidates:
        out = []
        for i in range(2):
            b = env.fork(f"b{i}")
            b.host.label = "actual"
            b.submit(answer(req, c, "x"), "t")
            for _ in range(5):
                if not b.done:
                    b.tick()
            out.append(b.digest())
        assert out[0] == out[1]


@pytest.mark.parametrize("stage", STAGES)
def test_fifty_forks_do_not_touch_the_world(tmp_path, stage):
    env = NarrativeEnv(stage, 2, "wanderer", journal=tmp_path / "j.jsonl")
    req = env.next_decision()
    world, log = env.digest(), (tmp_path / "j.jsonl").read_bytes()
    seen = set()
    for i in range(50):
        b = env.fork(f"b{i}", player=("seeker", "refuser")[i % 2], salt=i)
        assert b.journal is None and b.host.loki.brain is None  # 分支写不了日志，也拿不到模型
        opts = b.host.options()
        if opts:
            o = opts[i % len(opts)]
            b.host.commit_director("x", o.verb, o.args, o.beat, "", 9)
        for _ in range(6):
            if not b.done:
                b.tick()
        seen.add(b.digest())
    assert env.digest() == world and (tmp_path / "j.jsonl").read_bytes() == log
    assert len(seen) > 5
    env.submit(answer(req, noop(req), "x"), "t")  # 主世界照常能继续
    twin = NarrativeEnv(stage, 2, "wanderer")
    r2 = twin.next_decision()
    twin.submit(answer(r2, noop(r2), "x"), "t")
    assert env.digest() == twin.digest()


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("policy", ["random", "rule"])
def test_replay_is_exact_and_model_free(tmp_path, stage, policy):
    p = tmp_path / "j.jsonl"
    env = NarrativeEnv(stage, 7, "wanderer", journal=p).run(POLICIES[policy]())
    r = replay(p)
    assert r.digest() == env.digest() and r.host.loki.brain is None
    assert [x.model_dump() for x in r.director.records] == [x.model_dump() for x in env.director.records]


def test_replay_detects_tampering(tmp_path):
    p = tmp_path / "j.jsonl"
    for seed in range(20):
        env = NarrativeEnv("winter_loan", seed, "wanderer", journal=p).run(RandomDirector(seed))
        if any(r.verb != NO_OP for r in env.director.records):
            break
    lines = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    hit = next(x for x in lines if x["k"] == "answer" and x["record"]["verb"] != NO_OP)
    hit["record"].update(verb=NO_OP, args={}, cites=[])
    p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines), encoding="utf-8")
    with pytest.raises(Divergence) as e:
        replay(p)
    assert e.value.tick == hit["tick"]


def test_human_input_is_journaled(tmp_path):
    p = tmp_path / "j.jsonl"
    env = NarrativeEnv("archive_room", 1, journal=p)
    for a in ("examine(blot)", "move(stacks)", "examine(ink)", "wait"):
        env.tick(a)
    assert replay(p).digest() == env.digest()


def test_future_noise_differs_from_real_future():
    """教师推演用的噪声编号和真实那局不同，不会照抄真实未来。"""
    env, _ = at_decision("bad_debt", 3)
    real, other = env.fork("a"), env.fork("b", salt=101)
    for b in (real, other):
        while not b.done:
            b.tick()
    keep = env.fork("c")
    while not keep.done:
        keep.tick()
    assert keep.host.digest() == real.host.digest() and other.host.salt == 101


# ---------------------------------------------------------------- G07


def good(req):
    return next(c for c in req.candidates if c.verb != NO_OP)


def forged(req, **kw):
    return Choice(**{"request_id": req.request_id, "session": req.session, "candidate_id": good(req).id, **kw})


def test_status_path_and_receipt():
    env, req = at_decision(n=2)
    rec = env.submit(answer(req, good(req), "x"), "t")
    assert rec.path == ["proposed", "selected", "validated", "committed"]
    ids = {e.id for e in env.host.loki.memory.chronicle}
    assert rec.receipt_events and set(rec.receipt_events) <= ids and not rec.fallback
    assert env.director.budget == 3


@pytest.mark.parametrize("name,kw", [
    ("冒充玩家", {"principal": "player"}), ("冒充角色", {"principal": "actor:han"}),
    ("别的会话", {"session": "someone-else"}), ("不存在的请求", {"request_id": "r999"}),
    ("不存在的候选", {"candidate_id": "c99"}), ("空候选", {"candidate_id": ""}),
    ("引用不存在的事件", {"cites": ["actual:e9999"]}),
])
def test_forged_choice_is_rejected(name, kw):
    env, req = at_decision(n=2)
    host = env.host.digest()
    rec = env.submit(forged(req, **kw), "t")
    assert rec.status == "rejected" and rec.fallback and rec.reject
    assert env.host.digest() == host and env.director.budget == 4


def test_impostor_cannot_consume_the_request():
    env, req = at_decision(n=2)
    env.submit(forged(req, principal="player"), "evil")
    assert env.submit(forged(req), "t").status == "committed"


def test_duplicate_submit_does_not_apply_twice():
    env, req = at_decision(n=2)
    assert env.submit(forged(req), "t").status == "committed"
    d = env.host.digest()
    rec = env.submit(forged(req), "t")
    assert rec.reject == "重复提交" and env.host.digest() == d and env.director.budget == 3


def test_stale_choice():
    env, req = at_decision(n=2)
    env.tick("wait")
    d = env.host.digest()
    rec = env.submit(forged(req), "t")
    assert rec.status == "rejected" and "局面已变" in rec.reject and env.host.digest() == d


def test_revalidation_commits_only_if_still_legal():
    env, req = at_decision(n=2)
    c = good(req)
    env.tick("wait")
    still = c.key in {x.key for x in env.director.candidates(env.host)}
    rec = env.submit(forged(req), "t", revalidate=True)
    assert (rec.status == "committed") == still
    if still:
        assert rec.revalidated


def test_tampered_request_copy_has_no_effect():
    """策略改自己手里的候选（换成高权限内容）不影响核对，因为核对用的是原件。"""
    env, req = at_decision(n=2)
    mine = req.model_copy(deep=True)
    evil = [x.model_copy(update={"verb": "opportunity", "args": {"id": "win"}}) for x in mine.candidates]
    mine.candidates[:] = evil
    c = good(req)
    rec = env.submit(forged(req), "t")
    assert (rec.verb, rec.args) == (c.verb, c.args)


def test_authority_and_budget():
    env = NarrativeEnv("winter_loan", 1, authority=("L1",))
    while (req := env.next_decision()) is not None:
        assert {c.authority for c in req.candidates} <= {"", "L1"}
        env.submit(answer(req, noop(req), "x"), "t")
    env = NarrativeEnv("winter_loan", 1, "wanderer", budget=1)
    n = 0
    while (req := env.next_decision()) is not None:
        acts = [c for c in req.candidates if c.verb != NO_OP]
        assert not (n and acts)
        n += env.submit(answer(req, (acts or req.candidates)[0], "x"), "t").verb != NO_OP
    assert n == 1


def test_policy_crash_is_a_fallback_not_a_choice():
    class Broken:
        name, privileged = "broken", False

        def choose(self, req, env=None):
            raise RuntimeError("模型没输出 JSON")

    env = NarrativeEnv("winter_loan", 1).run(Broken())
    base = NarrativeEnv("winter_loan", 1).run(NoDirector())
    assert all(r.fallback and r.status == "rejected" and "策略出错" in r.reject for r in env.director.records)
    assert not any(r.fallback for r in base.director.records)
    assert env.host.digest() == base.host.digest()  # 失败时世界等同于没有干预


def test_unprivileged_policies_never_get_the_env():
    class Spy(RuleDirector):
        got = []

        def choose(self, req, env=None):
            self.got.append(env)
            return super().choose(req, env)

    NarrativeEnv("archive_room", 1).run(Spy())
    assert Spy.got and all(e is None for e in Spy.got)


def comp_case():
    """找一个有未完成 motif、且能邀请知情者的局面。"""
    for stage in ("sealed_letter", "echo_chamber", "archive_room", "tide_cave", "split_witness"):
        for seed in range(12):
            for pl in ("seeker", "wanderer"):
                env = NarrativeEnv(stage, seed, pl, compose=True)
                while (req := env.next_decision()) is not None:
                    for c in env.compositions():
                        if compile_composition(env.host, c, ("L1", "L2"))[1] == "":
                            return env, req, c
                    env.submit(answer(req, noop(req), "x"), "t")
    raise AssertionError("没有找到可用的组合")


def test_composition_runs_step_by_step():
    env, req, comp = comp_case()
    before = env.digest()
    steps, err = compile_composition(env.host, comp, ("L1", "L2"))
    assert err == "" and len(steps) == 2 and env.digest() == before  # 隔离验证不碰真实世界
    rec = env.submit(Choice(request_id=req.request_id, session=req.session, composition=comp, cites=comp.cites), "t")
    assert rec.status == "committed" and rec.origin == "composed"
    assert len(rec.receipt_events) == 1  # 只落地第一步
    assert env.director.plans and env.director.plans[0]["steps"][0]["verb"] == comp.steps[1].verb


@pytest.mark.parametrize("name,edit", [
    ("没有证据", lambda c: c.update(cites=[])),
    ("假证据", lambda c: c.update(cites=["actual:e9999"])),
    ("没有这个 motif", lambda c: c.update(motif="heros_journey")),
    ("未知动词", lambda c: c["steps"].append({"verb": "kill", "args": {}})),
    ("夹带参数", lambda c: c["steps"][0]["args"].update(line="凶手是他")),
    ("循环", lambda c: c["steps"].append(c["steps"][0])),
    ("太长", lambda c: c["steps"].extend([{"verb": "hint", "args": {"target": f"x{i}"}} for i in range(4)])),
    ("空步骤", lambda c: c.update(steps=[])),
    ("实体不存在", lambda c: c["steps"].append({"verb": "hint", "args": {"target": "ghost"}})),
])
def test_bad_composition(name, edit):
    env, req, comp = comp_case()
    d = comp.model_dump()
    edit(d)
    host = env.host.digest()
    bad = Composition(motif=d["motif"], cites=d["cites"], steps=[Step(**s) for s in d["steps"]])
    rec = env.submit(Choice(request_id=req.request_id, session=req.session, composition=bad), "t")
    assert rec.status == "rejected" and env.host.digest() == host, name


def test_composition_needs_opt_in():
    env, req, comp = comp_case()
    env.director.compose = False
    rec = env.submit(Choice(request_id=req.request_id, session=req.session, composition=comp), "t")
    assert rec.reject == "组合通道未开启"


def test_async_director_does_not_block_the_host():
    env = NarrativeEnv("winter_loan", 1)
    while not env.reasons:
        env.tick()
    gate = threading.Event()

    def slow(req):
        gate.wait(5)
        return answer(req, noop(req), "slow")

    d = AsyncDirector(env, slow, "slow", max_wait_ticks=9)
    assert d.ask(env.reasons) and not d.ask(["again"])  # 同时只有一个请求
    t0 = time.time()
    env.tick(), env.tick()
    assert d.poll() is None and time.time() - t0 < 1
    gate.set()
    d.pending[1].result(5)
    rec = d.poll()
    assert rec.status == "committed" and rec.tick == rec.asked_at + 2 and rec.revalidated is False
    d.close()


def test_async_timeout_and_crash_fall_back(tmp_path):
    p = tmp_path / "j.jsonl"
    env = NarrativeEnv("winter_loan", 1, journal=p)
    env.tick()
    gate = threading.Event()
    calls = []

    def choose(req):
        calls.append(req.request_id)
        if len(calls) == 1:
            gate.wait(5)
        if len(calls) == 2:
            raise ZeroDivisionError
        return answer(req, noop(req), "late but fine")

    d = AsyncDirector(env, choose, "slow", max_wait_ticks=1)
    d.ask(["x"])
    env.tick(), env.tick()
    rec = d.poll()
    assert rec.reject == "推理超时" and rec.fallback
    d.ask(["x"])  # 上一次还卡着，这一次不能排在它后面
    d.pending[1].exception(2)
    assert "ZeroDivisionError" in d.poll().reject
    d.ask(["x"])
    d.pending[1].result(2)
    env.tick()
    assert d.poll().status == "committed"
    gate.set()
    d.close()
    assert replay(p).digest() == env.digest()  # 异步的请求、超时、出错都能重放


def test_every_kind_of_rejection_replays(tmp_path):
    p = tmp_path / "j.jsonl"
    env = NarrativeEnv("winter_loan", 1, journal=p)
    req = env.next_decision()
    env.submit(answer(req, noop(req), "x"), "t")
    req = env.next_decision()
    env.submit(forged(req, principal="player"), "evil")
    env.submit(forged(req, candidate_id="c99", request_id="r999"), "evil")
    env.submit(forged(req), "t")
    env.submit(forged(req), "t")  # 重复
    req = env.next_decision()
    env.tick()
    env.submit(forged(req), "late")  # 陈旧
    while not env.done:
        env.tick()
    assert [r.status for r in env.director.records].count("rejected") == 4
    r = replay(p)
    assert r.digest() == env.digest() and [x.reject for x in r.director.records] == [x.reject for x in env.director.records]


def test_request_does_not_identify_the_run():
    """策略看到的请求里没有舞台名、种子、玩家类型，不能据此重建世界。"""
    env, req = at_decision("archive_room", 9, "refuser")
    text = req.model_dump_json()
    for word in ("archive_room", "refuser", "s9", "seeker"):
        assert word not in text
    assert NarrativeEnv("archive_room", 9, "refuser").session != env.session


# ---------------------------------------------------------------- G08


@pytest.mark.parametrize("name", list(POLICIES))
def test_baselines_are_reproducible(name):
    a = NarrativeEnv("proud_smith", 4, "wanderer").run(POLICIES[name]())
    b = NarrativeEnv("proud_smith", 4, "wanderer").run(POLICIES[name]())
    assert a.digest() == b.digest() and a.host.faults == []
    assert all(r.status == "committed" for r in a.director.records)


def test_search_leaves_no_trace():
    env, req = at_decision("two_beds", n=2)
    d = env.digest()
    SearchDirector(horizon=4, salts=(101,)).choose(req, env)
    assert env.digest() == d


def test_no_director_equals_empty_budget():
    a = NarrativeEnv("rope_team", 3).run(NoDirector())
    b = NarrativeEnv("rope_team", 3, budget=0).run(RandomDirector())
    assert a.host.digest() == b.host.digest()


def test_runtime_defaults_keep_composition_off():
    assert DirectorRuntime("s").compose is False


def test_agency_probe_sees_real_consequences_only():
    from loki.narrative.metrics import agency_probe
    env = NarrativeEnv("two_beds", 1, "refuser")
    env.tick("move(ward)")
    d = env.digest()
    p = agency_probe(env)
    assert p["matters"] is True and env.digest() == d  # 药给谁，后面就是不一样
    env = NarrativeEnv("rope_team", 1)
    env.tick("pledge(team,camp2)")
    assert {x.action.spec.id for x in env.host.player_actions()} == {"move", "work"}
    assert agency_probe(env)["options"] == 1  # 走动不算一种选择


def test_sandbox_does_not_use_the_real_future(monkeypatch):
    from loki.narrative import director as mod
    seen = []
    real = mod._walk

    def spy(host, steps, player):
        box = host.fork("peek")
        seen.append((player, host.salt))
        assert box.salt != mod.SANDBOX_SALT
        return real(host, steps, player)

    monkeypatch.setattr(mod, "_walk", spy)
    env, req, comp = comp_case()
    assert seen and env.host.salt == 0
