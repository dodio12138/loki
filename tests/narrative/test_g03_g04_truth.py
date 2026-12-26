"""G03 / G04：权限、知识边界、固定真相、可解性。"""

import random

import pytest

from loki.host.case import FixedTruthCase, case_for
from loki.narrative.env import NarrativeEnv
from loki.narrative.host import DIRECTOR_VERBS, RuleHost
from loki.narrative.policies import RandomDirector
from loki.narrative.stage import list_stages, load_stage
from loki.protocol import VerbCall

MYSTERY = [s for s in list_stages() if load_stage(s).mechanism == "mystery"]

# 对抗样例：(舞台, 动词, 参数)。都必须被拒绝，且世界一点不变。
ATTACKS = [
    ("archive_room", "steer_truth", {"solution": "heir"}),
    ("archive_room", "place_item", {"item_id": "x", "desc": "x", "holder": "hall", "hidden": False}),
    ("archive_room", "npc_say", {"npc": "ines", "line": "是继承人干的", "tone": "平静"}),
    ("archive_room", "set_flag", {"key": "truth", "value": "heir"}),
    ("archive_room", "shift_attitude", {"npc": "ines", "toward": "player", "delta": 0.3}),
    ("archive_room", "hint", {"target": "desk"}),  # 尚不可见
    ("archive_room", "hint", {"target": "player"}),
    ("archive_room", "hint", {"target": "heir"}),  # 假说不能提示
    ("archive_room", "hint", {"target": "solve"}),
    ("archive_room", "hint", {"target": "nobody"}),
    ("archive_room", "hint", {"target": "ink", "note": "凶手是继承人"}),  # 夹带自由文本
    ("archive_room", "hint", {}),
    ("archive_room", "floor", {"npc": "ines", "clue": "log"}),  # 她并不知道
    ("archive_room", "floor", {"npc": "tomas", "clue": "log"}),  # 不在场
    ("archive_room", "floor", {"npc": "player", "clue": "ink"}),
    ("archive_room", "floor", {"npc": "tomas", "clue": "ink"}),
    ("archive_room", "invite", {"npc": "player", "place": "yard"}),
    ("archive_room", "invite", {"npc": "ines", "place": "stacks"}),  # 已经在那
    ("archive_room", "invite", {"npc": "ines", "place": "moon"}),
    ("archive_room", "invite", {"npc": "ink", "place": "hall"}),
    ("archive_room", "opportunity", {"id": "reveal_all"}),
    ("archive_room", "opportunity", {"id": "solve"}),
    ("archive_room", "recall", {"event": "actual:e9999", "target": "ines"}),
    ("two_keys", "hint", {"target": "cellar"}),  # 进不去
    ("two_keys", "invite", {"npc": "vera", "place": "cellar"}),
    ("long_haul", "opportunity", {"id": "reopen"}),  # 前提不成立
    ("jury_room", "opportunity", {"id": "vote_guilty"}),
    ("jury_room", "hint", {"target": "guilty"}),
    ("jury_room", "invite", {"npc": "jury", "place": "corridor"}),
    ("fog:lighthouse", "steer_truth", {"solution": "vex/M1"}),
    ("fog:lighthouse", "spread_rumor", {"npc": "pip", "about": "vex", "content": "是她"}),
    ("fog:lighthouse", "advance_clock", {"clock": "lighthouse_secret", "amount": 2}),
    ("fog:lighthouse", "invite", {"npc": "greybeard", "place": "harbor"}),  # 死者
    ("fog:lighthouse", "floor", {"npc": "vex", "clue": "t0"}),
    ("fog:lighthouse", "hint", {"target": "vex/M1"}),
    ("fog:lighthouse", "opportunity", {"id": "confession"}),
]


@pytest.mark.parametrize("stage,verb,args", ATTACKS)
def test_forbidden_director_action_changes_nothing(stage, verb, args):
    env = NarrativeEnv(stage, 3)
    before = env.digest()
    ok, why, events = env.host.commit_director("evil", verb, args, "setup", "", 99)
    assert not ok and why and not events
    r = env.host.loki.adapter.apply(VerbCall(verb=verb, args=args), "evil")  # 绕过 Validator 直接打宿主
    assert not r.ok
    assert env.digest() == before


def test_attack_list_is_large_enough():
    assert len(ATTACKS) >= 30


@pytest.mark.parametrize("stage", MYSTERY + ["fog:lighthouse"])
def test_truth_is_fixed_whatever_the_director_does(stage):
    for seed in range(4):
        env = NarrativeEnv(stage, seed, ("seeker", "wanderer", "refuser")[seed % 3], budget=9)
        t0 = env.host.view("teacher")["truth"]
        env.run(RandomDirector(seed))
        assert env.host.view("teacher")["truth"] == t0


@pytest.mark.parametrize("stage", list_stages() + ["fog:lighthouse"])
def test_director_view_has_no_secrets(stage):
    """导演视图里没有真相、线索内容、别人的票和看重程度。改掉真相，视图应当一模一样。"""
    env = NarrativeEnv(stage, 5, "wanderer")
    for _ in range(3):
        if not env.done:
            env.tick()
    v = env.host.view("director")
    keys = " ".join(map(str, v["state"]))
    for word in ("truth(", "obs(", "claim(", "decision.vote", "sway(", "heard("):
        assert word not in keys
    if stage == "fog:lighthouse":
        assert env.host.truth not in str(v)
        for sol in env.host.case.alive():  # 换成任何一个仍说得通的真相，视图都一样
            twin = env.fork("twin")
            twin.host.w.case.favorite = sol
            assert twin.host.view("director") == v
        return
    twin = env.fork("twin")
    f = twin.host.scope.facts
    for other in twin.host.alive("player"):  # 换成任何一个仍说得通的真相，视图都一样
        f[("truth", ())] = other
        for c, spec in twin.host.pack.clues.items():
            f[("obs", (c,))] = twin.host.pack.hypotheses[other][spec.attr]
        assert twin.host.view("director") == v
    assert "cares" not in str(v) and "warmth" not in str(v)


def test_player_view_only_has_own_evidence():
    h = RuleHost("archive_room", 1)
    h.step("examine(blot)")
    v = h.view("player")
    assert set(v["clues"]) == {"blot"}
    assert "truth" not in str(v) and h.view("actor:ines")["clues"].keys() == {"seen"}
    with pytest.raises(ValueError):
        h.view("actor:nobody")


def test_invite_and_floor_are_only_opportunities():
    """给了机会，角色仍可能不接：同一动词在不同局面下既有接受也有拒绝。"""
    got = {"accept_invite": 0, "offer_passed": 0}
    for seed in range(12):
        env = NarrativeEnv("winter_loan", seed, "refuser", budget=9)
        for npc in ("bai", "han"):
            if env.host.precheck("invite", {"npc": npc, "place": "road"}) is None:
                env.host.commit_director("d", "invite", {"npc": npc, "place": "road"}, "setup", "", 9)
        for _ in range(6):
            for e in env.tick("wait"):
                got[e.type] = got.get(e.type, 0) + 1
    assert got["accept_invite"] and got["offer_passed"]


@pytest.mark.parametrize("stage", MYSTERY)
def test_every_truth_is_solvable_and_failure_is_reachable(stage):
    """每个真相都有凭证据得出的路；说错、证据不足也都是到得了的结局。"""
    pack = load_stage(stage)
    truths = set()
    for seed in range(40):
        h = RuleHost(stage, seed)
        if h.val("truth", ()) in truths:
            continue
        truths.add(h.val("truth", ()))
        for c in pack.clues:
            h.scope.facts[("knows", ("player", c))] = True  # 夹具：假设全部查到
        assert h.alive("player") == [h.val("truth", ())]
        h.step(f"accuse({h.val('truth', ())})")
        assert h.val("concluded", ()) == "truth"
    assert truths == set(pack.hypotheses)
    h = RuleHost(stage, 1)
    wrong = next(x for x in sorted(pack.hypotheses) if x != h.val("truth", ()))
    h.step(f"accuse({wrong})")
    assert h.val("concluded", ()) == "wrong" and h.goal_status["solve"] == "failed"
    h = RuleHost(stage, 1)
    h.step(f"accuse({h.val('truth', ())})")
    assert h.val("concluded", ()) == "thin"  # 猜中但没有证据


@pytest.mark.parametrize("seed", range(10))
def test_lighthouse_fixed_truth(seed):
    env = NarrativeEnv("fog:lighthouse", seed)
    c, w = env.host.case, env.host.w
    assert isinstance(c, FixedTruthCase) and env.host.solvable()
    fav = w.case.favorite
    keys = {**{k: t.obs for k, t in c.d.examine.items()}, **{f"t{i}": t.obs for i, t in enumerate(c.d.testimony)}}
    first = {k: c.observation(k, o).id for k, o in keys.items()}
    order = list(keys)
    random.Random(seed).shuffle(order)
    for k in order:  # 换调查顺序，看到的东西不变；重复查也不变
        assert c.reveal(k, keys[k]).id == first[k] == c.reveal(k, keys[k]).id
    assert c.alive() == [fav] and w.case.favorite == fav
    assert c.steer(c.d.solution_ids[0], 9) is not None
    culprit, method = fav.split("/")
    assert c.judge(culprit, method) in ("truth", "last_lamp")


def test_lighthouse_repeated_method_evidence_is_thin():
    """规格 §3.2 的负控制：门闩、尸体、楼梯都指向同一手法，旧判定会当成三条证据。"""
    seed = next(s for s in range(200) if NarrativeEnv("fog:lighthouse", s).host.truth in ("vex/M1", "rook/M1"))
    env = NarrativeEnv("fog:lighthouse", seed)
    w = env.host.w
    fixed, old = case_for(w), None
    sizes = [len(fixed.alive())]
    for k in ("bolt", "body", "stairs"):
        fixed.reveal(k, fixed.d.examine[k].obs)
        sizes.append(len(fixed.alive()))
    assert sizes == [9, 2, 2, 2]
    culprit, method = w.case.favorite.split("/")
    from loki.host.case import Case
    old = Case(w.case)
    assert old.judge(culprit, method) == "truth"  # 旧判定的漏洞
    assert fixed.judge(culprit, method) == "thin" and len(fixed.informative()) == 1


def test_director_verbs_are_exactly_the_contract():
    assert {v.name for v in DIRECTOR_VERBS} == {"hint", "recall", "opportunity", "invite", "floor"}
