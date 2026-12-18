"""事件溯源重放 / 分叉 / 因果追溯。"""

from __future__ import annotations

import json
import random

import pytest

from loki.backends.mock import MockBackend
from loki.core.journal import Divergence, Journal, ReplaySource
from loki.core.trace import Tracer
from loki.host.session import RunConfig, Session, fork_config, load_run
from loki.protocol import Decision


class ChaosBackend(MockBackend):
    """模拟 LLM 的非确定性：不设种子，每次调用结果都可能不同（台词、低语、是否出手）。"""

    name = "chaos"

    def __init__(self):
        self.r = random.Random()  # 故意不设种子

    def decide(self, wake):
        d: Decision = super().decide(wake)
        if self.r.random() < 0.3:
            d.beats = []
        for b in d.beats:
            for c in b.verbs:
                if c.verb == "npc_say":
                    c.args["line"] = self.r.choice(["……", "你来了。", "别问。", "雾太大了。"])
        d.whisper = self.r.choice(["", "", "潮水在笑。", "回头看看。"])
        d.intent = f"chaos-{self.r.random():.6f}"
        return d


def record(tmp_path, ticks=200, mask="trickster", backends=None, name="orig"):
    out = tmp_path / name
    s = Session(RunConfig(seed=7, mask=mask), out, backends=backends or {})
    for _ in range(ticks):
        s.step()
    s.finish()
    return out, s


def replay(run_dir, out, until=None):
    cfg, entries = load_run(run_dir)
    src = ReplaySource(entries, until=until)
    s = Session(cfg, out, backends={}, replay=src)
    err = None
    try:
        for _ in range(src.until - s.start_tick):
            s.step()
    except Divergence as e:
        err = e
    return s, src, err


def tick_digests(run_dir):
    return {e["tick"]: (e["world"], e["loki"]) for e in Journal.read(run_dir / "journal.jsonl") if e["k"] == "tick"}


def test_replay_is_exact(tmp_path):
    run, orig = record(tmp_path)
    s, src, err = replay(run, tmp_path / "rp")
    assert err is None and s.divergences == []
    assert src.models_used == len(src.models) > 10
    assert src.players_used > 200
    assert s.world.model_dump_json() == orig.world.model_dump_json()
    assert s.loki.state_digest() == orig.loki.state_digest()


def test_replay_pins_nondeterministic_backend(tmp_path):
    """同一个种子跑两次 Chaos 后端，结果不同；但重放能逐字节复现每一次。"""
    chaos = {"T1": ChaosBackend(), "T2": ChaosBackend(), "T3": ChaosBackend()}
    run_a, a = record(tmp_path, backends=chaos, name="a")
    run_b, b = record(tmp_path, backends={k: ChaosBackend() for k in ("T1", "T2", "T3")}, name="b")
    assert a.world.model_dump_json() != b.world.model_dump_json()  # 证明后端确实非确定
    s, _, err = replay(run_a, tmp_path / "rp")
    assert err is None and s.divergences == []
    assert s.world.model_dump_json() == a.world.model_dump_json()


def test_tampered_model_output_is_detected_at_the_right_tick(tmp_path):
    run, _ = record(tmp_path)
    path = run / "journal.jsonl"
    entries = Journal.read(path)
    target = next(e for e in entries if e["k"] == "model" and e["task"] == "decide"
                  and any(b["verbs"] for b in e["output"]["beats"]))
    target["output"]["beats"] = []  # 篡改：删掉这次决策的所有 Beat
    path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n", encoding="utf-8")
    s, _, err = replay(run, tmp_path / "rp")
    first = s.divergences[0][0] if s.divergences else (err.tick if err else None)
    assert first is not None
    assert first == target["tick"]  # 恰好在被篡改的那个 tick 第一次不一致，之前全部一致


def test_tampered_player_input_raises(tmp_path):
    run, _ = record(tmp_path, ticks=60)
    path = run / "journal.jsonl"
    entries = Journal.read(path)
    p = next(e for e in entries if e["k"] == "player" and e["tick"] > 30)
    p["value"] = ["wait", None] if p["value"] != ["wait", None] else ["rest", None]
    path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n", encoding="utf-8")
    _, _, err = replay(run, tmp_path / "rp")
    assert isinstance(err, Divergence) and err.tick == p["tick"]


@pytest.mark.parametrize("mask,expect_diverge", [(None, False), ("wolf", True)])
def test_fork_diverges_only_after_fork_point(tmp_path, mask, expect_diverge):
    run, _ = record(tmp_path, ticks=200)
    cfg, entries = load_run(run)
    at = 100
    src = ReplaySource(entries, until=at)
    cfg2 = fork_config(cfg, run, at, mask, None, None)
    out = tmp_path / f"fork-{mask}"
    s = Session(cfg2, out, backends={}, replay=src)
    for _ in range(src.last_tick - s.start_tick):
        s.step()
    s.finish()
    assert s.divergences == []
    a, b = tick_digests(run), tick_digests(out)
    diff = [t for t in sorted(a) if a[t] != b.get(t)]
    assert all(t > at for t in diff)
    assert bool(diff) == expect_diverge
    # 分叉出来的局本身也能被完整重放（切换点记录在头部）
    s2, _, err = replay(out, tmp_path / f"fork-{mask}-rp")
    assert err is None and s2.divergences == []


def test_trace_reaches_loki_wake_and_world_root(tmp_path):
    run, s = record(tmp_path, ticks=240)
    t = Tracer(run)
    start = t.find_last(type="item_placed") or t.find_last(by_loki=True)
    assert start
    lines = t.trace(start)
    text = "\n".join(lines)
    assert "Beat " in text and "唤醒 " in text
    assert any("[Loki]" not in ln and ln.strip().startswith("←") and " e0" in ln for ln in lines)  # 追到了世界自己的事件
