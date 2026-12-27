"""被动激活层：决定 Loki 要不要醒、醒到哪一级。

Loki 平时是睡着的。只有时钟、阈值、故事模式、自己定的闹钟、叙事债务
这些信号才会叫醒它。每种信号带冷却，防止过度干预。
"""

from __future__ import annotations

from typing import Any

from loki.core.masks import Mask
from loki.core.memory import LokiMemory
from loki.protocol import TIER_ORDER, Event, SifterHit, Trigger

ABANDON_DEBT = 2.0  # 拖欠到预计时长的两倍还没收，自动作废
BIG_EVENTS = {"kill", "player_down", "secret_surfaced", "lighthouse_lit", "visitor", "ambush"}


class TriggerEngine:
    def __init__(self, mask: Mask):
        self.mask = mask
        self.cooldowns: dict[str, int] = {}

    def _ready(self, key: str, now: int, cd: int) -> bool:
        if now < self.cooldowns.get(key, -10**9):
            return False
        self.cooldowns[key] = now + cd
        return True

    def check(
        self,
        now: int,
        hour: int,
        events: list[Event],
        hits: list[SifterHit],
        pacing: dict[str, Any],
        memory: LokiMemory,
        facts: dict[str, Any],
    ) -> list[Trigger]:
        t: list[Trigger] = []
        shy = 1.5 - self.mask.intervention  # 越"隐形"的面具，冷却越长

        if hour == 6:
            t.append(Trigger(type="dawn", tier="T0", detail=f"第{facts.get('day')}天黎明"))

        for e in events:
            if e.type == "clock_filled":
                t.append(Trigger(type="clock_filled", tier="T2", ref=e.target, event_id=e.id,
                                 detail=f"进度钟「{e.data.get('name')}」满格"))
            elif e.type == "clock_advanced":
                filled, seg = e.data.get("filled", 0), e.data.get("segments", 99)
                if filled == seg - 1 and self._ready(f"near:{e.target}", now, 24):
                    t.append(Trigger(type="clock_near", tier="T1", ref=e.target, event_id=e.id,
                                     detail=f"进度钟 {e.target} 只差一格"))
            elif e.type == "sleep" and memory.since(memory.reflected_until):
                t.append(Trigger(type="nightfall", tier="T3", event_id=e.id,
                                 detail="玩家入睡，适合反思与整理记忆"))
            elif e.type == "discover" and e.target in {p.item_id for p in memory.plants.values()}:
                t.append(Trigger(type="plant_found", tier="T1", ref=e.target, event_id=e.id,
                                 detail="玩家发现了 Loki 埋下的线索"))
            elif e.type == "case_beat":
                t.append(Trigger(type="case_beat", tier=e.data.get("tier", "T1"), event_id=e.id,
                                 detail=e.data.get("detail", "")))
            elif e.type == "body_found":
                t.append(Trigger(type="body_found", tier="T2", ref=e.target, event_id=e.id,
                                 detail=f"命案：{e.data.get('question')}"))
            elif e.type == "ask" and e.data.get("probe"):
                must = {"confront": "他必须正面回应这一条：解释、改口、反咬或露怯，不能装没听见，也不能直接认罪",
                        "press": "他要接住这句：坚持、补一点自己真知道的，或者露出为难"}.get(e.data.get("how", ""), "要让人听得出是在回答这句话")
                t.append(Trigger(type="player_probe", tier="T1", ref=e.target, event_id=e.id,
                                 detail=f"玩家当面对 {e.target} 说：「{e.data.get('spoken')}」。用 npc_say 让他当场回答，只写他这一句；{must}"))
            elif (e.type == "testimony" and e.data.get("probe")) or e.type == "show":
                what = e.data.get("topic") or e.data.get("desc", "")
                who = e.actor if e.type == "testimony" else e.target
                refused = "（对方不信任玩家，刚拒绝了回答：保持闪躲，最多漏一句含糊的话）" if e.data.get("refused") else ""
                t.append(Trigger(type="player_probe", tier="T1", ref=who, event_id=e.id,
                                 detail=f"玩家当面试探 {who}：「{what}」{refused}。NPC 的反应由你来写（npc_say，同一小时送达）"))
            elif e.type == "search_empty" and e.data.get("topic") and memory is not None \
                    and self._ready("probe:search", now, 3):
                t.append(Trigger(type="player_probe", tier="T1", event_id=e.id,
                                 detail=f"玩家在 {e.location} 翻找「{e.data['topic']}」，一无所获。"
                                        "如果这是你的台词引出来的，考虑让东西真的出现（place_item 放在这里）或给个说法"))
            elif e.type == "accusation":
                t.append(Trigger(type="finale", tier="T3", event_id=e.id,
                                 detail="玩家做出了指认，案子了结：把这件事写成镇上流传的传说"))
            elif e.type in BIG_EVENTS and self._ready(f"big:{e.type}", now, int(6 * shy)):
                t.append(Trigger(type="big_event", tier="T1", ref=e.id, event_id=e.id,
                                 detail=f"重大事件：{e.type}"))

        for h in hits:
            key = f"sift:{h.pattern}:{sorted(h.bindings.items())}:{h.progress}"
            if h.complete:
                t.append(Trigger(type="sifter_complete", tier="T2", ref=h.pattern,
                                 detail=f"故事成形：{h.description}"))
            elif self._ready(key, now, 24):
                t.append(Trigger(type="sifter_partial", tier="T1", ref=h.pattern,
                                 detail=f"故事进行中（{h.progress}）：{h.description}"))

        if pacing["calm_hours"] >= 18 and pacing["phase"] != "relax" and \
                self._ready("boredom", now, int(24 * shy)):
            t.append(Trigger(type="boredom", tier="T1", detail=f"已平静 {pacing['calm_hours']} 小时"))

        if facts.get("player.hp", 1) < 0.35 and self._ready("danger", now, 12):
            t.append(Trigger(type="danger", tier="T1", detail="玩家濒危"))

        due = [a for a in memory.alarms if a["at_tick"] <= now]
        if due:
            memory.alarms = [a for a in memory.alarms if a["at_tick"] > now]
            for a in due:
                t.append(Trigger(type="alarm", tier="T1", detail=f"自己定的闹钟：{a['reason']}"))

        # 拖欠到两倍时长还没收的线程：自动作废，别让它一直叫醒 Loki
        for th in memory.open_threads():
            if th.debt(now) >= ABANDON_DEBT:
                th.status = "abandoned"
                th.progress.append(f"[t{now}] abandon: 拖欠过久，自动作废")
        # 到期的线程合并成一个触发：只点名最欠的那条，其余在 detail 里带过
        due = sorted((th for th in memory.open_threads()
                      if th.debt(now) >= 1.0 and self._ready(f"thread:{th.id}", now, 24)),
                     key=lambda th: -th.debt(now))
        if due:
            top = due[0]
            more = f"（另有 {len(due) - 1} 条到期：{'、'.join(th.id for th in due[1:])}）" if len(due) > 1 else ""
            t.append(Trigger(type="thread_due", tier="T2", ref=top.id,
                             detail=f"伏笔到期未回收：{top.desc}{more}。优先 close 兑现，而不是再开新线"))
        return t


def top_tier(triggers: list[Trigger]) -> str:
    return max((tr.tier for tr in triggers), key=lambda x: TIER_ORDER[x])
