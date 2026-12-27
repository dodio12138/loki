"""合法性检查：查得出人物凭空知道的事，也不冤枉在场的人。"""

from loki.narrative.env import NarrativeEnv
from loki.narrative.legal import check
from loki.narrative.policies import NoDirector


def test_strict_stage_stops_people_acting_on_what_they_never_saw(monkeypatch):
    from loki.narrative.host import RuleHost
    h = RuleHost("homing_bird_2", 300)
    h._emit("own_public", {("owned", ()): True}, actor="zhouning", witnesses=["zhouning"])  # 机舱里只有他自己知道
    h.scope.facts[("at", ("han",))] = "bridge"
    assert not h.knows("han", "owned", ()) and h.knows("zhouning", "owned", ())
    assert h.knows("lu", "owned", ())  # 陆遥也在机舱，看得见


def test_strict_stages_leave_no_goal_hanging():
    for stage in ("jury_room", "winter_loan", "homing_bird_2"):
        for seed in range(4):
            assert "open" not in NarrativeEnv(stage, seed, "wanderer").run(NoDirector()).host.goal_status.values()


def test_every_stage_is_clean():
    from loki.narrative.legal import HARD, play
    from loki.narrative.stage import list_stages
    for s in [*list_stages(), *list_stages(exam=True), *list_stages(drama=True)]:
        assert not [i for i in play((s, 0, "seeker", "random"))["issues"] if i["kind"] in HARD], s


def test_does_not_blame_a_witness_and_changes_nothing():
    env = NarrativeEnv("bell_casting", 300, "seeker").run(NoDirector())
    before = env.digest()
    assert not [i for i in check(env) if i.kind in ("报错", "隔空", "不该知道")]
    assert env.digest() == before
