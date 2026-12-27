"""雾港 Adapter：把游戏状态翻译成 Loki 能读的快照和事实，把 Loki 的动词翻译回游戏。

接真游戏时，要重写的就是这个文件（加上 verbs.py）。
"""

from __future__ import annotations

from typing import Any, Callable

from loki.host.sim import Simulation
from loki.host.case import case_for
from loki.host.verbs import SPECS, SPECS_GROUNDED, STEER_TRUTH, apply_verb
from loki.host.witness import tell
from loki.protocol import Event, VerbCall, VerbReceipt, VerbSpec


class FogHarborAdapter:
    def __init__(self, sim: Simulation, on_whisper: Callable[[str], None] | None = None):
        self.sim = sim
        self.on_whisper = on_whisper

    @property
    def w(self):
        return self.sim.w

    # ---------------------------------------------------------- 读
    def affordances(self) -> list[VerbSpec]:
        specs = SPECS_GROUNDED if self.sim.strict else SPECS
        return specs + [STEER_TRUTH] if self.w.case else specs

    def solution_alive(self, sol: str) -> bool:
        return self.w.case is not None and sol in case_for(self.w).alive()

    # 记账模式用
    def tell(self, e: Event) -> str:
        return tell(self.w, e)

    def names(self) -> list[str]:
        return [n.name for n in self.w.npcs.values()]

    def deadline(self) -> int | None:
        return case_for(self.w).d.deadline_tick if self.w.case else None

    def guilt(self, who: str) -> str:
        """真凶自己知道自己做了什么。别人没有这条记忆。"""
        if not self.w.case or who != self.truth_culprit():
            return ""
        return "是我干的。" + case_for(self.w).d.methods[self.w.case.favorite.split("/")[1]].truth.replace("凶手", "我")

    def truth_culprit(self) -> str:
        return self.w.case.favorite.split("/")[0] if self.w.case else ""

    def snapshot(self, focus: list[str]) -> dict[str, Any]:
        w, pl = self.w, self.w.player
        here = w.locations[pl.location]
        npcs = {}
        for n in w.npcs.values():
            entry: dict[str, Any] = {
                "name": n.name, "role": n.role, "location": n.location, "alive": n.alive,
                "attitude_to_player": round(n.attitude("player"), 2),
            }
            if n.faction:
                entry["faction"] = n.faction
            if n.id in focus or n.location == pl.location:
                entry.update(traits=n.traits, hp=round(n.hp, 2), beliefs=n.beliefs,
                             relations={k: round(v, 2) for k, v in n.relations.items()})
                if n.secret:
                    entry["secret_truth"] = n.secret
            npcs[n.id] = entry
        return {
            "time": {"day": w.day, "hour": w.hour, "season": w.season},
            "weather": w.weather,
            "player": {"location": pl.location, "hp": round(pl.hp, 2), "gold": pl.gold,
                       "inventory": pl.inventory},
            "here": {"id": here.id, "name": here.name, "present": w.present_at(here.id)},
            "locations": {l.id: l.name for l in w.locations.values()},
            "npcs": npcs,
            "factions": {f.id: {"name": f.name, "attitude_to_player": f.attitude_player}
                         for f in w.factions.values()},
            "clocks": {c.id: {"name": c.name, "filled": c.filled, "segments": c.segments,
                              "rule": c.desc} for c in w.clocks.values()},
            "pending": [p.model_dump() for p in w.pending],
            "items": {i.id: {"desc": i.desc, "holder": i.holder, "hidden": i.hidden}
                      for i in w.items.values()},
            "flags": {k: v for k, v in w.flags.items() if not k.startswith("_")},
            **({"case": case_for(w).board(w.tick)} if w.case else {}),
        }

    def facts(self) -> dict[str, Any]:
        """给 T0 规则层用的扁平事实表（Ruskin 式）。"""
        w = self.w
        f: dict[str, Any] = {
            "day": w.day, "hour": w.hour, "weather": w.weather, "season": w.season,
            "player.location": w.player.location, "player.hp": w.player.hp,
            "player.gold": w.player.gold,
        }
        for c in w.clocks.values():
            f[f"clock.{c.id}"] = c.filled
        for k, v in w.flags.items():
            f[f"flag.{k}"] = v
        return f

    def entity_exists(self, entity_id: str, kind: str | None = None) -> bool:
        w = self.w
        table = {
            "npc": w.npcs, "location": w.locations, "clock": w.clocks,
            "item": w.items, "faction": w.factions,
        }
        if kind:
            return entity_id in table[kind] or (kind == "npc" and entity_id == "player")
        return entity_id == "player" or any(entity_id in t for t in table.values())

    def entity_alive(self, entity_id: str) -> bool:
        n = self.w.npcs.get(entity_id)
        return n is None or n.alive

    def describe_entities(self, ids: list[str]) -> dict[str, str]:
        return {i: self.w.name_of(i) for i in ids}

    # ---------------------------------------------------------- 写
    def apply(self, call: VerbCall, cause: str = "") -> VerbReceipt:
        with self.sim.caused_by(cause):
            return apply_verb(self.sim, call, cause)

    def whisper(self, text: str, cause: str = "") -> None:
        self.sim.emit("whisper", target="player", witnesses=["player"], by_loki=True,
                      data={"text": text}, causes=[cause] if cause else [])
        if self.on_whisper:
            self.on_whisper(text)
