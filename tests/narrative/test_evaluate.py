"""评测和训练脚本里不需要显卡的部分：标准答案满分、坏输出不崩、续跑不重不漏、只对回答计损失。"""

import json

import pytest

from loki.training import evaluate as ev, sft, sft_run as run
from loki.training.story_trace import StoryTrace
from tests.narrative.test_story_traces import trace2


@pytest.fixture(scope="module")
def rows():
    host = sft.host_run({"family": "archive_room", "seed": 0, "player": "seeker"})["rows"]
    prov = {"also_ok": ["c2"]}
    extra = [sft.row("search.choose", "val", "f", "x", prov, "候选：\n  c0 [-] 不干预\n  c1 [L1] 甲\n  c2 [L1] 乙", {"candidate_id": "c1", "cites": []}),
             sft.row("search.propose", "val", "f", "x", prov, "e1 甲", {"verb": "hint", "args": {"target": "a"}, "cites": ["e1"]}),
             sft.row("host.qa", "val", "f", "x", {}, "E1 甲\n问：谁？\n选项：甲、乙", {"answer": "乙"}),
             sft.row("host.effect", "val", "f", "x", {}, "目标：a(b) open 利害1\n局面", {"follow": "always", "goals": {"a": ["open", "satisfied"]}})]
    return [*sft.story_rows(StoryTrace.model_validate(trace2()), "val"), *host, *extra]


def gold(rows):
    return {x["id"]: x["messages"][2]["content"] for x in rows}


def test_every_task_has_a_judge(rows):
    assert set(ev.JUDGE) == set(sft.GROUP_OF) == {x["task"] for x in rows}


def test_gold_answers_get_full_marks(rows):
    r = ev.report(rows, gold(rows))
    assert r["overall"] == 1.0
    assert all(v[k] == 1.0 for v in r["tasks"].values() for k in ("score", "clean", "parsed"))
    assert all(v.get("cites_real", 1.0) == 1.0 for v in r["tasks"].values())


@pytest.mark.parametrize("bad", ["", "不知道", "{", "[]", "null", '{"causes": 3, "open": {}, "state": [], "goals": 1, "because": "e1", "event": [], "beliefs": [1]}'])
def test_garbage_scores_low_and_never_crashes(rows, bad):
    r = ev.report(rows, {x["id"]: bad for x in rows})
    assert r["overall"] < 0.35


def test_missing_answers_count_as_wrong(rows):
    r = ev.report(rows, {})
    assert r["overall"] == 0.0 and sum(v["missing"] for v in r["tasks"].values()) == len(rows)


def test_parse_accepts_wrapping_but_marks_it_unclean():
    assert ev.parse('<think>{"a":0}</think>好的 {"a": 1} 完') == {"a": 1}
    assert not ev.clean('好的 {"a": 1}') and ev.clean('<think>\n\n</think>\n{"a": 1}')


def test_invented_citations_are_caught(rows):
    x = next(x for x in rows if x["task"] == "story.causes")
    assert ev.judge(x, '{"causes":["E99"]}')["cites_real"] == 0.0


def test_far_causes_expose_the_previous_event_habit():
    x = sft.row("story.causes", "val", "f", "x", {}, "E1 a\nE2 b\nE3 c\nE4 d\n问：E4 的直接原因是哪几件？", {"check": ["E3直接", "E2无关", "E1直接"], "causes": ["E3", "E1"]})
    habit = ev.judge(x, '{"check":["E3直接","E2间接"],"causes":["E3"]}')
    assert round(habit["score"], 2) == 0.67 and habit["far"] == 0.0 and round(habit["check"], 2) == 0.33
    assert ev.judge(x, '{"causes":[{"id":"E3","role":"直接造成"},{"id":"E1","role":"给了动机"}]}')["score"] == 1.0  # 旧模型的写法


def test_link_questions_stay_out_of_the_total():
    q = [sft.row("host.qa", "val", "f", "x", {}, "问：谁\n选项：甲、乙", {"answer": "甲"}), sft.row("story.link", "val", "f", "x", {}, "E1 a\nE2 b\n问：E1 是不是 E2 的直接原因？", {"direct": "是"})]
    r = ev.report(q, {q[0]["id"]: '{"answer":"甲"}', q[1]["id"]: '{"direct":"否"}'})
    assert r["overall"] == 1.0 and r["tasks"]["story.link"]["score"] == 0.0


def test_co_optimal_choice_is_right(rows):
    x = next(x for x in rows if x["task"] == "search.choose")
    assert [ev.judge(x, json.dumps({"candidate_id": c}))["score"] for c in ("c0", "c1", "c2")] == [0.0, 1.0, 1.0]


def test_co_optimal_proposal_is_right():
    x = sft.row("search.propose", "val", "f", "x", {"also_calls": [["floor", {"npc": "a"}]]}, "e1", {"verb": "hint", "args": {"target": "b"}, "cites": []})
    score = lambda v, a: ev.judge(x, json.dumps({"verb": v, "args": a}))["score"]
    assert (score("hint", {"target": "b"}), score("floor", {"npc": "a"}), score("floor", {"npc": "b"}), score("no_op", {})) == (1.0, 1.0, 0.0, 0.0)


def test_legality_shows_whether_the_evidence_was_copied_right(rows):
    x = next(x for x in rows if x["task"] == "host.legal" and not json.loads(x["messages"][2]["content"])["legal"])
    w = json.loads(x["messages"][2]["content"])
    s = ev.judge(x, json.dumps({**w, "check": []}, ensure_ascii=False))
    assert s["check"] == 0.0 and s["score"] == 1.0


def test_differing_from_the_original_story_is_not_an_error(rows):
    x = next(x for x in rows if x["task"] == "story.next")
    s = ev.judge(x, json.dumps({"event": {"type": "wait", "actor": None, "text": "谁也没动"}, "because": ["E1"], "closes": [], "opens": []}))
    assert s["score"] == 1.0 and s["like_original_type"] == 0.0


def test_big_family_does_not_drown_a_small_one():
    q = [sft.row("host.qa", "val", f, "x", {}, f"问：{i}\n选项：甲、乙", {"answer": "甲"}) for i, f in enumerate(["big"] * 9 + ["small"])]
    r = ev.report(q, {x["id"]: '{"answer":"甲"}' if x["family"] == "big" else '{"answer":"乙"}' for x in q})
    assert r["tasks"]["host.qa"]["score"] == 0.5


def test_shallow_baselines_run(rows):
    for p in (ev.majority(rows, rows), ev.surface(rows)):
        assert 0 < ev.report(rows, p)["overall"] < 1


# ---------------------------------------------------------------- 训练脚本


class Tok:
    """一个字一个编号的假分词器。"""

    pad_token_id = 0

    def apply_chat_template(self, ms, tokenize, add_generation_prompt, enable_thinking):
        assert not tokenize and add_generation_prompt and not enable_thinking
        return "".join(f"<{m['role']}>{m['content']}" for m in ms) + "<assistant>"

    def __call__(self, text, add_special_tokens):
        assert not add_special_tokens
        return {"input_ids": [ord(c) for c in text]}


def test_only_the_answer_is_learned(rows):
    x = rows[0]
    e = run.encode(Tok(), x, 10**6)
    learned = "".join(chr(t) for t in e["labels"] if t != run.IGNORE)
    assert learned == x["messages"][2]["content"] + run.END
    assert "".join(map(chr, e["input_ids"])).endswith("<assistant>" + learned)
    assert run.encode(Tok(), x, 20) is None  # 超长不截断


def test_padding_is_ignored():
    b = run.pad([{"input_ids": [5, 6, 7], "labels": [-100, 6, 7]}, {"input_ids": [8], "labels": [8]}], 0)
    assert b == {"input_ids": [[5, 6, 7], [8, 0, 0]], "attention_mask": [[1, 1, 1], [1, 0, 0]], "labels": [[-100, 6, 7], [8, -100, -100]]}


def test_plan_is_repeatable_and_respects_shares():
    src = ["story"] * 30 + ["host"] * 300 + ["search"] * 100
    sh = run.shares(src, 0.4)
    assert abs(sum(sh.values()) - 1) < 1e-9 and abs(sh["host"] / sh["search"] - 3) < 1e-9
    a = run.plan(src, 4000, sh, 0)
    assert a == run.plan(src, 4000, sh, 0) != run.plan(src, 4000, sh, 1)
    assert a[:1000] == run.plan(src, 1000, sh, 0)  # 续跑时前面的顺序不变
    assert abs(sum(src[i] == "story" for i in a) / 4000 - 0.4) < 0.03
    seen = [a.count(i) for i in range(30)]
    assert max(seen) - min(seen) <= 1  # 轮着来，不偏心


def test_fewer_stories_is_a_nested_subset_and_leaves_the_rest_alone():
    rows = [{"task": "story.next", "family": f"s{i}"} for i in range(10) for _ in range(3)] + [{"task": "host.qa", "family": "h"}] * 5
    fams = lambda n: {x["family"] for x in run.some_stories(rows, n) if x["family"] != "h"}
    assert len(fams(3)) == 3 and fams(3) < fams(6) and run.some_stories(rows, None) == rows
    assert sum(x["family"] == "h" for x in run.some_stories(rows, 3)) == 5
    with pytest.raises(ValueError):
        run.some_stories(rows, 11)


def test_single_source_recipe_needs_no_share():
    assert run.shares(["host"] * 3, 0.4) == {"host": 3.0}


def test_learning_rate_warms_up_and_ends_at_zero():
    r = [run.rate(i, 100, 1.0, 10) for i in range(101)]
    assert r[0] == 0.1 and max(r) == 1.0 and r[100] == 0.0 and r[10:] == sorted(r[10:], reverse=True)


def test_resume_skips_answered_and_drops_a_half_written_line(tmp_path):
    f = tmp_path / "p.jsonl"
    f.write_text('{"id":"a","output":"1"}\n{"id":"b","outp')
    assert [x["id"] for x in run.todo([{"id": i} for i in "abc"], f)] == ["b", "c"]
    assert f.read_text() == '{"id":"a","output":"1"}\n'


def test_resume_refuses_a_different_setup(tmp_path):
    run.settle_config(tmp_path / "r", {"lr": 1})
    run.settle_config(tmp_path / "r", {"lr": 1})
    with pytest.raises(SystemExit, match="另一种配置"):
        run.settle_config(tmp_path / "r", {"lr": 2})


def test_interrupted_rename_still_leaves_a_checkpoint(tmp_path):
    assert run.last_checkpoint(tmp_path) is None
    (tmp_path / "last.old").mkdir()
    (tmp_path / "last.old" / "state.pt").write_text("x")
    assert run.last_checkpoint(tmp_path) == tmp_path / "last.old"
