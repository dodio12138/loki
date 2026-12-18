"""线程失控的阀门：上限、到期合并、自动作废；以及 DeepSeek strict schema 的转换。"""

from __future__ import annotations

import json

from loki.backends.deepseek import strict_schema
from loki.core.memory import Thread
from loki.core.validator import MAX_OPEN_THREADS
from loki.host.verbs import SPECS
from loki.protocol import Decision, Reflection, ThreadOp, build_llm_decision_model
from test_loki import make


def _open(n: int, now: int = 0, span: int = 48) -> list[Thread]:
    return [Thread(id=f"th.{i}", desc=f"线 {i}", opened_tick=now, payoff_by_tick=now + span) for i in range(n)]


def test_thread_cap_rejects_open_until_old_ones_close():
    w, sim, ad, loki = make()
    mem = loki.memory
    for th in _open(MAX_OPEN_THREADS):
        mem.threads[th.id] = th
    d = Decision(intent="x", thread_ops=[ThreadOp(op="open", id="th.new", desc="新线")])
    d, notes = loki.validator.validate(d, now=1, budget=4)
    assert d.thread_ops == [] and any("上限" in n for n in notes)

    # 同一次决策里先关一条，就能开一条
    d = Decision(intent="x", thread_ops=[ThreadOp(op="open", id="th.new", desc="新线"),
                                         ThreadOp(op="close", id="th.0", desc="兑现")])
    d, notes = loki.validator.validate(d, now=1, budget=4)
    assert {op.id for op in d.thread_ops} == {"th.0", "th.new"}


def test_due_threads_merge_into_one_trigger_and_overdue_auto_abandon():
    w, sim, ad, loki = make()
    mem = loki.memory
    for th in _open(3, now=0, span=10):
        mem.threads[th.id] = th
    stale = Thread(id="th.stale", desc="老线", opened_tick=0, payoff_by_tick=5)
    mem.threads[stale.id] = stale
    trig = loki.triggers.check(12, 12, [], [], loki.pacing.view(12), mem, ad.facts())
    due = [t for t in trig if t.type == "thread_due"]
    assert len(due) == 1 and "另有 2 条" in due[0].detail
    assert mem.threads["th.stale"].status == "abandoned"


def test_place_item_cannot_target_player():
    w, sim, ad, loki = make()
    from loki.protocol import Beat, VerbCall
    beat = Beat(id="b1", kind="setup", summary="x", verbs=[VerbCall(
        verb="place_item", args={"item_id": "item.x", "desc": "纸", "holder": "player", "hidden": False})])
    d, notes = loki.validator.validate(Decision(intent="x", beats=[beat]), now=1, budget=4)
    assert d.beats == [] and any("holder" in n for n in notes)


def test_dossier_prefix_and_near_duplicate_legends():
    w, sim, ad, loki = make()
    loki.memory.note("player", "[t170] [t170] 物证全齐", 171)
    assert loki.memory.dossiers["player"][-1] == "[t171] 物证全齐"
    from loki.protocol import LegendSpec
    r = Reflection(legends=[
        LegendSpec(text="海尔格当众拍了簿子，说灯塔的响动和多兰丢的钱从今天起记在一卷里。", about=[], source_event_ids=[], distortion=0.1),
        LegendSpec(text="海尔格当众拍了簿子：灯塔的响动和多兰丢的钱，从今天起记在一卷里。", about=[], source_event_ids=[], distortion=0.1),
    ], dossier_notes=[], thread_ops=[], agenda=[])
    loki.commit_reflection(r, 30)
    assert len(loki.memory.legends) == 1


def test_deepseek_strict_schema():
    for model in (build_llm_decision_model(SPECS), Reflection):
        s = strict_schema(model.model_json_schema())
        assert "$ref" not in json.dumps(s)

        def walk(node):
            if isinstance(node, dict):
                if node.get("type") == "object" and "properties" in node:
                    assert node["additionalProperties"] is False
                    assert set(node["required"]) == set(node["properties"])
                for k in ("minLength", "maxLength", "minItems", "maxItems"):
                    assert k not in node or isinstance(node[k], dict)  # 字段名可以叫这个，关键字不行
                for v in node.values():
                    walk(v)
            elif isinstance(node, list):
                for v in node:
                    walk(v)
        walk(s)


def test_lenient_decision_keeps_good_beats():
    from loki.backends.base import lenient_decision
    d = lenient_decision({
        "intent": "x",
        "beats": [
            {"id": "b1", "kind": "setup", "summary": "好的", "verbs": [{"verb": "npc_say", "args": {"npc": "mira", "line": "嗯", "tone": "平"}}]},
            {"id": "b2", "kind": "setup", "summary": "编造的动词", "verbs": [{"verb": "npc_move", "args": {}}]},
            {"id": "b3", "kind": "不存在的类型", "summary": "坏", "verbs": []},
        ],
        "schedule": [{"in_hours": 10, "reason": "看看"}, {"oops": 1}],
    })
    assert [b.id for b in d.beats] == ["b1", "b2"]  # b2 交给校验器丢；b3 类型非法直接丢
    assert len(d.schedule) == 1
    w, sim, ad, loki = make()
    d, notes = loki.validator.validate(d, now=1, budget=4)
    assert [b.id for b in d.beats] == ["b1"] and any("npc_move" in n for n in notes)
