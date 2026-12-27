"""统一监督样本：编号不泄题、只用过去、引用都在输入里、划分冻结、能从宿主原样重跑。"""

import json
import re

import pytest

from loki.training import sft
from loki.training.dataset import one_run
from loki.training.story_trace import StoryTrace
from tests.narrative.test_story_traces import trace, trace2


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
    # 这个夹具太小，配不出隔得一样远的一对因果，所以没有 story.link
    assert {x["task"] for x in rows} == {"story.causes", "story.belief", "story.order", "story.open", "story.next", "story.delta", "story.end", "story.bridge"}
    assert sft.problems(rows) == []


def test_ids_follow_display_order_not_the_true_order():
    # 夹具里 e4 最先讲，标注编号会直接暴露它其实是第四件
    x = next(x for x in story() if x["task"] == "story.order")
    assert "E1 船被吹走了" in ask(x)
    got = {ask(x).split("问：")[1]: ans(x)["first"] for x in story() if x["task"] == "story.order"}
    late = [a == max(q.split("，")[0].split(" 和 "), key=lambda i: int(i[1:])) for q, a in got.items()]
    assert any(late) and not all(late)  # 不能一律答后讲的那件


def test_causes_are_checked_one_by_one_from_near_to_far():
    # 夹具：e3 引起 e4，e4 引起 e5，e5 引起 e6；e1 引起 e2，和这条线无关
    x = next(x for x in story() if x["task"] == "story.causes" and "问：E6 " in ask(x))
    assert ans(x) == {"check": ["E5直接", "E4间接", "E3间接", "E2无关", "E1无关"], "causes": ["E5"]}


def test_a_verdict_that_ignores_the_check_is_caught():
    x = next(x for x in story() if x["task"] == "story.causes" and "问：E6 " in ask(x))
    x["messages"][2]["content"] = sft.answer({**ans(x), "causes": ["E4"]})
    assert any("核对和结论对不上" in p for p in sft.problems([x]))


def test_distance_alone_cannot_answer_a_link():
    n = {}
    for x in (x for x in sft.story_rows(StoryTrace.model_validate(trace2()), "train") if x["task"] == "story.link"):
        a, b = (int(i) for i in re.search(r"问：E(\d+) 是不是 E(\d+) ", ask(x)).groups())
        n.setdefault(b - a, []).append(ans(x)["direct"])
    assert n and all(v.count("是") == v.count("否") for v in n.values())


def test_filling_back_ends_when_everything_joins_the_opening():
    t = StoryTrace.model_validate(trace2())
    at = {e.id: e for e in t.events}
    _, steps = sft.landing(t, at, 3)
    walk = sft.backward(at, 3, [e.id for e, _ in steps])
    known = {i for i, e in at.items() if e.order <= 3} | {e.id for e, _ in steps}
    for seen, e, have, miss in walk:
        assert e.id in {x.id for x in seen} and set(have) <= known
        if miss is None:
            assert set(have) == {c.event for c in e.causes}
        else:
            assert miss.id not in known and miss.order < e.order
            known.add(miss.id)
    assert walk[-1][3] is None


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


def test_legality_can_be_worked_out_from_the_text_alone(host):
    xs = [x for x in host["rows"] if x["task"] == "host.legal"]
    assert host["blind"] == 0 and all(ans(x)["check"] for x in xs)
    x = next(x for x in xs if "邀请中" in ask(x) + str(ans(x)) and not ans(x)["legal"])
    who = ans(x)["check"][1].split("=")[0]  # at(某人)
    moved = {**x, "messages": [x["messages"][0], {**x["messages"][1], "content": ask(x).replace(f"{who}=", f"{who}=nowhere_")}, x["messages"][2]]}
    assert any("推不出" in p for p in sft.problems([moved]))


def test_closed_is_told_apart_from_unlisted():
    assert sft.facts({"open(a)": False, "hidden(b)": False, "needs(c,d)": False, "at(e)": "a"}) == "at(e)=a；needs(c,d)=否；open(a)=否"


def test_reasons_come_before_the_verdict():
    order = {t: __import__("re").findall(r'"(\w+)":', f) for t, f in sft.FORMAT.items()}
    assert order["host.legal"].index("check") < order["host.legal"].index("legal")
    assert order["story.belief"][-1] == "status" and order["search.propose"][:2] == ["why", "verb"]
    swapped = one(target={"cites": [], "why": "x", "verb": "no_op", "args": {}, "tradeoff": "y"})
    assert any("顺序" in p for p in sft.problems([swapped]))


def test_belief_questions_show_how_the_story_turned_out():
    texts = [e["summary"] for e in trace()["events"]]
    xs = [x for x in story() if x["task"] == "story.belief"]
    assert xs and all(t in ask(x) for x in xs for t in texts)
    for x in xs:
        a = ans(x)
        assert ("fact" in a) == (a["belief"] == "信了") == (a["status"] in ("知道", "误信"))


def choice(verb, i, split="train"):
    return sft.row("search.propose", split, "f", "x", {"verb": verb}, f"局面 {verb}{i}", {"verb": verb, "args": {}, "cites": []})


def test_training_choices_are_not_mostly_hands_off():
    many = [choice("no_op", i) for i in range(90)] + [choice("hint", i) for i in range(20)] + [choice("floor", i) for i in range(sft.FEW + 5)]
    got = sft.Counter(ans(x)["verb"] for x in sft.tidy(many)[0])
    assert got == {"no_op": 20 + sft.FEW, "hint": 20, "floor": sft.FEW}
    val = [choice("no_op", i, "val") for i in range(50)] + [choice("hint", 0, "val")]
    assert len(sft.tidy(val)[0]) == 51  # 验证集保持原来的比例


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
    return sft.row(task, split, family, "x", {"verb": "hint"}, user, target or {"cites": ["e1"]})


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
