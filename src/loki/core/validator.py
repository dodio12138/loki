"""校验层：Proposal -> Validate -> Commit 里的 Validate。

LLM（或 Mock）只是提议。这里保证：
- 只用注册过的动词，参数合法，引用的实体存在且活着（正典：死者不行动）
- 不超预算、不越界（态度微调幅度、时钟推进量、时间范围）
- 公平诡计：twist 必须兑现足够老的线索；reveal 必须兑现线索，否则降级
- 低语有冷却，不刷屏
Beat 是原子的：其中任何一个动词不合法，整个 Beat 丢弃。
"""

from __future__ import annotations

from pydantic import ValidationError

from loki.core.masks import Mask
from loki.core.memory import LokiMemory
from loki.protocol import Beat, Decision, HostAdapter, VerbCall

ENTITY_FIELDS = {
    "npc": "npc", "toward": None, "about": None, "holder": None,
    "location": "location", "clock": "clock",
}
TWIST_MIN_AGE = 12  # 线索至少埋下多少小时后才能拿来反转
MAX_ALARMS = 1  # 同时挂着的闹钟上限：防止"闹钟叫醒→再定闹钟"的连锁唤醒（闹钟唤醒是 token 大头之一）
MIN_ALARM_HOURS = 8
MAX_OPEN_THREADS = 6  # 同时开着的线程上限：满了必须先 close/abandon 才能 open（防止只开不收）


class Validator:
    def __init__(self, adapter: HostAdapter, memory: LokiMemory, mask: Mask):
        self.adapter = adapter
        self.memory = memory
        self.mask = mask
        self.specs = {s.name: s for s in adapter.affordances()}
        self.last_whisper_tick = -10**9

    def _check_call(self, call: VerbCall) -> str | None:
        spec = self.specs.get(call.verb)
        if spec is None:
            return f"未注册的动词 {call.verb}"
        try:
            args = spec.params.model_validate(call.args)
        except ValidationError as e:
            return f"{call.verb} 参数不合法：{e.errors()[0]['msg']}"
        for field, kind in ENTITY_FIELDS.items():
            val = getattr(args, field, None)
            if val is None:
                continue
            if not self.adapter.entity_exists(val, kind):
                return f"{call.verb}.{field}={val} 不存在"
            if kind == "npc" and not self.adapter.entity_alive(val):
                return f"{call.verb}: {val} 已死亡（正典：死者不行动）"
        if call.verb == "schedule_happening" and args.kind in ("ambush", "theft"):
            if not self.adapter.entity_exists(args.subject, "npc") or not self.adapter.entity_alive(args.subject):
                return f"schedule_happening.subject={args.subject} 无效"
        if call.verb == "shift_attitude" and abs(args.delta) > 0.3:
            call.args["delta"] = max(-0.3, min(0.3, args.delta))
        if call.verb == "steer_truth":
            alive = getattr(self.adapter, "solution_alive", None)
            if alive is None or not alive(args.solution):
                return f"steer_truth.solution={args.solution} 不是存活的候选解"
        if call.verb == "place_item":
            if self.adapter.entity_exists(args.item_id, "item"):
                return f"物品 {args.item_id} 已存在"
            if args.holder == "player" or not (self.adapter.entity_exists(args.holder, "location")
                                               or self.adapter.entity_exists(args.holder, "npc")):
                return f"place_item.holder={args.holder} 必须是地点或 NPC（不能直接塞给玩家）"
        return None

    def _check_beat(self, beat: Beat, now: int, notes: list[str]) -> Beat | None:
        for call in beat.verbs:
            err = self._check_call(call)
            if err:
                notes.append(f"丢弃 Beat {beat.id}：{err}")
                return None
        for p in beat.plants:
            if p.id in self.memory.plants:
                notes.append(f"丢弃 Beat {beat.id}：线索 id {p.id} 重复")
                return None
        valid_uses = []
        for pid in beat.uses_plants:
            plant = self.memory.plants.get(pid)
            if plant is None:
                notes.append(f"Beat {beat.id} 引用了不存在的线索 {pid}")
            elif plant.revealed:
                notes.append(f"Beat {beat.id} 引用的线索 {pid} 已经揭示过")
            elif beat.kind == "twist" and now - plant.tick < TWIST_MIN_AGE:
                notes.append(f"Beat {beat.id} 引用的线索 {pid} 太新（{now - plant.tick}h）")
            else:
                valid_uses.append(pid)
        beat.uses_plants = valid_uses
        if beat.kind == "twist" and not valid_uses:
            notes.append(f"丢弃 Beat {beat.id}：反转没有可回溯的线索（公平诡计）")
            return None
        if beat.kind == "reveal" and not valid_uses:
            notes.append(f"Beat {beat.id} 降级 reveal -> callback：没有兑现任何线索")
            beat.kind = "callback"
        return beat

    def check_thread_ops(self, thread_ops: list, notes: list[str]) -> list:
        """先处理 close/abandon/advance 腾出位置，再按剩余名额接受 open。"""
        threads = self.memory.threads
        ops, opens = [], []
        for op in thread_ops:
            exists = op.id in threads and threads[op.id].status == "open"
            if op.op == "open":
                if op.id in threads or any(o.id == op.id for o in opens):
                    notes.append(f"线程 {op.id} 已存在，忽略 open")
                else:
                    opens.append(op)
            elif not exists:
                notes.append(f"线程 {op.id} 不存在或已关闭，忽略 {op.op}")
            else:
                ops.append(op)
        freed = sum(1 for op in ops if op.op in ("close", "abandon"))
        room = max(0, MAX_OPEN_THREADS - len(self.memory.open_threads()) + freed)
        for op in opens[room:]:
            notes.append(f"线程 {op.id} 未开：已开 {MAX_OPEN_THREADS} 条（上限），先 close/abandon 旧线")
        return ops + opens[:room]

    def validate(self, d: Decision, now: int, budget: int) -> tuple[Decision, list[str]]:
        notes: list[str] = []
        kept: list[Beat] = []
        spent = 0
        for beat in d.beats:
            b = self._check_beat(beat, now, notes)
            if b is None:
                continue
            cost = sum(self.specs[c.verb].cost for c in b.verbs)
            if spent + cost > budget:
                notes.append(f"丢弃 Beat {beat.id}：超出预算（{spent}+{cost}>{budget}）")
                continue
            spent += cost
            kept.append(b)
        d.beats = kept

        if d.whisper:
            gap = int(6 + (1 - self.mask.whisper_rate) * 30)
            if now - self.last_whisper_tick < gap:
                notes.append(f"低语被压下：距上次不足 {gap} 小时")
                d.whisper = ""
            else:
                d.whisper = d.whisper[:120]
                self.last_whisper_tick = now

        d.thread_ops = self.check_thread_ops(d.thread_ops, notes)
        room = max(0, MAX_ALARMS - len(self.memory.alarms))
        sched = [s for s in d.schedule if MIN_ALARM_HOURS <= s.in_hours <= 240]
        if len(sched) < len(d.schedule):
            notes.append(f"闹钟被丢弃：间隔需在 {MIN_ALARM_HOURS}-240 小时")
        if len(sched) > room:
            notes.append(f"闹钟被丢弃：已有 {len(self.memory.alarms)} 个待响（上限 {MAX_ALARMS}）")
        d.schedule = sched[:room]
        d.agenda = d.agenda[:5]
        d.dossier_notes = [n for n in d.dossier_notes if self.adapter.entity_exists(n.entity)][:6]
        return d, notes
