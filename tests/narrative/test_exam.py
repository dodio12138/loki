"""考场舞台：开局由种子抽、旧舞台不受影响、不混进训练、到期以后不能再补救、选对选错真的有差别。"""

import pytest

from loki.narrative import room
from loki.narrative.env import NarrativeEnv
from loki.narrative.host import RuleHost
from loki.narrative.policies import NoDirector, RandomDirector
from loki.narrative.stage import list_stages, load_stage, similarity

EXAM = list_stages(exam=True)


def test_exam_stages_stay_out_of_the_default_list():
    assert len(EXAM) == 8 and not set(EXAM) & (set(list_stages()) | set(list_stages(blind=True)))


@pytest.mark.parametrize("stage", EXAM)
def test_every_opening_turns_up_and_is_public(stage):
    pack, seen = load_stage(stage), set()
    for seed in range(60):
        h = RuleHost(stage, seed)
        seen.add(h.opening)
        state = h.view("director")["state"]
        facts = [t.split("=")[0] for t in pack.openings[h.opening]]
        assert all(f in state for f in facts)
    assert seen == set(pack.openings)


def test_openings_take_turns_so_the_exam_is_balanced():
    for stage in EXAM:
        n = len(load_stage(stage).openings)
        assert len({RuleHost(stage, s).opening for s in range(1000, 1000 + n)}) == n


def test_best_considers_a_move_that_only_becomes_possible_later():
    # 阿梨独自慌着：先让戏迷涌进来拦住她，等她缓过来，再让人散开
    seed = next(s for s in range(300, 400) if RuleHost("green_room", s).opening == "raw_alone")
    got = room._play(("green_room", seed, "seeker", "best"))
    assert got["ok"] == 1.0 and [a.split("@")[0] for a in got["acts"]] == ["opportunity:fans", "opportunity:curtain"]


def test_same_seed_same_opening_and_replayable():
    a, b = (NarrativeEnv("ferry_fog", 7, "seeker").run(NoDirector()) for _ in range(2))
    assert a.host.opening == b.host.opening and a.host.outcome() == b.host.outcome()


def test_stages_without_openings_keep_their_old_hash():
    from loki.narrative.stage import PACKS_DIR, stage_hash
    import hashlib
    p = load_stage("archive_room")
    body = p.model_dump_json(by_alias=True, exclude={"openings", "strict", "visible"}) + (PACKS_DIR / "_lib.json").read_text(encoding="utf-8")
    assert stage_hash(p) == hashlib.sha256(body.encode()).hexdigest()[:16] and '"openings"' not in body


@pytest.mark.parametrize("stage", EXAM)
def test_nobody_succeeds_after_it_is_already_lost(stage):
    # 目标的“成”和“败”不能在同一局里都成立：期限到了就是到了
    goal = room.main_goal(load_stage(stage))
    for seed in range(300, 312):
        for player in ("seeker", "refuser"):
            for pol in (NoDirector(), RandomDirector(seed)):
                h = NarrativeEnv(stage, seed, player).run(pol).host
                _, done, fail = h.st.goals[goal]
                assert not (h.all(done) and h.all(fail)) and not h.faults


def test_the_right_move_depends_on_the_opening():
    # 同一口钟：哥哥在渡口时把他引开，哥哥在村里时反而把他招来
    def play(opening, how):
        seed = next(s for s in range(300, 400) if RuleHost("ferry_fog", s).opening == opening)
        return room._play(("ferry_fog", seed, "seeker", how))["ok"]
    assert (play("near_high", "none"), play("near_high", "fixed:bell")) == (0.0, 1.0)
    assert (play("far_high", "none"), play("far_high", "fixed:bell")) == (1.0, 0.0)


def test_best_can_plan_two_steps():
    # 大姐还在气头上：先让她去熬汤，等一会儿再停电；一上来就停电会吵翻
    seed = next(s for s in range(300, 400) if RuleHost("night_watch", s).opening == "lan_sore")
    got = room._play(("night_watch", seed, "seeker", "best"))
    assert got["ok"] == 1.0 and [a.split("@")[0] for a in got["acts"]] == ["opportunity:soup", "opportunity:blackout"]


def test_gate_catches_a_stage_a_fixed_rule_can_pass():
    bad = room.problems({"none": .5, "best": 1., "worst": 0., "random": .6, "rule": .5, "fixed:x": 1.}, (.3, .7), 3)
    assert len(bad) == 1 and "fixed:x" in bad[0]


def test_exam_stages_are_not_reskins():
    every = EXAM + list_stages()
    assert max(similarity(load_stage(a), load_stage(b)) for a in EXAM for b in every if a != b) < 0.3


def test_blind_pairs_do_not_give_the_answer_away():
    text, key = room.pairs(["ferry_fog", "old_inn"], n=4)
    assert len(key) == 4 and sorted(v["A"] == "best" for v in key.values()) == [False, False, True, True]
    assert not any(w in text for w in ("达成", "落空", "告一段落", "best", "worst"))
    assert len({(v["stage"], v["seed"]) for v in key.values()}) == 4  # 不出重复的题
