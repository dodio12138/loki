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


def test_plan_questions_are_exactly_the_training_questions():
    rows = sft.story_rows(StoryTrace.model_validate(trace2()), "val")
    pick = lambda text, c: [y.split(" ", 1)[1] for y in text.split("\n") if y[0] == c and y[1:2].isdigit()]
    end = next(x["messages"][1]["content"] for x in rows if x["task"] == "story.end")
    assert w.ask_end(pick(end, "E"), {f"D{i}": t for i, t in enumerate(pick(end, "D"), 1)}) == end
    gap = next(x["messages"][1]["content"] for x in rows if x["task"] == "story.bridge")
    assert w.ask_gap(pick(gap, "E"), pick(gap, "F"), int(gap.split("问：F")[1].split(" ")[0]) - 1) == gap


def test_plan_fixes_the_ending_then_fills_back_until_it_joins_the_opening():
    asked, told = [], iter([
        '{"steps":[{"closes":["D1"],"text":"乙当众认罪"}]}',
        "不是 JSON",
        '{"have":[],"lack":"是","event":{"text":"甲拿出了丢失的信件"}}',
        '{"have":["E1"],"lack":"否"}', '{"have":["F1"],"lack":"否"}'])
    s = w.write_plan(lambda q: asked.append(q) or next(told), {"events": ["老人死在屋里"], "open": ["谁干的？", "信去哪了？"]}, 5)
    assert s["events"] == ["老人死在屋里", "甲拿出了丢失的信件", "乙当众认罪"]
    assert s["open"] == ["信去哪了？"] and s["loose"] == [] and len(s["junk"]) == 1
    assert ["问：F1 " in q for q in asked[1:]] == [True, True, True, False]  # 补上的那件先查，再回到结局


def test_plan_stops_at_the_limit_and_says_what_is_loose():
    n = iter("甲乙丙丁戊己庚辛壬癸")
    say = lambda q: '{"steps":[{"closes":[],"text":"结局到了"}]}' if "story.end" in q else '{"have":[],"lack":"是","event":{"text":"%s"}}' % (next(n) * 4)
    s = w.write_plan(say, {"events": ["开头"], "open": ["？"]}, 4)
    assert len(s["events"]) == 5 and s["events"][-1] == "结局到了" and len(s["loose"]) == 4


def test_near_copies_are_refused():
    assert w.same("县令亲自到当铺查账，小满说明账册来历。", "县令再次到当铺查账，小满说明账册来历。") and not w.same("沈九交出账册", "县令离开当铺")
