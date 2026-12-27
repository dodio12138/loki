"""写故事的脚本：题面和训练时一字不差，坏回答不收，悬念账本照回答更新。"""

import json

from loki.training import sft, sft_write as w
from loki.training.story_trace import StoryTrace
from tests.narrative.test_story_traces import trace2


def test_question_is_exactly_the_training_question():
    x = next(x for x in sft.story_rows(StoryTrace.model_validate(trace2()), "val") if x["task"] == "story.next" and "\nD1 " in x["messages"][1]["content"])
    lines = x["messages"][1]["content"].split("\n")
    events = [y.split(" ", 1)[1] for y in lines if y.startswith("E")]
    open_ = dict(y.split(" ", 1) for y in lines if y.startswith("D"))
    assert w.question(events, open_) == x["messages"][1]["content"] and w.SYSTEM == sft.SYSTEM


def test_ledger_follows_the_answers_and_bad_ones_are_refused():
    s = w.Story({"events": ["甲来了"], "open": ["谁干的？"]})
    say = lambda text, **kw: json.dumps({"event": {"text": text}, "because": [], "closes": [], "opens": [], **kw}, ensure_ascii=False)
    assert w.parse("{", s.events) is None and w.parse(say("甲来了"), s.events) is None
    s.take(w.parse(say("乙认了", because=["E1", "E9"], closes=["D1"], opens=["为什么？"]), s.events), 2)
    assert s.events == ["甲来了", "乙认了"] and s.open == {"D2": "为什么？"}
    assert s.log[0]["bad_refs"] == ["E9"] and s.log[0]["closed"] == ["谁干的？"]
