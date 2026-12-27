"""看弯和冲突的舞台：冲突之后故事还能继续，尺子只看读者看得见的事，盲选题配得公平。"""

import pytest

from loki.narrative import drama
from loki.narrative.env import NarrativeEnv
from loki.narrative.policies import RandomDirector
from loki.narrative.stage import list_stages, load_stage

DRAMA = list_stages(drama=True)


def test_drama_stages_stay_out_of_the_other_lists():
    assert len(DRAMA) == 2 and not set(DRAMA) & (set(list_stages()) | set(list_stages(exam=True)) | set(list_stages(blind=True)))


@pytest.mark.parametrize("stage", DRAMA)
def test_marks_name_real_events(stage):
    p, m = load_stage(stage), drama.MARKS[stage]
    known = {a.id for a in p.actions} | {c.kind for a in p.actions for c in a.cases} | {r.id for r in p.rules}
    assert not {x for k in m.values() for x in k} - known
    assert not set(m["up"]) & set(m["down"]) and set(m["clash"]) <= set(m["down"])


def test_shape_counts_turns_and_ignores_repeats():
    s = "homing_bird_2"
    assert drama.shape(s, []) == (0, 0)
    assert drama.shape(s, ["tells", "accuse", "accuse", "come_out", "grab_han", "step_down"]) == (3, 2)
    assert drama.shape(s, ["accuse", "make_peace", "accuse"]) == (1, 1)  # 同一种事再来一次不算


@pytest.mark.parametrize("stage", DRAMA)
def test_story_goes_on_after_a_clash_and_then_really_ends(stage):
    clash, went_on = set(drama.MARKS[stage]["clash"]), 0
    for seed in range(300, 320):
        env = NarrativeEnv(stage, seed, "seeker").run(RandomDirector(seed))
        types = [e.type for e in env.host.loki.memory.chronicle]
        first = next((i for i, t in enumerate(types) if t in clash), None)
        went_on += first is not None and any(t in drama.MARKS[stage]["up"] for t in types[first:])
        if stage == "homing_bird_2" and "air" in types:
            assert "repair" not in types[types.index("air"):]
        assert not env.host.faults
    assert went_on >= 5


def test_pairs_match_length_opening_and_ending():
    rows = [drama.play((s, x, "seeker", "random")) for s in DRAMA for x in range(7000, 7150)]
    text, key = drama.pairs(rows, each=2)
    assert len(key) == 4 and sum(v["high"] == "A" for v in key.values()) == 2
    for v in key.values():
        hi, lo = v[v["high"]], v["B" if v["high"] == "A" else "A"]
        assert abs(hi["lines"] - lo["lines"]) <= 1 and hi["bends"] + hi["clash"] - lo["bends"] - lo["clash"] >= 3
    assert not any(w in text for w in ("达成", "落空", "bends", "clash"))
