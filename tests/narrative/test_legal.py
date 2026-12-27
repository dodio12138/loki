"""合法性检查：查得出人物凭空知道的事，也不冤枉在场的人。"""

from loki.narrative.env import NarrativeEnv
from loki.narrative.legal import check
from loki.narrative.policies import NoDirector


def test_flags_acting_on_what_happened_elsewhere():
    # 归鸟号里陆遥在机舱，舰桥上当众说的话他不在场，却照着做了：这是已知的硬伤，查得出来才算数
    env = NarrativeEnv("homing_bird_2", 302, "seeker").run(NoDirector())
    assert any(i.kind == "不该知道" and i.who == "lu" for i in check(env))


def test_does_not_blame_a_witness_and_changes_nothing():
    env = NarrativeEnv("bell_casting", 300, "seeker").run(NoDirector())
    before = env.digest()
    assert not [i for i in check(env) if i.kind in ("报错", "隔空", "不该知道")]
    assert env.digest() == before
