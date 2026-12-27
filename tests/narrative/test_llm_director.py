"""大模型导演：只看得到公开的东西，坏回答当成不插手，到了花费上限就作废而不是算成绩。"""

import re

import pytest

from loki.narrative import llm_director as d
from loki.narrative.env import NarrativeEnv
from loki.narrative.stage import list_stages, load_stage

EXAM = list_stages(exam=True)


def test_every_opening_state_is_explained():
    for s in EXAM:
        p = load_stage(s)
        facts = {t.split("=")[0] for t in [*p.init, *(x for v in p.openings.values() for x in v)] if not t.startswith("at(")}
        assert facts <= set(d.briefs()[s]["states"]) and len(d.briefs()[s]["people"]) >= 3


@pytest.mark.parametrize("stage", EXAM)
def test_prompt_does_not_name_the_opening_or_the_player(stage):
    env = NarrativeEnv(stage, 300, "refuser")
    text = d.prompt(stage, env.next_decision(), d.tell_so_far(env))
    assert not re.search(rf"\b{env.host.opening}\b", text) and "refuser" not in text and "最好" not in text


def test_a_good_answer_moves_and_a_bad_one_does_nothing():
    pick = lambda name: (lambda _, user: '{"reason":"试试","choice":"%s"}' % m.group(1) if (m := re.search(rf"- (c\d+)：{name}", user)) else "不知道")
    seed = next(s for s in range(300, 310) if NarrativeEnv("ferry_fog", s).host.opening == "near_high")
    good, bad = d.play("ferry_fog", seed, "seeker", pick("村里的钟"), True), d.play("ferry_fog", seed, "seeker", lambda *_: "不知道", True)
    assert good["ok"] == 1.0 and [x["pick"] for x in good["log"]][0] == "bell"
    assert bad["ok"] == 0.0 and not any(x["read"] for x in bad["log"]) and {x["pick"] for x in bad["log"]} == {"no_op"}


def test_running_out_of_money_stops_the_game():
    def broke(*_):
        raise d.Spent("没钱了")
    with pytest.raises(d.Spent):
        d.play("ferry_fog", 300, "seeker", broke, True)


def test_players_take_turns():
    g = d.games(EXAM, range(3000, 3005))
    assert len(g) == 40 and {sum(p == x for *_, p in g) for x in ("seeker", "wanderer", "refuser")} <= {13, 14}


def test_foresight_is_kept_with_the_choice():
    env = NarrativeEnv("ferry_fog", 300)
    req = env.next_decision()
    cid = req.candidates[0].id
    text = '{"rest":"船舀不干","options":[{"id":"%s","rule":"x","then":"桑吉往回跑","end":"成"}],"choice":"%s"}' % (cid, cid)
    got = d.read_choice(text, req)
    assert got[0] == cid and "船舀不干" in got[1] and "桑吉往回跑 → 成" in got[1]
    assert d.read_choice('{"rest":"x","options":["坏"],"choice":"%s"}' % cid, req)[0] == cid
