"""Loki 运行时：观察 → 触发 → 决策 → 校验 → 提交 → 记忆。

宿主游戏每个 tick 调一次 observe(events)。绝大多数 tick 什么都不会发生。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from loki.backends.base import Backend
from loki.core.brain import Brain, BrainResult
from loki.core.journal import Journal, ReplaySource, digest
from loki.core.masks import MASKS
from loki.core.memory import Legend, LokiMemory, Plant, Thread
from loki.core.pacing import Pacing
from loki.core.sifter import Sifter, patterns_from_pack
from loki.core.triggers import TriggerEngine, top_tier
from loki.core.validator import MAX_OPEN_THREADS, Validator
from loki.core.worldpack import WorldPack
from loki.protocol import (
    Decision, DossierNote, Event, HostAdapter, Reflection, SifterHit, ThreadOp, Trigger,
    WakeContext, build_llm_decision_model,
)


def _ev_view(e: Event, now: int) -> dict[str, Any]:
    d: dict[str, Any] = {"id": e.id, "ago_h": now - e.tick, "type": e.type}
    for k in ("actor", "target", "location"):
        v = getattr(e, k)
        if v:
            d[k] = v
    if e.data:
        d["data"] = e.data
    if e.by_loki:
        d["by_loki"] = True
    d["player_saw"] = "player" in e.witnesses
    return d


class Loki:
    def __init__(self, adapter: HostAdapter, pack: WorldPack, mask: str = "trickster",
                 backends: dict[str, Backend] | None = None, memory: LokiMemory | None = None,
                 log_dir: str | Path | None = None, journal: Journal | None = None,
                 replay: ReplaySource | None = None):
        self.adapter = adapter
        self.pack = pack
        self.mask = MASKS[mask]
        self.memory = memory or LokiMemory()
        self.sifter = Sifter(patterns_from_pack(pack.sifter_patterns))
        self.pacing = Pacing(cycle=self.mask.cycle)
        self.triggers = TriggerEngine(self.mask)
        self.validator = Validator(adapter, self.memory, self.mask)
        self.brain = Brain(backends or {}, pack, self.mask, build_llm_decision_model(adapter.affordances()),
                           journal=journal, replay=replay)
        self.wake_seq = 0
        self.log_dir = Path(log_dir) if log_dir else None
        if self.log_dir:
            self.log_dir.mkdir(parents=True, exist_ok=True)
        self.stats: dict[str, int] = {}
        self._chron_hash = hashlib.sha256()  # 编年史只追加：增量哈希，避免每 tick 重算全量
        self._chron_n = 0

    # ------------------------------------------------------------------ 主循环
    def observe(self, events: list[Event], now: int, hour: int, weather: str) -> dict[str, Any] | None:
        self.memory.record(events)
        self.pacing.update(events, weather, now)
        hits = self.sifter.feed(events)
        facts = self.adapter.facts()
        pv = self.pacing.view(now)
        trig = self.triggers.check(now, hour, events, hits, pv, self.memory, facts)
        if not trig:
            return None
        return self.wake(trig, hits, now, facts, pv)

    def absorb(self, events: list[Event], now: int, weather: str) -> None:
        """只记账、不唤醒：用于唤醒之后同一 tick 里补上的事件（如当场送达的台词）。"""
        self.memory.record(events)
        self.pacing.update(events, weather, now)
        self.sifter.feed(events)

    def wake(self, trig: list[Trigger], hits: list[SifterHit], now: int, facts: dict[str, Any],
             pv: dict[str, Any]) -> dict[str, Any]:
        self.wake_seq += 1
        tier = top_tier(trig)
        wake = self.build_wake(f"w{self.wake_seq:04d}", trig, tier, hits, now, facts, pv)
        res = self.brain.run(wake, facts)
        self.stats[res.tier_used] = self.stats.get(res.tier_used, 0) + 1

        record: dict[str, Any] = {
            "wake_id": wake.wake_id, "tick": now, "tier": res.tier_used, "backend": res.backend,
            "usage": res.usage,
            "triggers": [t.model_dump() for t in trig], "note": res.note,
            # 这次唤醒的直接原因：触发事件 + 完成的故事模式所含事件
            "caused_by": sorted({t.event_id for t in trig if t.event_id}
                                | {eid for h in hits if h.complete for eid in h.event_ids}),
        }
        if res.reflection is not None:
            self.commit_reflection(res.reflection, now)
            record["reflection"] = res.reflection.model_dump()
        elif res.decision is not None:
            decision, notes = self.validator.validate(res.decision, now, wake.budget["verbs"])
            receipts = self.commit(decision, now, wake.wake_id)
            record.update(decision=decision.model_dump(), rejections=notes,
                          receipts=[r for r in receipts])
        if self.log_dir and res.tier_used != "T0":
            record["wake"] = wake.model_dump()
        if self.log_dir:
            with open(self.log_dir / "wakes.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    # ------------------------------------------------------------------ 组装输入
    def build_wake(self, wake_id: str, trig: list[Trigger], tier: str, hits: list[SifterHit],
                   now: int, facts: dict[str, Any], pv: dict[str, Any]) -> WakeContext:
        mem = self.memory
        reflect = tier == "T3"
        if reflect:
            recent = [e for e in mem.since(mem.reflected_until) if e.importance >= 0.3][-40:]
        else:
            recent = mem.recent(14)
        focus: set[str] = {"player"}
        for t in trig:
            if t.ref:
                focus.add(t.ref)
        all_hits = {(h.pattern, h.progress, tuple(sorted(h.bindings.items()))): h
                    for h in hits + self.sifter.open_partials()}
        for h in all_hits.values():
            focus.update(h.bindings.values())
        for e in recent[-6:]:
            focus.update(x for x in (e.actor, e.target) if x)
        snap = self.adapter.snapshot(sorted(focus))
        focus.update(snap["here"]["present"])
        recalled = mem.retrieve(now, focus, k=6, exclude={e.id for e in recent})
        lore_keys = focus | {snap["player"]["location"]}
        return WakeContext(
            wake_id=wake_id, tick=now, day=facts["day"], hour=facts["hour"], tier=tier,  # type: ignore[arg-type]
            triggers=trig, mask=self.mask.id, world=snap,
            recent_events=[_ev_view(e, now) for e in recent],
            recalled_events=[_ev_view(e, now) for e in recalled],
            sifter_hits=list(all_hits.values()),
            threads_open=[{"id": t.id, "desc": t.desc, "age_h": now - t.opened_tick,
                           "debt": round(t.debt(now), 2), "progress": t.progress[-3:]}
                          for t in mem.open_threads()],
            plants_unrevealed=[{"id": p.id, "desc": p.desc, "age_h": now - p.tick, "item_id": p.item_id}
                               for p in mem.plants.values() if not p.revealed],
            plants_revealed=[{"id": p.id, "desc": p.desc, "age_h": now - p.tick}
                             for p in mem.plants.values() if p.revealed][-6:],
            legends=[lg.text for lg in mem.legends[-6:]],
            agenda=mem.agenda,
            dossiers={k: v[-4:] for k, v in mem.dossiers.items() if k in focus},
            lore=self.pack.lore_for(lore_keys),
            pacing=pv,
            budget={"verbs": self.mask.budget(),
                    "thread_slots": max(0, MAX_OPEN_THREADS - len(mem.open_threads()))},
            verbs=[{"name": s.name, "cost": s.cost, "description": s.description,
                    "params": list(s.params.model_fields)}
                   for s in self.adapter.affordances()],
        )

    # ------------------------------------------------------------------ 提交
    def commit(self, d: Decision, now: int, wake_id: str = "") -> list[dict[str, Any]]:
        mem = self.memory
        receipts = []
        for beat in d.beats:
            for call in beat.verbs:
                receipts.append(self.adapter.apply(call, cause=beat.id).model_dump())
            for p in beat.plants:
                mem.plants[p.id] = Plant(id=p.id, desc=p.desc, tick=now, beat_id=beat.id, item_id=p.item_id)
            for pid in beat.uses_plants:
                mem.plants[pid].revealed = True
        if d.whisper:
            self.adapter.whisper(d.whisper, cause=wake_id)
        self.apply_threads(d.thread_ops, now)
        self.apply_notes(d.dossier_notes, now)
        if d.agenda:
            mem.agenda = d.agenda
        for s in d.schedule:
            mem.alarms.append({"at_tick": now + s.in_hours, "reason": s.reason})
        return receipts

    def commit_reflection(self, r: Reflection, now: int) -> None:
        mem = self.memory
        for lg in r.legends:
            if any(_similar(lg.text, old.text) for old in mem.legends):
                continue
            mem.legends.append(Legend(text=lg.text, about=lg.about, sources=lg.source_event_ids,
                                      tick=now, distortion=lg.distortion))
        self.apply_notes(r.dossier_notes, now)
        self.apply_threads([op for op in r.thread_ops
                            if op.id in mem.threads and mem.threads[op.id].status == "open"], now)
        if r.agenda:
            mem.agenda = r.agenda[:5]
        mem.reflected_until = now

    def apply_threads(self, ops: list[ThreadOp], now: int) -> None:
        for op in ops:
            if op.op == "open":
                self.memory.threads[op.id] = Thread(
                    id=op.id, desc=op.desc, opened_tick=now,
                    payoff_by_tick=now + op.payoff_in_hours if op.payoff_in_hours else None)
            else:
                th = self.memory.threads[op.id]
                th.progress.append(f"[t{now}] {op.op}: {op.desc}")
                if op.op == "close":
                    th.status = "closed"
                elif op.op == "abandon":
                    th.status = "abandoned"

    def apply_notes(self, notes: list[DossierNote], now: int) -> None:
        for n in notes:
            self.memory.note(n.entity, n.note, now)

    # ------------------------------------------------------------------ 面具
    def set_mask(self, mask: str) -> None:
        """运行中换面具（分叉时用）。"""
        self.mask = MASKS[mask]
        self.triggers.mask = self.mask
        self.validator.mask = self.mask
        self.pacing.cycle = self.mask.cycle
        self.brain.set_mask(self.mask)

    # ------------------------------------------------------------------ 存档
    def state_dict(self, include_chronicle: bool = True) -> dict[str, Any]:
        exclude = None if include_chronicle else {"chronicle"}
        return {
            "memory": json.loads(self.memory.model_dump_json(exclude=exclude)),
            "sifter": self.sifter.state(),
            "pacing": self.pacing.model_dump(),
            "cooldowns": self.triggers.cooldowns,
            "wake_seq": self.wake_seq,
            "last_whisper_tick": self.validator.last_whisper_tick,
            "mask": self.mask.id,
        }

    def state_digest(self) -> str:
        chron = self.memory.chronicle
        for e in chron[self._chron_n:]:
            self._chron_hash.update(e.model_dump_json().encode("utf-8"))
        self._chron_n = len(chron)
        rest = self.state_dict(include_chronicle=False)
        return digest(self._chron_hash.hexdigest() + json.dumps(rest, ensure_ascii=False, sort_keys=True))

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.state_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    def load(self, path: str | Path) -> None:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
        self.memory = LokiMemory.model_validate(state["memory"])
        self.validator.memory = self.memory
        self._chron_hash, self._chron_n = hashlib.sha256(), 0
        self.sifter.restore(state["sifter"])
        self.pacing = Pacing.model_validate(state["pacing"])
        self.triggers.cooldowns = state["cooldowns"]
        self.wake_seq = state["wake_seq"]
        self.validator.last_whisper_tick = state["last_whisper_tick"]
        if state.get("mask") and state["mask"] != self.mask.id:
            self.set_mask(state["mask"])


def _similar(a: str, b: str, threshold: float = 0.75) -> bool:
    """传说去重：措辞稍改的同一件事也算重复。"""
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio() >= threshold
