"""统一监督样本：编号不泄题、只用过去、引用都在输入里、划分冻结、能从宿主原样重跑。"""

import json

import pytest

from loki.training import sft
from loki.training.dataset import one_run
from loki.training.story_trace import StoryTrace
from tests.narrative.test_story_traces import trace


def story(**kw):
    return sft.story_rows(StoryTrace.model_validate(trace(**kw)), "train")


def ask(x):
    return x["messages"][1]["content"]


def ans(x):
    return json.loads(x["messages"][2]["content"])


@pytest.fixture(scope="module")
def host():
    return sft.host_run({"family": "archive_room", "seed": 0, "player": "seeker"})


def test_story_rows_pass_the_gate():
    rows = story()
    assert {x["task"] for x in rows} == {"story.causes", "story.belief", "story.order", "story.open", "story.next", "story.delta"}
    assert sft.problems(rows) == []


def test_ids_follow_display_order_not_the_true_order():
    # 夹具里 e4 最先讲，标注编号会直接暴露它其实是第四件
    x = next(x for x in story() if x["task"] == "story.order")
    assert "E1 船被吹走了" in ask(x)
    got = {ask(x).split("问：")[1]: ans(x)["first"] for x in story() if x["task"] == "story.order"}
    late = [a == max(q.split("，")[0].split(" 和 "), key=lambda i: int(i[1:])) for q, a in got.items()]
    assert any(late) and not all(late)  # 不能一律答后讲的那件


def test_next_event_only_sees_the_past():
    texts = [e["summary"] for e in sorted(trace()["events"], key=lambda e: e["order"])]
    for x in story():
        if x["task"] == "story.next":
            i = texts.index(ans(x)["event"]["text"])
            assert all(t in ask(x) for t in texts[:i]) and not any(t in ask(x) for t in texts[i:])


def test_annotator_opinions_and_future_beliefs_stay_out():
    for x in story():
        assert not any(w in json.dumps(x["messages"], ensure_ascii=False) for w in ("标注者的理由", "变化说明"))


def test_flashback_story_keeps_audience_beliefs_out_of_deltas():
    know = [{"after": "e5", "observer": "audience", "claim": "风是自然起的", "status": "knows"}]
    rows = [x for x in story(knowledge=know) if x["task"] == "story.delta"]
    assert not any(b["who"] == "读者" for x in rows for b in ans(x)["beliefs"])


def test_host_replay_matches_the_original_run(host):
    g = one_run({"family": "archive_room", "seed": 0, "player": "seeker"})["gold"][0]
    assert host["digest"] == g["provenance"]["final_digest"]
    assert sft.problems(host["rows"]) == []


def test_transition_target_is_what_really_changed(host):
    x = next(x for x in host["rows"] if x["task"] == "host.transition" and "- move player>stacks" in ask(x))
    assert ans(x)["state"]["at(player)"] == "stacks"


def test_legality_has_both_answers_and_no_guesswork(host):
    xs = [x for x in host["rows"] if x["task"] == "host.legal"]
    verbs = {ok: sorted(ask(x).split("提案：")[1].split("(")[0] for x in xs if ans(x)["legal"] is ok) for ok in (True, False)}
    assert xs and verbs[True] == verbs[False]  # 只看动词猜不出答案
    assert not any(ans(x)["reason"] in sft.OPAQUE for x in xs)


def test_short_ids_can_be_restored():
    view = {"events": [{"id": "actual:e0007"}], "projection": {"D": [{"refs": ["actual:e0002"]}]}}
    assert sft.short("依据:actual:e0007,actual:e0012；e00046") == "依据:e7,e12；e00046"
    assert sft.full_id("e7", view) == "actual:e0007" and sft.full_id("e2", view) == "actual:e0002"
    assert sft.full_id("e9", view) is None


def test_unregistered_story_is_refused():
    assert sft.frozen_splits(["oedipus_rex"]) == {"oedipus_rex": "train"}
    with pytest.raises(ValueError, match="没有登记"):
        sft.frozen_splits(["brand_new_story"])


def test_lineage_must_share_a_split(tmp_path, monkeypatch):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"stories": {"belling_the_cat": "test"}, "lineage": {"bell_cat": "belling_the_cat"}}))
    monkeypatch.setattr(sft, "SPLIT_FILE", f)
    with pytest.raises(ValueError, match="同源"):
        sft.frozen_splits(["belling_the_cat"])


def one(task="search.propose", user="e1 你好", target=None, split="train", family="f"):
    return sft.row(task, split, family, "x", {}, user, target or {"cites": ["e1"]})


@pytest.mark.parametrize("rows,why", [
    ([one(target={"cites": ["e2"]})], "不在输入里"),
    ([one(user="e12", target={"cites": ["e1"]})], "不在输入里"),
    ([one(user="e1 truth()=x")], "输入里出现"),
    ([one(), one(split="test")], "跨了划分"),
    ([one("story.next", "E1 甲\nE2 乙", {"event": {"text": "乙"}})], "已经写在输入里"),
])
def test_gate_catches(rows, why):
    assert any(why in p for p in sft.problems(rows))


def test_tidy_drops_contradictions_and_duplicates():
    a, b = one(user="e1 甲"), one(user="e1 甲", target={"cites": []})
    c, d = (one(user="e1 丙", target={"cites": ["e1"], "why": w}) for w in "xy")
    rows, drop = sft.tidy([a, b, c, d, one(user="e1 乙"), one(user="e1 乙")])
    assert len(rows) == 2 and drop == {"search.propose/答案冲突": 2, "search.propose/重复": 2}  # 只有理由不同的不算矛盾


def test_every_task_states_its_answer_format_without_real_ids():
    from loki.training.evaluate import CITE
    assert set(sft.FORMAT) == set(sft.GROUP_OF)
    assert not any(CITE.search(f) for f in sft.FORMAT.values())  # 格式说明里的编号会让“引用是否存在”失灵
    for x in story():
        assert ask(x).endswith(sft.FORMAT[x["task"]])
        assert set(ans(x)) <= set(__import__("re").findall(r'"(\w+)":', sft.FORMAT[x["task"]]))
