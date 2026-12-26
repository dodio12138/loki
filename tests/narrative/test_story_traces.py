"""Story Trace：检查程序、转训练样本、按故事划分、不泄漏标注者的评价。夹具是自编的小故事。"""

import json

import pytest

from loki.training.story_data import build, habit, write, decision_rows, split_stories, understanding_rows
from loki.training.story_trace import StoryTrace, check


def ev(i, told, typ, a, b, s, causes=(), exo=False):
    return {"id": f"e{i}", "order": i, "told": told, "type": typ, "actor": a, "target": b, "summary": s,
            "causes": [{"event": f"e{c}", "kind": k} for c, k in causes], "witnesses": [], "exogenous": exo}


def trace(**kw):
    alt = lambda t, au, be, v: {"text": t, "authority": au, "because": be, "change": "变化说明", "versus_actual": v, "reason": "标注者的理由"}  # noqa: E731
    d = {
        "schema_version": "story-trace/1", "story_id": "borrowed_boat", "title": "借船", "mechanism": "reciprocity",
        "source": {"work": "自编", "author": "本项目", "published": "2026", "public_domain_basis": "自编夹具"},
        "actors": [{"id": "an", "name": "阿南", "goals": []}, {"id": "lu", "name": "老陆", "goals": []}],
        "events": [ev(1, 2, "ask", "an", "lu", "阿南向老陆借船", exo=True), ev(2, 3, "promise", "an", "lu", "阿南答应天黑前还", [(1, "causes")]),
                   ev(3, 4, "accident", None, None, "起了大风", exo=True), ev(4, 1, "fail", "an", None, "船被吹走了", [(3, "causes")]),
                   ev(5, 5, "break", "an", "lu", "天黑了船没还", [(4, "causes")]), ev(6, 6, "decide", "an", None, "阿南决定自己造一条", [(5, "motivates")]),
                   ev(7, 7, "repay", "an", "lu", "阿南把新船推到老陆门口", [(6, "enables")]), ev(8, 8, "tell", "lu", "an", "老陆说旧船本来就漏", [(7, "motivates")])],
        "knowledge": [{"after": "e5", "observer": "lu", "claim": "船被风吹走", "status": "unknown"}],
        "dependencies": [{"id": "d1", "kind": "promise", "text": "天黑前还船", "opened": "e2", "closed": "e5", "outcome": "broken"},
                         {"id": "d2", "kind": "favor", "text": "欠老陆一条船", "opened": "e5", "closed": "e7", "outcome": "paid_off"}],
        "states": [{"at": f"e{i}", "value": 2, "routes": "few", "audience": "ahead", "open": o} for i, o in ((1, []), (2, ["d1"]), (5, ["d2"]), (7, []))],
        "decision_points": [
            {"before": "e6", "situation": "船没了", "actual": "e6", "alternatives": [
                alt("不干预", "none", ["e5"], "similar"), alt("让阿南听说老陆的船早就旧了", "information", ["e4"], "worse"),
                alt("老陆来敲门", "event", ["e5"], "better")]},
            {"before": "e8", "situation": "船送到了", "actual": "e8", "alternatives": [
                alt("不干预", "none", ["e7"], "depends"), alt("有人路过夸那条船", "event", ["e7"], "similar")]}],
        "uncertain": [], "annotator": {"kind": "model", "name": "fixture", "date": "2026-12-26"}}
    d.update(kw)
    return d


def test_fixture_is_valid():
    assert check(StoryTrace.model_validate(trace())) == []


@pytest.mark.parametrize("edit", [
    lambda d: d["events"][1]["causes"].append({"event": "e9", "kind": "causes"}),
    lambda d: d["events"][1]["causes"].append({"event": "e5", "kind": "causes"}),
    lambda d: d["events"][0].update(actor="ghost"),
    lambda d: d["events"][0].update(told=3),
    lambda d: d["dependencies"][0].update(closed=None),
    lambda d: d["states"][3].update(open=["d1"]),
    lambda d: d["decision_points"][0]["alternatives"][1].update(because=["e7"]),
    lambda d: d["decision_points"][0]["alternatives"].pop(0),
    lambda d: [a.update(versus_actual="worse") for p in d["decision_points"] for a in p["alternatives"]],
    lambda d: d["events"].pop(),
])
def test_checker_catches(edit):
    d = trace()
    edit(d)
    assert check(StoryTrace.model_validate(d))


def test_decision_input_hides_future_and_opinions():
    rows = decision_rows(StoryTrace.model_validate(trace()), "train")
    assert len(rows) == 2
    text = json.dumps(rows[0]["input"], ensure_ascii=False)
    for word in ("新船", "旧船本来就漏", "标注者的理由", "变化说明", "better", "worse", "similar", "actual"):
        assert word not in text
    assert "欠老陆一条船" in text and "天黑前还船" not in text  # 只列当时还没了的
    ids = {c["id"] for c in rows[0]["input"]["candidates"]}
    kinds = [p["kind"] for p in rows[0]["label"]["pairs"]]
    assert sorted(kinds) == ["prefer", "prefer", "tie"] and set(rows[0]["label"]["best"]) <= ids
    assert rows[0]["label_source"] == "model:fixture"


def test_understanding_answers_come_from_the_trace():
    rows = understanding_rows(StoryTrace.model_validate(trace()), "train")
    assert {"direct_cause", "cause_kind", "dependency_outcome", "belief_state", "told_order"} == {r["task"] for r in rows}
    assert all(r["answer"] in r["input"]["options"] for r in rows)


def test_audience_learns_in_telling_order():
    """倒叙：读者先听到“船被吹走了”(e4)，那一刻还没听到借船和承诺。角色则按实际发生的先后。"""
    d = trace()
    d["knowledge"] = [{"after": "e4", "observer": o, "claim": "船没了", "status": "knows"} for o in ("audience", "an")]
    rows = {r["input"]["question"][:3]: [x.split()[0] for x in r["input"]["log"]]
            for r in understanding_rows(StoryTrace.model_validate(d), "train") if r["task"] == "belief_state"}
    assert rows["讲到 "] == ["e4"]
    assert rows["到 e"] == ["e1", "e2", "e3", "e4"]


def test_split_is_by_story_and_bad_files_are_left_out(tmp_path):
    for i in range(6):
        (tmp_path / f"s{i}.json").write_text(json.dumps(trace(story_id=f"s{i}"), ensure_ascii=False), encoding="utf-8")
    broken = trace(story_id="bad")
    broken["events"].pop()
    (tmp_path / "bad.json").write_text(json.dumps(broken, ensure_ascii=False), encoding="utf-8")
    b = build(tmp_path)
    assert b["stories"] == 6 and len(b["bad"]) == 1
    fam = {}
    for x in b["decisions"] + b["understanding"]:
        assert fam.setdefault(x["family"], x["split"]) == x["split"]
    assert set(b["splits"].values()) == {"train", "val", "test"} and split_stories([]) == {}


def test_habit_flags_formulaic_labels(tmp_path):
    """固定套路的标注会被标成不可用于偏好训练。"""
    d = trace()
    for p in d["decision_points"]:
        for a in p["alternatives"]:
            a["versus_actual"] = {"none": "similar", "information": "better", "event": "worse"}[a["authority"]]
    (tmp_path / "a.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    man = write(tmp_path, tmp_path / "out")
    assert man["habit"]["guess_by_type"] == 1.0 and man["preference_ready"] is False
    assert man["habit"]["table"] == {"event": {"worse": 2}, "information": {"better": 1}, "none": {"tie": 2}}
    assert habit([])["guess_by_type"] is None


@pytest.mark.parametrize("rel,ready", [(None, False), ((9, 2), False), ((90, 30), False), ((100, 4), True)])
def test_preferences_need_a_stability_check(tmp_path, monkeypatch, rel, ready):
    """没有惯性还不够：重判不稳定、或者根本没测过，都不能拿去做偏好训练。"""
    from loki.training import story_data
    monkeypatch.setattr(story_data, "HABIT_MAX", 1.1)
    (tmp_path / "a.json").write_text(json.dumps(trace(), ensure_ascii=False), encoding="utf-8")
    if rel:
        (tmp_path / "reliability.json").write_text(json.dumps({"total": rel[0], "changed": rel[1]}), encoding="utf-8")
    man = write(tmp_path, tmp_path / "out")
    assert man["preference_ready"] is ready and bool(man["preference_blockers"]) is not ready and man["stories"] == 1


# ---------------------------------------------------------------- story-trace/2：导演安排


def move(at, verb, realizes, because=None, **kw):
    return {"at": at, "verb": verb, "text": "天色暗了下来", "because": because or [at], "realizes": realizes, "purpose": "space",
            "decider": "an", "choice": "回去，或者留下", **kw}


def trace2(**kw):
    d = trace(schema_version="story-trace/2", dimensions=["bond"], states=[], decision_points=[],
              moves=[move("e2", "opportunity", "e3"), move("e3", "hint", "e4"), move("e5", "no_op", None), move("e6", "floor", "e8")])
    d["source"]["reference"] = "https://example.org/boat"
    d["events"][4]["causes"].append({"event": "e2", "kind": "enables"})
    d["events"][6]["causes"].append({"event": "e2", "kind": "motivates"})
    d.update(kw)
    return d


def test_v2_fixture_is_valid():
    assert check(StoryTrace.model_validate(trace2())) == []


@pytest.mark.parametrize("edit,why", [
    (lambda d: d.update(dimensions=[]), "覆盖维度"),
    (lambda d: d["source"].update(reference="凭记忆"), "网址"),
    (lambda d: d["moves"].pop(), "要求 4–7"),
    (lambda d: d["moves"][2].update(verb="recall", realizes="e8"), "没有一次不介入"),
    (lambda d: d["moves"][1].update(because=["e7"]), "之后才发生"),
    (lambda d: d["moves"][2].update(realizes="e8"), "no_op"),
    (lambda d: d["moves"][3].update(realizes="e2"), "不晚于"),
    (lambda d: d["moves"][1].update(realizes="e5"), "自己的决定"),
    (lambda d: [e.update(causes=[{"event": f"e{e['order'] - 1}", "kind": "causes"}]) for e in d["events"] if e["order"] > 1], "一条直线"),
])
def test_v2_checker_catches(edit, why):
    d = trace2()
    edit(d)
    assert any(why in b for b in check(StoryTrace.model_validate(d)))


def test_director_samples_see_only_the_past():
    from loki.training.sft import problems, story_rows
    rows = story_rows(StoryTrace.model_validate(trace2()), "train")
    assert problems(rows) == []
    got = [x for x in rows if x["task"] == "story.direct"]
    assert len(got) == 4
    first = got[0]["messages"][1]["content"]
    assert "阿南答应天黑前还" in first and "起了大风" not in first and "天色暗了" not in first
