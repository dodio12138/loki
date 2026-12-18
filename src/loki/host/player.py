"""玩家策略：脚本化玩家（用于自动跑模拟）和交互式玩家（用于手动游玩）。"""

from __future__ import annotations

import random

from loki.host.world import NPC, World


class ScriptedPlayer:
    """带性格的自动玩家。默认"仁慈的探索者"：爱聊天、爱调查、几乎不下杀手。"""

    def __init__(self, seed: int = 0, mercy: float = 0.85, greed: float = 0.06):
        self.r = random.Random(seed + 991)
        self.mercy = mercy
        self.greed = greed

    def choose(self, w: World) -> tuple[str, str | None]:
        pl, r = w.player, self.r
        if w.case is not None and not w.case.ending:
            act = self._detective(w)
            if act:
                return act
        night = w.hour >= 22 or w.hour < 6
        if night:
            return ("sleep", None) if pl.location == "tavern" else ("move", "tavern")
        if pl.hp < 0.4:
            return ("rest", None) if pl.location == "temple" else ("move", "temple")

        here = [n for n in w.npcs_at(pl.location)]
        hostile = [n for n in here if n.attitude("player") < -0.5]
        options: list[tuple[float, tuple[str, str | None]]] = []
        for loc in w.locations:
            if loc != pl.location:
                options.append((0.35 / (len(w.locations) - 1), ("move", loc)))
        if pl.location in ("lighthouse", "slums", "harbor"):
            options.append((0.18, ("investigate", None)))
        else:
            options.append((0.06, ("investigate", None)))
        for n in here:
            k = len(here)
            options.append((0.28 / k, ("talk", n.id)))
            options.append((0.07 / k, ("help", n.id)))
            if pl.gold > 10 and n.gold < 10:
                options.append((0.06 / k, ("give", n.id)))
            if n.gold > 5 and (n.faction == "thieves_guild" or "吝啬" in n.traits):
                options.append((self.greed / k, ("steal", n.id)))
        for n in hostile:
            options.append((0.15, ("fight", n.id)))
        options.append((0.04, ("wait", None)))

        total = sum(wt for wt, _ in options)
        x = r.random() * total
        for wt, opt in options:
            x -= wt
            if x <= 0:
                return opt
        return ("wait", None)

    def _detective(self, w: World) -> tuple[str, str | None] | None:
        """有命案时：勘查现场、找人问话、讨好皮普，死线前按已知线索指认。"""
        from loki.host.case import Case
        pl, r = w.player, self.r
        c = Case(w.case)
        if w.tick >= c.d.deadline_tick - 4:
            alive = c.alive()
            culprit, method = alive[int(r.random() * len(alive))].split("/")
            return ("accuse", f"{culprit}|{method}")
        if w.hour >= 22 or w.hour < 6:
            return None
        todo = [k for k, t in c.d.examine.items() if k not in w.case.resolved and t.location == pl.location]
        if todo and r.random() < 0.7:
            return ("examine", todo[0])
        if [k for k in c.d.examine if k not in w.case.resolved] and pl.location != c.d.scene and r.random() < 0.3:
            return ("move", c.d.scene)
        here = [n for n in w.npcs_at(pl.location)]
        if here and r.random() < 0.5:
            n = here[int(r.random() * len(here))]
            if n.id == "pip" and n.attitude("player") < 0.4 and r.random() < 0.5:
                return ("help", "pip")
            if pl.inventory and r.random() < 0.25:
                return ("show", f"{pl.inventory[-1]}|{n.id}")
            topic = ["昨夜", "撞门", "灰须", "二十年前", "你昨晚为什么不在"][int(r.random() * 5)]
            return ("ask", f"{n.id}|{topic}")
        return None

    def spare_or_kill(self, w: World, npc: NPC) -> str:
        return "spare" if self.r.random() < self.mercy else "kill"


class InteractivePlayer:
    """从命令行读指令。输入 help 查看命令。"""

    HELP = (
        "命令：go <地点id> | talk <npc> | help <npc> | give <npc> | steal <npc> | "
        "fight <npc> | look | investigate | rest | sleep | wait | quit"
    )

    def choose(self, w: World) -> tuple[str, str | None]:
        while True:
            here = w.locations[w.player.location]
            npcs = ", ".join(f"{n.name}({n.id})" for n in w.npcs_at(here.id)) or "无人"
            print(f"\n[第{w.day}天 {w.hour:02d}:00 · {here.name} · 天气 {w.weather} · "
                  f"HP {w.player.hp:.2f} · 金币 {w.player.gold}]  在场：{npcs}")
            raw = input("> ").strip().split()
            if not raw:
                return ("wait", None)
            cmd, arg = raw[0], (raw[1] if len(raw) > 1 else None)
            if cmd == "quit":
                raise KeyboardInterrupt
            if cmd == "look":
                print(here.desc, "| 可去：", ", ".join(f"{l.name}({l.id})" for l in w.locations.values()))
                continue
            if cmd in ("help", "?") and arg is None:
                print(self.HELP)
                continue
            if cmd == "go":
                return ("move", arg)
            if cmd in ("talk", "help", "give", "steal", "fight", "investigate", "rest", "sleep", "wait"):
                return (cmd, arg)
            print(self.HELP)

    def spare_or_kill(self, w: World, npc: NPC) -> str:
        ans = input(f"{npc.name} 倒在地上。饶恕(s) 还是 杀死(k)？ ").strip().lower()
        return "kill" if ans.startswith("k") else "spare"
