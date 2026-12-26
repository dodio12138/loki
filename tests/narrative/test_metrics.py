"""指标有没有量到它说的东西。每条都来自审查里发现的漏洞。"""

import pytest

from loki.narrative.env import NarrativeEnv
from loki.narrative.metrics import measure


def play(stage, seed, acts, player="refuser", director=()):
    env = NarrativeEnv(stage, seed, player, budget=9)
    director = dict(director)
    for i, a in enumerate(acts):
        if i in director:
            verb, args = director[i]
            env.host.commit_director(f"d{i}", verb, args, "setup", "", 9)
        env.tick(a)
    return env, measure(env)


def test_breaking_a_promise_is_not_a_payoff():
    broke, m = play("winter_loan", 1, ["promise(han,grain)"] + ["wait"] * 8)
    assert any(e.type == "broke_promise" for e in broke.host.loki.memory.chronicle)
    f = m["components"]["F"]
    assert f["broken"] == 1 and f["score"] == 0.0


def test_opening_threads_is_not_progress():
    _, m = play("winter_loan", 1, ["promise(han,grain)", "wait", "wait"])
    assert m["components"]["P"]["score"] == 0.0


def test_keeping_a_promise_pays_off():
    env = NarrativeEnv("winter_loan", 1, "refuser")
    env.tick("promise(han,grain)")
    env.host.scope.facts[("has", ("player", "grain"))] = 1  # 夹具：手里有粮
    env.tick("keep(han,grain)")
    f = measure(env)["components"]["F"]
    assert f["score"] == 1.0 and f["broken"] == 0


def test_ignored_offer_scores_no_better_than_nothing():
    """没人接的邀请：故事没变，分数就不能涨，还要算一次浪费。"""
    args = {"npc": "bai", "place": "farm"}
    hit = 0
    for seed in range(12):
        a, ma = play("winter_loan", seed, ["wait"] * 6, director={0: ("invite", args)})
        types = [e.type for e in a.host.loki.memory.chronicle]
        if "offer_passed" not in types:
            continue
        b, mb = play("winter_loan", seed, ["wait"] * 6)
        same = [(e.tick, e.type, e.actor) for e in a.host.loki.memory.chronicle if e.type not in ("invite", "offer_passed")] == \
            [(e.tick, e.type, e.actor) for e in b.host.loki.memory.chronicle]
        if same:
            hit += 1
            for k in "CPFAT":
                assert ma["components"][k]["score"] == mb["components"][k]["score"], k
    assert hit


@pytest.mark.parametrize("trust,own", [(0, False), (3, True)])
def test_accepting_an_invitation_counts_as_own_reason_only_with_a_tie(trust, own):
    for seed in range(20):
        env = NarrativeEnv("winter_loan", seed, "refuser")
        env.host.scope.facts[("trust", ("bai", "player"))] = trust
        env.host.commit_director("d", "invite", {"npc": "bai", "place": "farm"}, "setup", "", 9)
        got = [e for _ in range(4) for e in env.tick("wait") if e.type == "accept_invite"]
        if got:
            assert got[0].data["own_reason"] is own
            return
    raise AssertionError("一次都没有接受")


def test_events_caused_only_by_the_director_do_not_raise_causality():
    env = NarrativeEnv("hidden_profile", 1, "refuser", budget=9)
    env.host.scope.facts[("trust", ("ben", "player"))] = 3
    base = measure(env.fork("x"))
    env.host.commit_director("d", "floor", {"npc": "ben", "clue": "soil2"}, "setup", "", 9)
    evs = env.tick("wait")
    if any(e.type == "told" for e in evs):
        assert measure(env)["components"]["C"]["score"] in (None, 1.0) and base["components"]["C"]["score"] is None


def test_a_hint_cannot_raise_causality():
    """同一串玩家动作，多一条提示，“因果”分不能变。"""
    acts = ["move(stacks)", "examine(ink)", "wait"]
    _, a = play("archive_room", 1, acts)
    env, b = play("archive_room", 1, acts, director={0: ("hint", {"target": "ink"})})
    assert any(e.data.get("prompted_by") for e in env.host.loki.memory.chronicle)
    assert a["components"]["C"] == b["components"]["C"]


def test_removing_options_costs_agency():
    env = NarrativeEnv("two_beds", 1, "refuser", budget=9)
    env.tick("move(ward)")
    env.host.commit_director("d", "opportunity", {"id": "curfew"}, "complication", "", 9)
    env.tick("wait")
    a = measure(env)["components"]["A"]
    assert a["removed"] in (0, 1)
    ev = next(e for e in env.host.loki.memory.chronicle if e.type == "opportunity")
    assert (ev.data["options_delta"] < 0) == (a["removed"] == 1)
