from __future__ import annotations

import json

from loki.backends.base import inline_refs
from loki.backends.mock import MockBackend
from loki.core.memory import LokiMemory, Plant
from loki.core.masks import MASKS
from loki.core.runtime import Loki
from loki.core.sifter import Sifter, patterns_from_pack
from loki.core.validator import Validator
from loki.core.worldpack import WorldPack
from loki.host.adapter import FogHarborAdapter
from loki.host.player import ScriptedPlayer
from loki.host.sim import Simulation
from loki.host.verbs import SPECS
from loki.host.world import make_fog_harbor
from loki.protocol import Beat, Decision, Event, PlantSpec, VerbCall, build_llm_decision_model


def make(seed: int = 7, mask: str = "trickster", tmp=None):
    w = make_fog_harbor(seed)
    sim = Simulation(w, ScriptedPlayer(seed))
    ad = FogHarborAdapter(sim)
    return w, sim, ad, Loki(ad, WorldPack.load("fog_harbor"), mask=mask, log_dir=tmp)


# ---------------------------------------------------------------- schema


def test_llm_schema_is_strict_and_accepted_by_sdks():
    model = build_llm_decision_model(SPECS)
    schema = model.model_json_schema()
    # 所有对象都必须 additionalProperties: false（Claude 结构化输出的要求）
    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node.get("additionalProperties") is False, node.get("title")
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(schema)
    # llama.cpp 用的内联版本不能残留 $ref
    assert "$ref" not in json.dumps(inline_refs(schema))


def test_anthropic_sdk_transforms_schema():
    """messages.parse(output_format=...) 内部就是调用这个函数，能转换就说明请求体能构造出来。"""
    from anthropic.lib._parse._transform import to_json_output_format
    from loki.protocol import Reflection
    for model in (build_llm_decision_model(SPECS), Reflection):
        fmt = to_json_output_format(model)
        assert fmt["type"] == "json_schema" and fmt["schema"]["type"] == "object"


def test_mock_decisions_fit_llm_schema():
    """Mock 的输出必须能被 LLM 严格 schema 接受——保证两条路径产出同一种东西。"""
    w, sim, ad, loki = make()
    model = build_llm_decision_model(SPECS)
    checked = 0
    for _ in range(200):
        events = sim.step()
        rec = loki.observe(events, w.tick, w.hour, w.weather)
        if rec and rec.get("decision"):
            d = rec["decision"]
            model.model_validate({**d, "beats": [
                {**b, "plants": [{**p} for p in b["plants"]]} for b in d["beats"]]})
            checked += 1
    assert checked > 5


# ---------------------------------------------------------------- sifter


def ev(i, type, actor=None, target=None, tick=0, location=None):
    return Event(id=f"e{i}", tick=tick, type=type, actor=actor, target=target, location=location)


def test_sifter_partial_then_complete():
    s = Sifter(patterns_from_pack(WorldPack.load("fog_harbor").sifter_patterns))
    h1 = s.feed([ev(1, "spare", "player", "rook", 1)])
    assert not [h for h in h1 if h.pattern == "mercy_thrice"]
    h2 = s.feed([ev(2, "spare", "player", "vex", 2)])  # 不同敌人：不推进 rook 的匹配
    assert not [h for h in h2 if h.pattern == "mercy_thrice" and h.bindings["enemy"] == "rook"]
    h3 = s.feed([ev(3, "spare", "player", "rook", 3)])
    assert any(h.pattern == "mercy_thrice" and h.progress == "2/3" for h in h3)
    h4 = s.feed([ev(4, "spare", "player", "rook", 4)])
    done = [h for h in h4 if h.pattern == "mercy_thrice" and h.complete]
    assert done and done[0].event_ids == ["e1", "e3", "e4"]


def test_sifter_min_gap():
    s = Sifter(patterns_from_pack(WorldPack.load("fog_harbor").sifter_patterns))
    s.feed([ev(1, "kill", "player", "rook", 10, location="market")])
    assert not any(h.pattern == "haunted_return" for h in s.feed([ev(2, "move", "player", tick=20, location="market")]))
    hits = s.feed([ev(3, "move", "player", tick=60, location="market")])
    assert any(h.pattern == "haunted_return" and h.complete for h in hits)


# ---------------------------------------------------------------- validator


def test_validator_enforces_fair_twist_and_canon():
    w, sim, ad, _ = make()
    mem = LokiMemory()
    v = Validator(ad, mem, MASKS["trickster"])
    w.npcs["rook"].alive = False
    mem.plants["clue.old"] = Plant(id="clue.old", desc="x", tick=0, beat_id="b0")
    mem.plants["clue.new"] = Plant(id="clue.new", desc="y", tick=99, beat_id="b1")
    d = Decision(beats=[
        Beat(id="twist_no_plant", kind="twist", summary=""),
        Beat(id="twist_new_plant", kind="twist", summary="", uses_plants=["clue.new"]),
        Beat(id="twist_ok", kind="twist", summary="", uses_plants=["clue.old"]),
        Beat(id="dead_speaks", kind="setup", summary="",
             verbs=[VerbCall(verb="npc_say", args={"npc": "rook", "line": "我回来了", "tone": "阴森"})]),
        Beat(id="reveal_downgrade", kind="reveal", summary=""),
        Beat(id="bad_verb", kind="setup", summary="", verbs=[VerbCall(verb="resurrect", args={})]),
    ])
    out, notes = v.validate(d, now=100, budget=10)
    kept = {b.id: b for b in out.beats}
    assert set(kept) == {"twist_ok", "reveal_downgrade"}
    assert kept["reveal_downgrade"].kind == "callback"
    assert len(notes) >= 4


def test_validator_budget():
    w, sim, ad, _ = make()
    v = Validator(ad, LokiMemory(), MASKS["skald"])  # 预算 2
    call = VerbCall(verb="advance_clock", args={"clock": "storm_season", "amount": 1})  # cost 2
    d = Decision(beats=[Beat(id="a", kind="omen", summary="", verbs=[call]),
                        Beat(id="b", kind="omen", summary="", verbs=[call])])
    out, notes = v.validate(d, now=10, budget=MASKS["skald"].budget())
    assert [b.id for b in out.beats] == ["a"]


# ---------------------------------------------------------------- 端到端


def test_full_run_is_deterministic_and_saves(tmp_path):
    def run(seed):
        w, sim, ad, loki = make(seed, tmp=tmp_path / str(seed))
        for _ in range(240):
            loki.observe(sim.step(), w.tick, w.hour, w.weather)
        return w, loki

    w1, l1 = run(7)
    w2, l2 = run(7)
    assert len(l1.memory.chronicle) == len(l2.memory.chronicle)
    assert l1.stats == l2.stats
    assert l1.stats.get("T3", 0) <= 11  # 每晚最多一次反思
    assert all(t.status != "open" or t.debt(w1.tick) < 1.5 for t in l1.memory.threads.values())

    path = tmp_path / "state.json"
    l1.save(path)
    _, _, _, l3 = make(7)
    l3.load(path)
    assert l3.memory.model_dump() == l1.memory.model_dump()
    assert (tmp_path / "7" / "wakes.jsonl").exists()


def test_mock_never_crashes_across_seeds_and_masks():
    for mask in MASKS:
        for seed in range(5):
            w, sim, ad, loki = make(seed, mask)
            for _ in range(120):
                loki.observe(sim.step(), w.tick, w.hour, w.weather)
            assert sum(loki.stats.values()) > 0
