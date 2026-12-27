"""把事件讲给在场的人听：用第三人称，一句话。返回空串表示不值得记。"""

from __future__ import annotations

from loki.core.ledger import Ledger
from loki.host.case import load_case
from loki.host.world import World
from loki.protocol import Event


def tell(w: World, e: Event) -> str:
    n, d, t = w.name_of, e.data, e.type
    a, b = n(e.actor) if e.actor else "", n(e.target) if e.target else ""
    if t in ("npc_line", "testimony"):
        line = str(d.get("line", ""))
        return "" if d.get("probe") or line.startswith("（") else f"{a}说：「{line}」"
    return {
        "rumor_heard": f"{a}说：「{d.get('rumor')}」",
        "ask": str(d.get("deed") or f"外乡人问{b}「{d.get('topic')}」"),
        "show": f"外乡人拿{d.get('desc')}给{b}看",
        "clue": str(d.get("text", "")),
        "discover": f"外乡人找到了{d.get('desc')}",
        "help": f"外乡人帮了{b}一把",
        "give": f"外乡人给了{b}几枚钱",
        "steal": f"外乡人偷了{b}的钱，没人发现",
        "caught_stealing": f"外乡人偷{b}的钱，被当场抓住",
        "attacked": f"{a}扑向外乡人",
        "ambush": f"{a}伏击外乡人",
        "spare": f"外乡人打倒了{b}，又放过了",
        "kill": f"外乡人杀了{b}",
        "player_down": f"{a}把外乡人打倒在地",
        "theft": f"{b}的钱袋被割了",
        "lighthouse_lit": "旧灯塔夜里亮了一下，又熄了",
        "visitor": f"{d.get('name')}坐小船上了岸",
        "door_broken": "海尔格撞开灯室的铁门，灰须倒在灯台下，已经凉了",
        "secret_surfaced": f"{a}承认：{d.get('secret')}",
        "accusation": f"外乡人当众指认{b or '没有人'}，{d.get('method_name')}",
    }.get(t, "")


def start_ledger(w: World, canon: list[str]) -> Ledger:
    """开局：每个人本来就知道的事。命案里还有他对外的说法。"""
    led = Ledger(public="".join(canon) + "".join(n.name + n.role for n in w.npcs.values()))
    d = load_case(w.case.id) if w.case else None
    if d:
        led.public += "".join(d.intro) + d.title + d.question
    for n in w.npcs.values():
        if not n.alive:
            continue
        led.remember(n.id, "knew", f"我是{n.role}", w.tick)
        if n.secret:
            led.remember(n.id, "knew", n.secret, w.tick)
        for topic, line in (d.lines.get(n.id, {}) if d else {}).items():
            led.remember(n.id, "knew", f"关于「{topic}」，我对外都这么说：{line}", w.tick, stance=True)
    return led
