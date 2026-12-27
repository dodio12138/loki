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

from loki.core.ledger import CLOSING, MAX_FACTS, Ledger, marks, related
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
    def __init__(self, adapter: HostAdapter, memory: LokiMemory, mask: Mask, ledger: Ledger | None = None):
        self.adapter = adapter
        self.memory = memory
        self.mask = mask
        self.ledger = ledger  # 有账本 = 记账模式
        self._now, self._adding = 0, 0
        self._opening: set[str] = set()  # 这次决定里正要开的线程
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
        if self.ledger is not None:
            err = self._check_grounded(call.verb, args)
            if err:
                return err
        if call.verb == "place_item":
            if self.adapter.entity_exists(args.item_id, "item"):
                return f"物品 {args.item_id} 已存在"
            if args.holder == "player" or not (self.adapter.entity_exists(args.holder, "location")
                                               or self.adapter.entity_exists(args.holder, "npc")):
                return f"place_item.holder={args.holder} 必须是地点或 NPC（不能直接塞给玩家）"
        return None

    # ---------------------------------------------------------- 记账模式
    def closing(self, now: int) -> bool:
        end = self.adapter.deadline()  # type: ignore[attr-defined]
        return end is not None and end - now <= CLOSING

    def closing_soon(self, now: int) -> bool:
        return self.ledger is not None and self.closing(now)

    def _check_grounded(self, verb: str, a) -> str | None:
        led, host = self.ledger, self.adapter
        assert led is not None
        if verb == "npc_say":
            return led.check_line(a.npc, a.line, a.mode, a.basis, host.names(), host.guilt(a.npc))  # type: ignore[attr-defined]
        if verb == "spread_rumor":
            if not host.entity_exists(a.about):
                return f"spread_rumor.about={a.about} 不存在"
            if a.basis:
                m = led.memo(a.basis)
                if m is None or not related(a.content, m.text, host.names()):  # type: ignore[attr-defined]
                    return f"spread_rumor：来源 {a.basis} 不存在或对不上"
            new = marks(a.content) - marks(led.all_text())
            return f"spread_rumor：谣言里的{'、'.join(sorted(new))}没有登记过" if new else None
        if verb == "steer_truth":
            if led.sworn and a.solution.split("/")[0] != led.sworn:
                return f"steer_truth：{led.sworn} 已经按实情撒过谎，真凶不能再换"
            bad = next((f for f in led.facts.values() if f.clears and f.clears == a.solution.split("/")[0]), None)
            return f"steer_truth：{bad.id} 已经排除了 {bad.clears}" if bad else None
        if verb in ("add_fact", "place_item"):
            if len(led.owing(self.memory.threads, self._now)) + self._adding >= MAX_FACTS:
                return f"{verb}：已经欠着 {MAX_FACTS} 件新事实，先收掉旧的"
            if self.closing(self._now):
                return f"{verb}：快到结尾了，不能再添新东西"
            self._adding += 1
        if verb == "place_item":
            if not host.entity_exists(a.holder, "location"):
                return "place_item.holder 必须是地点：放在人身上，玩家永远拿不到"
            new = marks(a.desc) - marks(led.all_text())
            if host.truth_culprit() and new:  # type: ignore[attr-defined]
                return f"place_item：命案里的物证只能由游戏给（{'、'.join(sorted(new))}）"
        if verb == "add_fact":
            if a.id in led.facts:
                return f"add_fact：{a.id} 已经登记过，不能改"
            th = self.memory.threads.get(a.thread)
            if a.thread not in self._opening and not (th and th.status == "open"):
                return f"add_fact.thread={a.thread} 不是开着的线程"
            if not host.entity_exists(a.known_by, "npc") or a.known_by == "player" or not host.entity_alive(a.known_by):
                return f"add_fact.known_by={a.known_by} 不是活着的人"
            culprit = host.truth_culprit()  # type: ignore[attr-defined]
            if a.clears and a.clears == culprit:
                return f"add_fact：排除 {a.clears} 和真相冲突"
            new = marks(a.text) - marks(led.all_text())
            if culprit and new:
                return f"add_fact：命案里的物证和人数只能由游戏给（{'、'.join(sorted(new))}）"
        return None

    def _why_not_closed(self, op) -> str | None:
        e = next((e for e in self.memory.chronicle if e.id == op.evidence), None)
        th = self.memory.threads[op.id]
        if e is None:
            return f"没有事件 {op.evidence or '（没填 evidence）'}"
        if "player" not in e.witnesses and e.actor != "player":
            return f"{e.id} 玩家没有见到"
        if e.tick < th.opened_tick:
            return f"{e.id} 发生在开线之前"
        if e.data.get("mode") in ("lie", "guess") or e.type in ("rumor_heard", "whisper"):
            return f"{e.id} 只是谎话、猜测或传言"
        m = self.ledger.memo(e.data.get("basis") or "")  # type: ignore[union-attr]
        if m is not None and m.kind in ("said", "lied"):
            return f"{e.id} 只是他把自己说过的话又说了一遍"
        owed = "".join(f.text for f in self.ledger.facts.values() if f.thread == op.id)  # type: ignore[union-attr]
        if not related(self.adapter.tell(e), th.desc + owed, self.adapter.names()):  # type: ignore[attr-defined]
            return f"{e.id} 和这条线不相干"
        return None

    def _check_beat(self, beat: Beat, now: int, notes: list[str]) -> Beat | None:
        for call in list(beat.verbs):
            err = self._check_call(call)
            if err and self.ledger is not None and call.verb in ("npc_say", "spread_rumor") and len(beat.verbs) > 1:
                notes.append(f"去掉 {beat.id} 里的一句：{err}")
                beat.verbs.remove(call)
                continue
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
            elif self.ledger is not None and op.op == "close" and (why := self._why_not_closed(op)):
                notes.append(f"线程 {op.id} 不能 close：{why}")
            elif self.ledger is not None and op.op == "abandon" and any(f.thread == op.id for f in self.ledger.open_facts()):
                notes.append(f"线程 {op.id} 不能 abandon：它名下还有登记过的事没收")
            else:
                ops.append(op)
        freed = sum(1 for op in ops if op.op in ("close", "abandon"))
        room = max(0, MAX_OPEN_THREADS - len(self.memory.open_threads()) + freed)
        if self.ledger is not None and opens and self.closing(self._now):
            notes.append("快到结尾了，不能再开新线")
            opens = []
        for op in opens[room:]:
            notes.append(f"线程 {op.id} 未开：已开 {MAX_OPEN_THREADS} 条（上限），先 close/abandon 旧线")
        return ops + opens[:room]

    def strip(self, d, verdicts: dict[str, str], notes: list[str]) -> None:
        """拿掉审稿退回的部分。只是一句话不行，就只去掉那句；别的动作不行，整个 Beat 不要。"""
        notes += [f"审稿退回：{why}" for why in verdicts.values()]
        if "whisper" in verdicts:
            d.whisper = ""
        kept = []
        for i, b in enumerate(getattr(d, "beats", [])):
            bad = {j for j in range(len(b.verbs)) if f"beat:{i}:{j}" in verdicts}
            if any(b.verbs[j].verb not in ("npc_say", "spread_rumor") for j in bad) or bad and len(bad) == len(b.verbs):
                continue
            b.verbs = [c for j, c in enumerate(b.verbs) if j not in bad]
            kept.append(b)
        if hasattr(d, "beats"):
            d.beats = kept
        for name, key in (("dossier_notes", "note"), ("thread_ops", "op")):
            if hasattr(d, name):
                setattr(d, name, [x for i, x in enumerate(getattr(d, name)) if f"{key}:{i}" not in verdicts])

    def validate(self, d: Decision, now: int, budget: int, verdicts: dict[str, str] | None = None) -> tuple[Decision, list[str]]:
        notes: list[str] = []
        if verdicts:
            self.strip(d, verdicts, notes)
        kept: list[Beat] = []
        self._now = now
        self._opening = {o.id for o in d.thread_ops if o.op == "open" and o.id not in self.memory.threads}
        if self.closing_soon(now):
            self._opening = set()
        spent = 0
        self._adding = 0
        for beat in d.beats:
            before = self._adding
            b = self._check_beat(beat, now, notes)
            if b is None:
                self._adding = before
                continue
            cost = sum(self.specs[c.verb].cost for c in b.verbs)
            if spent + cost > budget:
                notes.append(f"丢弃 Beat {beat.id}：超出预算（{spent}+{cost}>{budget}）")
                continue
            spent += cost
            kept.append(b)
        d.beats = kept

        if d.whisper and self.ledger is not None and (new := marks(d.whisper) - marks(self.ledger.all_text())):
            notes.append(f"低语被压下：{'、'.join(sorted(new))}没有登记过")
            d.whisper = ""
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
