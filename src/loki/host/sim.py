"""雾港的规则引擎：NPC 日程、遭遇、战斗、进度钟、预定事件。

完全不知道 Loki 的存在。Loki 只能通过 verbs.py 里注册的动词影响它。
"""

from __future__ import annotations

import random
from contextlib import contextmanager
from typing import Any, Callable, Iterator, Protocol

from loki.host.case_play import CASE_ACTIONS, case_action, case_tick
from loki.host.world import NPC, PendingHappening, World
from loki.protocol import Event

# 事件类型 -> 默认重要性
IMPORTANCE = {
    "move": 0.05, "wait": 0.02, "sleep": 0.1, "rest": 0.05, "talk": 0.15,
    "npc_line": 0.35, "rumor_heard": 0.3, "help": 0.35, "give": 0.35,
    "steal": 0.45, "caught_stealing": 0.6, "attacked": 0.55, "fight": 0.5,
    "spare": 0.75, "kill": 0.9, "player_down": 0.85, "discover": 0.6,
    "clock_advanced": 0.25, "clock_filled": 0.8, "weather": 0.15,
    "visitor": 0.45, "ambush": 0.7, "theft": 0.4, "lighthouse_lit": 0.6,
    "secret_surfaced": 0.9, "npc_arrives": 0.1, "whisper": 0.2,
}

COMBAT_POWER = {"rook": 0.45, "vex": 0.7, "helga": 0.65}


class PlayerPolicy(Protocol):
    def choose(self, world: World) -> tuple[str, str | None]: ...
    def spare_or_kill(self, world: World, npc: NPC) -> str: ...
    def converse(self, world: World, npc: NPC, left: int) -> dict[str, Any] | None: ...  # 谈话里的下一句；None = 走开


class Simulation:
    def __init__(self, world: World, policy: PlayerPolicy):
        self.w = world
        self.policy = policy
        self._buffer: list[Event] = []
        self.visitor_count = 0
        self.r = random.Random(world.seed)
        self.told: set[tuple[str, str]] = set()  # 谁已经答过哪个写好的话题
        self.strict = False  # 记账模式：死人不开口、过期的台词作废。旧存档按旧规则重放，所以是开关
        self.exchange: Callable[[], list[Event]] = self.drain  # 谈话中途让导演当场反应；由 Session 接上
        self._causes: list[list[str]] = []  # 因果栈：emit 时栈顶就是这个事件的直接原因

    @contextmanager
    def caused_by(self, *ids: str) -> Iterator[None]:
        self._causes.append([i for i in ids if i])
        try:
            yield
        finally:
            self._causes.pop()

    # ---------------------------------------------------------- 公共
    def emit(self, type: str, **kw) -> Event:
        kw.setdefault("importance", IMPORTANCE.get(type, 0.3))
        kw.setdefault("causes", list(self._causes[-1]) if self._causes else [])
        ev = self.w.new_event(type, **kw)
        if "player" in ev.witnesses:
            self.w.player.known_events.append(ev.id)
        self._buffer.append(ev)
        return ev

    def drain(self) -> list[Event]:
        out, self._buffer = self._buffer, []
        return out

    def step(self) -> list[Event]:
        w = self.w
        w.tick += 1
        if w.hour == 6:
            self.weather_roll()
            self.advance_clock("storm_season", 1, reason="又一个黎明")
        self.move_npcs()
        self.run_pending()
        case_tick(self)
        if self.w.case and self.w.case.ending:  # 命案已结（死线到了）：这个 tick 不再要玩家行动
            return self.drain()
        self.ambient()
        self.hostile_encounters()
        self.player_turn()
        self.deliver_lines()
        return self.drain()

    # ---------------------------------------------------------- 时钟
    def advance_clock(self, clock_id: str, amount: int, reason: str = "", by_loki: bool = False) -> None:
        c = self.w.clocks[clock_id]
        if c.full and clock_id == "storm_season":
            return
        before = c.filled
        c.filled = min(c.segments, c.filled + amount)
        if c.filled == before:
            return
        adv = self.emit("clock_advanced", target=clock_id, by_loki=by_loki, witnesses=[],
                        data={"filled": c.filled, "segments": c.segments, "reason": reason})
        if c.full:
            with self.caused_by(adv.id):
                filled = self.emit("clock_filled", target=clock_id, by_loki=by_loki, witnesses=[],
                                   data={"name": c.name})
            self.on_clock_filled(clock_id, filled.id)

    def on_clock_filled(self, clock_id: str, cause: str) -> None:
        # Fronts：没人管的话，钟满了就会发生的"默认后果"
        if clock_id == "guild_revenge":
            self.w.pending.append(PendingHappening(at_tick=self.w.tick + 12, kind="ambush",
                                                   subject="rook", cause=cause))
            self.w.clocks[clock_id].filled = 0
        elif clock_id == "lighthouse_secret":
            self.w.pending.append(PendingHappening(at_tick=self.w.tick + 2, kind="secret_surfaced",
                                                   cause=cause))

    # ---------------------------------------------------------- 世界
    def weather_roll(self) -> None:
        r = self.r.random()
        storm_bias = 0.35 if self.w.clocks["storm_season"].filled >= 6 else 0.05
        new = "storm" if r < storm_bias else "fog" if r < 0.6 else "rain" if r < 0.75 else "clear"
        if new != self.w.weather:
            self.w.weather = new
            self.emit("weather", data={"weather": new}, witnesses=["player"])

    def move_npcs(self) -> None:
        for n in self.w.npcs.values():
            if not n.alive or not n.schedule or self.w.tick < n.pinned_until:
                continue
            target = n.schedule[0][1]
            for start, loc in n.schedule:
                if self.w.hour >= start:
                    target = loc
            if target != n.location:
                n.location = target
                if self.w.player.location == target:
                    self.emit("npc_arrives", actor=n.id, location=target)

    def run_pending(self) -> None:
        due = [p for p in self.w.pending if p.at_tick <= self.w.tick]
        self.w.pending = [p for p in self.w.pending if p.at_tick > self.w.tick]
        for p in due:
            with self.caused_by(p.cause):
                self.happen(p)

    def happen(self, p: PendingHappening) -> None:
        w, pl = self.w, self.w.player
        if p.kind == "storm":
            w.weather = "storm"
            self.emit("weather", data={"weather": "storm"}, witnesses=["player"], by_loki=p.by_loki)
        elif p.kind == "visitor":
            self.visitor_count += 1
            vid = f"visitor{self.visitor_count}"
            w.npcs[vid] = NPC(id=vid, name=p.subject or "陌生水手", role="外来者", location="harbor",
                              schedule=[(0, "harbor"), (12, "tavern")], relations={"player": 0.0})
            self.emit("visitor", actor=vid, location="harbor", by_loki=p.by_loki,
                      data={"name": w.npcs[vid].name})
        elif p.kind == "ambush":
            npc = w.npcs.get(p.subject or "rook")
            if npc is None or not npc.alive:
                npc = next((n for n in w.npcs.values() if n.alive and n.faction == "thieves_guild"), None)
            if npc is None:
                return
            npc.location = pl.location
            npc.pinned_until = w.tick + 2
            ev = self.emit("ambush", actor=npc.id, target="player", location=pl.location, by_loki=p.by_loki)
            with self.caused_by(ev.id):
                self.fight(npc, initiator=npc.id)
        elif p.kind == "theft":
            victim = w.npcs.get(p.subject) or w.npcs["dorran"]
            loss = min(victim.gold, 15)
            victim.gold -= loss
            self.emit("theft", target=victim.id, location=victim.location, by_loki=p.by_loki,
                      data={"amount": loss}, tags=["crime"])
        elif p.kind == "lighthouse_lit":
            self.emit("lighthouse_lit", location="lighthouse", by_loki=p.by_loki,
                      witnesses=[n.id for n in w.npcs.values() if n.alive and n.location == "harbor"]
                      + (["player"] if pl.location in ("harbor", "lighthouse", "tavern") else []))
        elif p.kind == "secret_surfaced":
            gb = w.npcs["greybeard"]
            if self.strict and not gb.alive:
                return
            ev = self.emit("secret_surfaced", actor="greybeard", witnesses=[], by_loki=p.by_loki,
                           data={"secret": gb.secret})
            gb.pending_lines.append({"line": "那晚灯塔不是自己熄的……是我熄的。有人付了钱。", "tone": "沙哑",
                                     "cause": ev.id})

    def ambient(self) -> None:
        r = self.r
        if self.w.hour in range(9, 18) and r.random() < 0.04:
            self.w.pending.append(PendingHappening(at_tick=self.w.tick, kind="theft", subject="dorran"))
            self.run_pending()

    def hostile_encounters(self) -> None:
        r = self.r
        for n in self.w.npcs_at(self.w.player.location):
            if n.attitude("player") < -0.5 and n.hp > 0.5 and r.random() < 0.3:
                ev = self.emit("attacked", actor=n.id, target="player", location=n.location)
                with self.caused_by(ev.id):
                    self.fight(n, initiator=n.id)
                return

    # ---------------------------------------------------------- 战斗
    def fight(self, npc: NPC, initiator: str) -> None:
        w, pl = self.w, self.w.player
        r = self.r
        p_power = 0.55 + pl.hp * 0.2 + r.random() * 0.4
        n_power = COMBAT_POWER.get(npc.id, 0.4) + npc.hp * 0.2 + r.random() * 0.4
        f = self.emit("fight", actor=initiator, target=npc.id if initiator == "player" else "player",
                      location=pl.location, data={"opponent": npc.id})
        with self.caused_by(f.id):
            self._resolve_fight(npc, p_power, n_power)

    def _resolve_fight(self, npc: NPC, p_power: float, n_power: float) -> None:
        w, pl, r = self.w, self.w.player, self.r
        if npc.faction == "thieves_guild":
            self.advance_clock("guild_revenge", 1, reason=f"与{npc.name}交手")
        if p_power >= n_power:
            npc.hp = max(0.1, npc.hp - 0.6)
            choice = self.policy.spare_or_kill(w, npc)
            if choice == "kill":
                npc.alive = False
                k = self.emit("kill", actor="player", target=npc.id, location=pl.location)
                if npc.faction == "thieves_guild":
                    with self.caused_by(k.id):
                        self.advance_clock("guild_revenge", 2, reason=f"杀了{npc.name}")
            else:
                npc.hp = 0.3
                npc.relations["player"] = min(1.0, npc.attitude("player") + 0.15)
                npc.location = "slums" if npc.location != "slums" else "harbor"
                npc.pinned_until = w.tick + 6
                self.emit("spare", actor="player", target=npc.id, location=pl.location)
        else:
            pl.hp -= 0.3 + r.random() * 0.2
            if pl.hp > 0:
                self.emit("wounded", actor=npc.id, target="player", location=pl.location,
                          data={"hp": round(pl.hp, 2)}, importance=0.45)
            if pl.hp <= 0:
                lost = pl.gold // 2
                pl.gold -= lost
                pl.hp = 0.3
                pl.location = "temple"
                self.emit("player_down", actor=npc.id, target="player", location="temple",
                          data={"gold_lost": lost}, witnesses=["player", "orsa"])

    # ---------------------------------------------------------- 玩家
    def player_turn(self) -> None:
        w, pl = self.w, self.w.player
        action, target = self.policy.choose(w)
        here = pl.location
        npc = w.npcs.get(target) if target else None
        if npc is not None and (not npc.alive or npc.location != here):
            action, npc = "wait", None

        if action == "meet" and npc:
            from loki.host.talk import meet
            meet(self, npc)
        elif action in CASE_ACTIONS:
            case_action(self, action, target)
        elif action == "move" and target in w.locations and target != here:
            pl.location = target
            self.emit("move", actor="player", location=target, data={"from": here})
        elif action == "sleep":
            pl.hp = min(1.0, pl.hp + 0.08)
            night = str((w.tick + 2) // 24)  # 22:00-05:59 算同一夜
            if w.flags.get("_asleep") != night:
                w.flags["_asleep"] = night
                self.emit("sleep", actor="player", location=here)
        elif action == "rest":
            pl.hp = min(1.0, pl.hp + 0.1)
            self.emit("rest", actor="player", location=here)
        elif action == "talk" and npc:
            self.talk(npc)
        elif action == "help" and npc:
            npc.relations["player"] = min(1.0, npc.attitude("player") + 0.15)
            self.emit("help", actor="player", target=npc.id, location=here)
        elif action == "give" and npc and pl.gold >= 5:
            pl.gold -= 5
            npc.gold += 5
            npc.relations["player"] = min(1.0, npc.attitude("player") + 0.2)
            self.emit("give", actor="player", target=npc.id, location=here, data={"amount": 5})
        elif action == "steal" and npc:
            r = self.r
            if r.random() < 0.6:
                amt = min(npc.gold, 3 + int(r.random() * 10))
                npc.gold -= amt
                pl.gold += amt
                ev = self.emit("steal", actor="player", target=npc.id, location=here,
                               data={"amount": amt}, witnesses=["player"], tags=["crime"])
            else:
                npc.relations["player"] = max(-1.0, npc.attitude("player") - 0.4)
                ev = self.emit("caught_stealing", actor="player", target=npc.id, location=here, tags=["crime"])
            if npc.faction == "thieves_guild":
                with self.caused_by(ev.id):
                    self.advance_clock("guild_revenge", 1, reason=f"偷了{npc.name}")
        elif action == "fight" and npc:
            self.fight(npc, initiator="player")
        elif action == "investigate":
            # 藏起来的东西，以及 Loki 放在明处、还没人拿走的东西
            found = [i for i in w.items.values() if i.holder == here and (i.hidden or i.placed_by_loki)]
            for item in found:
                item.hidden = False
                item.holder = "player"
                pl.inventory.append(item.id)
                self.emit("discover", actor="player", target=item.id, location=here,
                          data={"desc": item.desc}, witnesses=["player"],
                          causes=[item.placed_event] if item.placed_event else [])
            if here == "lighthouse":
                self.advance_clock("lighthouse_secret", 1, reason="调查灯塔")
            if not found:
                what = f"在「{target}」附近翻找了一阵，什么也没找到" if target else "四处查看，一无所获"
                self.emit("search_empty", actor="player", location=here, witnesses=["player"],
                          data={"note": what, "topic": target or ""})
        else:
            self.emit("wait", actor="player", location=here)

    def talk(self, npc: NPC) -> None:
        """闲聊：听到对方最近信的一条传闻。"""
        w, here = self.w, self.w.player.location
        talk = self.emit("talk", actor="player", target=npc.id, location=here)
        if npc.beliefs:
            rumor = npc.beliefs.pop(0)
            src = npc.belief_causes.pop(rumor, "")
            self.emit("rumor_heard", actor=npc.id, target="player", location=here,
                      data={"rumor": rumor}, witnesses=["player", npc.id], causes=[talk.id] + ([src] if src else []))
        if npc.id == "greybeard" and w.flags.get("_gb_talk") != str(w.day):
            w.flags["_gb_talk"] = str(w.day)
            with self.caused_by(talk.id):
                self.advance_clock("lighthouse_secret", 1, reason="与灰须交谈")

    def deliver_lines(self) -> None:
        for n in self.w.npcs_at(self.w.player.location):
            while n.pending_lines:
                line = dict(n.pending_lines.pop(0))
                cause = line.pop("cause", "")
                if self.w.tick > int(line.pop("until", self.w.tick)):
                    continue
                self.emit("npc_line", actor=n.id, target="player", location=n.location,
                          data=line, by_loki=bool(cause and not cause.startswith("e")),
                          causes=[cause] if cause else [])
