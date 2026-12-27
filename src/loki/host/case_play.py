"""命案在宿主游戏里的玩法：时间表（发现尸体、死线）+ 玩家的检查 / 问 / 出示 / 指认。

玩家行动的 target 是一个字符串（PlayerPolicy 只返回一个参数），多参数用 | 连接：
  examine  "bolt"            ask  "pip|昨夜"      show  "item.letter|pip"      accuse  "vex|M1"
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from loki.host.case import case_for, match_topic
from loki.host.world import Item

if TYPE_CHECKING:  # pragma: no cover
    from loki.host.sim import Simulation

CASE_ACTIONS = {"examine", "ask", "show", "accuse"}


def case_tick(sim: "Simulation") -> None:
    w = sim.w
    if w.case is None or w.case.ending:
        return
    c = case_for(w)
    for b in c.d.beats:
        if b.at != w.tick:
            continue
        if b.kind == "discovery":
            v = w.npcs[c.d.victim]
            # 开场引子已经向玩家交代过：这两个事件只进 Loki 的编年史（witnesses 不含玩家）
            sim.emit("door_broken", actor="helga", location=c.d.scene, importance=0.6,
                     witnesses=["helga", "orsa", "pip", "rook"])
            sim.emit("body_found", target=v.id, location=c.d.scene, importance=1.0, witnesses=[],
                     data={"victim": v.name, "question": c.d.question})
        elif b.kind == "line":
            n = w.npcs.get(b.npc)
            if n and n.alive:
                if w.player.location == n.location:
                    n.pending_lines.append({"line": b.line, "tone": b.tone, "cause": ""})
                else:  # 不在场：话会传到玩家耳朵里
                    sim.emit("rumor_heard", actor=b.npc, target="player", location=w.player.location,
                             witnesses=["player"], data={"rumor": b.line})
        else:
            sim.emit("case_beat", witnesses=[], importance=0.5, data={"tier": b.tier, "detail": b.detail})
    if w.tick >= c.d.deadline_tick and not w.case.ending:
        w.case.ending = "unsolved"
        sim.emit("case_closed", witnesses=["player"], importance=1.0, data={"ending": "unsolved"})


def case_action(sim: "Simulation", action: str, target: str | None) -> None:
    w = sim.w
    here = w.player.location
    if w.case is None or w.case.ending:
        sim.emit("wait", actor="player", location=here)
        return
    c = case_for(w)
    parts = (target or "").split("|")

    if action == "examine":
        key = parts[0]
        t = c.d.examine.get(key)
        if t is None or t.location != here:
            sim.emit("wait", actor="player", location=here, data={"note": "找了找，没看到要查的东西"})
            return
        obs = c.reveal(key, t.obs)
        _clue(sim, f"你检查了{t.name}：{obs.text}", obs, key)

    elif action == "ask":
        npc_id, topic = parts[0], (parts[1] if len(parts) > 1 else "")
        n = w.npcs.get(npc_id)
        if n is None or not n.alive or n.location != here:
            sim.emit("wait", actor="player", location=here)
            return
        ask = sim.emit("ask", actor="player", target=npc_id, location=here, data={"topic": topic})
        if say_known(sim, n, topic, ask.id):
            return
        # 没写过的话题：交给 Loki 即兴（player_probe 触发），宿主先给一句含糊的
        _say(sim, npc_id, f"（{n.name}想了想）……这个，我说不好。", causes=[ask.id], probe=True, topic=topic)

    elif action == "show":
        item_id, npc_id = parts[0], (parts[1] if len(parts) > 1 else "")
        n = w.npcs.get(npc_id)
        item = w.items.get(item_id)
        if n is None or not n.alive or n.location != here or item is None or item_id not in w.player.inventory:
            sim.emit("wait", actor="player", location=here)
            return
        ev = sim.emit("show", actor="player", target=npc_id, location=here,
                      data={"item": item_id, "desc": item.desc})
        if item.owner and item.owner == npc_id:
            n.relations["player"] = max(-1.0, n.attitude("player") - 0.15)
            line = f"（{n.name}脸色一变）……这东西，你从哪儿弄来的？"
        elif item.owner == c.d.victim and npc_id == "pip":
            line = "（皮普盯着它，眼圈红了）……那是爷爷的。"
        else:
            # 记账模式下不替他说“没见过”：说没说过、见没见过，要算数
            line = f"（{n.name}看了一眼，没有说话）" if sim.strict else f"（{n.name}看了一眼）没见过。"
        _say(sim, npc_id, line, causes=[ev.id], probe=True, topic=f"出示：{item.desc}")

    elif action == "accuse":
        culprit, method = parts[0], (parts[1] if len(parts) > 1 else "")
        if method not in c.d.methods:
            sim.emit("wait", actor="player", location=here)
            return
        w.case.accusation = {"culprit": culprit, "method": method}
        ending = c.judge(culprit, method)
        w.case.ending = ending
        acc = sim.emit("accusation", actor="player", target=culprit if culprit in w.npcs else None,
                       location=here, importance=1.0,
                       data={"culprit": culprit, "method": method, "method_name": c.d.methods[method].name})
        with sim.caused_by(acc.id):
            sim.emit("case_closed", witnesses=["player"], importance=1.0, data={"ending": ending})


def say_known(sim: "Simulation", n, topic: str, cause: str, talking: bool = False) -> bool:
    """写好的证词和说法：话题对得上就由宿主回答。返回答没答。

    talking：玩家说的是整句话。单字关键词不算（“你信不信”不是在问那封信），答过的也不再背一遍，交给导演。
    """
    c, npc_id = case_for(sim.w), n.id

    def hit(keys: list[str]) -> bool:
        return any(k in topic for k in keys if len(k) > 1) if talking else match_topic(topic, keys)
    for i, t in enumerate(c.d.testimony):
        if npc_id in t.npcs() and hit(t.topics) and not (talking and (npc_id, f"t{i}") in sim.told):
            if n.attitude("player") < t.min_attitude:
                _say(sim, npc_id, t.refuse, causes=[cause], probe=True, topic=topic, refused=True)
                return True
            obs = c.reveal(f"t{i}", t.obs)
            text = obs.text
            if sim.strict and isinstance(t.npc, list) and not text.startswith(n.name):
                text = text.replace(n.name, "我")  # 几个人都能说的证词，说到自己头上要用“我”
            sim.told.add((npc_id, f"t{i}"))
            _say(sim, npc_id, text, causes=[cause], topic=topic, clue=obs.id)
            if obs.item:
                _give_item(sim, obs.item)
            return True
    for key, line in c.d.lines.get(npc_id, {}).items():
        if hit([key]) and not (talking and (npc_id, key) in sim.told):
            sim.told.add((npc_id, key))
            _say(sim, npc_id, line, causes=[cause], topic=topic)
            return True
    return False


def _clue(sim: "Simulation", text: str, obs, key: str) -> None:
    w = sim.w
    sim.emit("clue", actor="player", location=w.player.location, witnesses=["player"], importance=0.6,
             data={"text": text, "clue": obs.id, "key": key})
    if obs.item:
        _give_item(sim, obs.item)


def _give_item(sim: "Simulation", spec) -> None:
    w = sim.w
    if spec.id in w.items:
        return
    w.items[spec.id] = Item(id=spec.id, desc=spec.desc, holder="player", owner=spec.owner)
    w.player.inventory.append(spec.id)
    sim.emit("discover", actor="player", target=spec.id, location=w.player.location,
             data={"desc": spec.desc}, witnesses=["player"])


def _say(sim: "Simulation", npc_id: str, line: str, causes: list[str], topic: str = "",
         probe: bool = False, clue: str = "", refused: bool = False) -> None:
    w = sim.w
    sim.emit("testimony", actor=npc_id, target="player", location=w.player.location,
             witnesses=["player", npc_id], causes=causes, importance=0.5 if clue else 0.3,
             data={"line": line, "topic": topic, "probe": probe, "clue": clue, "refused": refused})
