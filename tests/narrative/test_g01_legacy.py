"""G01：旧模式没有退化。golden journal 由 main@2fdcb8a 录制。"""

from pathlib import Path

import pytest

from loki.core.journal import Journal, ReplaySource
from loki.host.session import RunConfig, Session

GOLDEN = Path(__file__).parent / "golden"


@pytest.mark.parametrize("name,ticks", [("sandbox_s7_240", 240), ("lighthouse_s11", 80)])
def test_old_journal_replays_exactly(tmp_path, name, ticks):
    entries = Journal.read(GOLDEN / f"{name}.jsonl")
    head = entries[0]
    cfg = RunConfig(**{k: head[k] for k in RunConfig.model_fields if k in head})
    src = ReplaySource(entries)
    s = Session(cfg, tmp_path, backends={}, replay=src)
    for _ in range(src.until - s.start_tick):
        s.step()
        if s.over:
            break
    assert s.ticks_done == ticks and s.divergences == []


def test_adaptive_case_still_steers():
    """原来的动态真相玩法保持原样：默认局没有 profile 标记，仍可改写倾向。"""
    from loki.host.case import Case, FixedTruthCase, case_for
    from loki.host.world import make_fog_harbor
    w = make_fog_harbor(11, "lighthouse")
    c = case_for(w)
    assert type(c) is Case and not isinstance(c, FixedTruthCase)
    other = next(s for s in c.alive() if s != w.case.favorite)
    assert c.steer(other, 7) is None and w.case.favorite == other
