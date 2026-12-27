"""坐下来谈：一次谈话算一小时，里面能来回几句。只在记账模式下用。

玩家每次可以：直接说话、追问对方说过的一句、把线索摆出来、拿线索对质那句话。
写好的证词照常由宿主回答；其余的当场交给导演，用对方自己的记忆来答。导演没答上来，宿主补一个沉默，不让玩家对着空气说话。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from loki.host.case_play import say_known
from loki.host.world import NPC

if TYPE_CHECKING:  # pragma: no cover
    from loki.host.sim import Simulation

TURNS = 5  # 一小时里最多几个来回


def meet(sim: "Simulation", npc: NPC) -> None:
    w, here = sim.w, sim.w.player.location
    sim.talk(npc)
    sim.exchange()
    for left in range(TURNS, 0, -1):
        if not npc.alive or npc.location != here or w.player.location != here:
            return
        x = sim.policy.converse(w, npc, left)
        if not x:
            return
        _turn(sim, npc, x)
    sim.emit("talk_over", actor=npc.id, target="player", location=here, data={"text": f"{npc.name}摆摆手，这会儿不想再说了。"})
    sim.exchange()


def _turn(sim: "Simulation", npc: NPC, x: dict[str, Any]) -> None:
    w, here = sim.w, sim.w.player.location
    text, said, clue = (str(x.get(k) or "").strip() for k in ("text", "said", "clue"))
    name = npc.name
    if said and clue:
        how, spoken, deed = "confront", f"你说过『{said.rstrip('。')}』。那这个怎么说：{clue}", f"外乡人拿「{clue}」质问{name}说过的「{said}」"
    elif said:
        how, spoken, deed = "press", f"你说『{said.rstrip('。')}』，是这样吗？", f"外乡人追问{name}说过的「{said}」"
    elif clue:
        how, spoken, deed = "show", f"你看看这个：{clue}", f"外乡人把这件事摆到{name}面前：{clue}"
    else:
        how, spoken, deed = "say", text, f"外乡人对{name}说「{text}」"
    if text and how != "say":
        spoken, deed = f"{spoken} {text}", f"{deed}，还说「{text}」"
    known = how == "say" and sim.w.case is not None
    ask = sim.emit("ask", actor="player", target=npc.id, location=here,
                   data={"topic": text or clue or said, "how": how, "spoken": spoken, "deed": deed, "said": said, "clue": clue})
    item = w.items.get(str(x.get("item") or ""))
    if item is not None and item.owner == npc.id:
        npc.relations["player"] = max(-1.0, npc.attitude("player") - 0.15)
    if known and say_known(sim, npc, text, ask.id, talking=True):
        sim.exchange()
        return
    ask.data["probe"] = True
    if not any(e.type == "npc_line" and e.actor == npc.id for e in sim.exchange()):
        sim.emit("testimony", actor=npc.id, target="player", location=here, witnesses=["player", npc.id], causes=[ask.id],
                 data={"line": f"（{name}看着你，没有接话。）", "topic": ask.data["topic"], "probe": False, "clue": "", "refused": False})
        sim.exchange()
