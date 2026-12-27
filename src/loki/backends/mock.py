"""离线 Mock 导演：用启发式模板产出合法决策。

用途：① 不接任何模型也能跑通整个循环；② LLM 出错时的降级兜底；③ 回归测试的确定性基线。
它故意"笨"一些——真正的叙事智力来自 LLM，Mock 只证明管线和记账是通的。
"""

from __future__ import annotations

import random
from typing import Any

from pydantic import BaseModel

from loki.backends.base import Task
from loki.core.masks import MASKS
from loki.protocol import (
    Beat, Decision, DossierNote, LegendSpec, PlantSpec, Reflection, ScheduleItem, ThreadOp,
    VerbCall, WakeContext,
)


def _name(wake: WakeContext, eid: str) -> str:
    if eid == "player":
        return "外乡人"
    n = wake.world.get("npcs", {}).get(eid)
    return n["name"] if n else wake.world.get("locations", {}).get(eid, eid)


def _alive(wake: WakeContext, eid: str) -> bool:
    n = wake.world.get("npcs", {}).get(eid)
    return bool(n and n.get("alive"))


class MockBackend:
    name = "mock"

    def generate(self, task: Task, wake: WakeContext, system: str, user: str,
                 out_model: type[BaseModel]) -> BaseModel:
        if task == "reflect":
            return self.reflect(wake)
        d = self.decide(wake)
        return self.ground(d, wake) if wake.world.get("ledger") else d

    def ground(self, d: Decision, wake: WakeContext) -> Decision:
        """记账模式：模板台词一律算猜测；有人当面问，就照被问的人自己的记忆答一句。"""
        why = next((t.event_id for t in wake.triggers if t.event_id), "") or ""
        for b in d.beats:
            for c in b.verbs:
                if c.verb == "npc_say":
                    c.args |= {"mode": "guess", "basis": ""}
                elif c.verb == "spread_rumor":
                    c.args |= {"basis": ""}
        for op in d.thread_ops:
            if op.op == "close":
                op.evidence = why
        ask = next((t for t in wake.triggers if t.type == "player_probe" and t.ref and "拒绝了回答" not in t.detail), None)
        mine = [m for m in wake.world["ledger"]["memories"].get(ask.ref or "", []) if (" 见过" in m or " 听说" in m) and "外乡人问" not in m] if ask else []
        if ask and mine:
            m = random.Random(wake.wake_id).choice(mine)
            head, text = m.split("：", 1)
            d.beats.append(Beat(id=f"{wake.wake_id}.m", kind="callback", summary="照记忆答一句", verbs=[VerbCall(verb="npc_say", args={
                "npc": ask.ref, "line": ("我亲眼见的：" if " 见过" in head else "我听来的：") + text, "tone": "低声",
                "mode": "memory", "basis": m.split(" ", 1)[0]})]))
        return d

    # ------------------------------------------------------------------ 决策
    def decide(self, wake: WakeContext) -> Decision:
        r = random.Random(wake.wake_id)
        mask = MASKS.get(wake.mask, MASKS["trickster"])
        d = Decision(intent="", rationale="mock")
        types = {t.type: t for t in wake.triggers}
        npcs = wake.world.get("npcs", {})
        alive = [i for i, n in npcs.items() if n.get("alive")]
        here = wake.world["player"]["location"]
        seq = 0

        def beat(kind: str, summary: str, verbs: list[tuple[str, dict[str, Any]]],
                 plants: list[PlantSpec] | None = None, uses: list[str] | None = None) -> None:
            nonlocal seq
            seq += 1
            d.beats.append(Beat(id=f"{wake.wake_id}.b{seq}", kind=kind, summary=summary,
                                verbs=[VerbCall(verb=v, args=a) for v, a in verbs],
                                plants=plants or [], uses_plants=uses or []))

        open_ids = {t["id"] for t in wake.threads_open}
        plants = {p["id"]: p for p in wake.plants_unrevealed}
        ever_planted = set(plants) | {p["id"] for p in wake.plants_revealed}

        # 1) 成形的故事：放大它
        for hit in [h for h in wake.sifter_hits if h.complete]:
            b = hit.bindings
            if hit.pattern == "mercy_thrice" and _alive(wake, b.get("enemy", "")):
                e = b["enemy"]
                tid = f"th.{e}_debt"
                beat("callback", f"{_name(wake, e)}被放过三次，开始欠下人情", [
                    ("shift_attitude", {"npc": e, "toward": "player", "delta": 0.3}),
                    ("npc_say", {"npc": e, "line": "……第三次了。鼠巷的规矩，欠命要还命。", "tone": "低沉"}),
                    ("spread_rumor", {"npc": r.choice([i for i in ("mira", "dorran", "pip") if i in alive] or alive),
                                      "about": "player",
                                      "content": f"听说那外乡人放过{_name(wake, e)}三回——不是圣人就是傻子。"}),
                ])
                if tid not in open_ids:
                    d.thread_ops.append(ThreadOp(op="open", id=tid, desc=f"{_name(wake, e)}欠玩家一条命，他会怎么还？",
                                                 payoff_in_hours=72))
                d.dossier_notes.append(DossierNote(entity="player", note="一再心软；敌人开始欠他的情"))
                d.intent = "把玩家的仁慈变成一笔会回来的债"
            elif hit.pattern == "bitten_hand":
                n = b.get("n", "")
                d.whisper = "喂过的狗，也会咬手。"
                d.dossier_notes.append(DossierNote(entity=n, note="受过玩家恩惠，却反咬一口"))
                d.intent = "让玩家记住这次背叛"
            elif hit.pattern == "habitual_thief":
                beat("complication", "公会注意到了这个新同行", [
                    ("advance_clock", {"clock": "guild_revenge", "amount": 1}),
                    ("npc_say", {"npc": "vex", "line": "在我的地盘干活，要交份子钱。", "tone": "微笑"}),
                ] if _alive(wake, "vex") else [("advance_clock", {"clock": "guild_revenge", "amount": 1})])
                d.intent = "偷窃有代价"
            elif hit.pattern == "haunted_return":
                beat("omen", "旧地重游，雾气格外浓", [("set_weather", {"kind": "fog"})])
                d.whisper = "这里的石头还记得血的颜色。"
            elif hit.pattern == "greybeard_trust" and _alive(wake, "greybeard") and "clue.keeper_log" not in ever_planted:
                beat("setup", "灰须松口，灯塔里埋下看守日志", [
                    ("npc_say", {"npc": "greybeard", "line": "灯塔……夜里别去。要去，就去顶层。", "tone": "犹豫"}),
                    ("place_item", {"item_id": "item.keeper_log", "desc": "一本被海水泡皱的看守日志，最后一页被撕掉了",
                                    "holder": "lighthouse", "hidden": True}),
                ], plants=[PlantSpec(id="clue.keeper_log", item_id="item.keeper_log",
                                     desc="日志最后一页记着：熄灯那夜，有人付钱让看守离开。付钱的人戴着公会的戒指。")])
                d.thread_ops.append(ThreadOp(op="open", id="th.lighthouse_night", desc="灯塔熄灭那夜到底发生了什么",
                                             payoff_in_hours=96))
                d.intent = "为灯塔之秘埋下第一条线索"

        # 2) 进度钟满格
        filled = types.get("clock_filled")
        if filled and filled.ref == "guild_revenge":
            if mask.twist_appetite >= 0.5 and _alive(wake, "mira") and "clue.mira_bribed" not in ever_planted:
                beat("complication", "公会不亲自动手，而是收买了米拉", [
                    ("place_item", {"item_id": "item.guild_coin", "desc": "一枚刻着老鼠的公会铜币，藏在酒馆柜台下",
                                    "holder": "tavern", "hidden": True}),
                    ("npc_say", {"npc": "mira", "line": "今晚……你最好早点睡。别喝最后那杯。", "tone": "闪躲"}),
                ], plants=[PlantSpec(id="clue.mira_bribed", item_id="item.guild_coin",
                                     desc="维克丝用旧债要挟米拉，要她把玩家的行踪报给公会。")])
                d.thread_ops.append(ThreadOp(op="open", id="th.mira_bribed", desc="米拉是否被公会收买",
                                             payoff_in_hours=48))
                d.schedule.append(ScheduleItem(in_hours=30, reason="看看玩家有没有发现公会铜币"))
                d.intent = "让报复从最信任的人那里来"
            else:
                d.whisper = "老鼠们在磨牙。"
                d.intent = "让玩家感到报复将至"
        elif filled and filled.ref == "lighthouse_secret":
            uses = [p for p in plants if p == "clue.keeper_log"]
            beat("reveal" if uses else "callback", "灯塔之秘浮出水面", [
                ("schedule_happening", {"in_hours": 3, "kind": "lighthouse_lit", "subject": ""}),
            ], uses=uses)
            if "th.lighthouse_night" in open_ids:
                d.thread_ops.append(ThreadOp(op="close", id="th.lighthouse_night", desc="灰须承认了那晚的事"))

        # 3) 发现了埋下的线索：兑现
        if "plant_found" in types:
            item = types["plant_found"].ref
            for pid, p in plants.items():
                if p.get("item_id") == item:
                    verbs: list[tuple[str, dict[str, Any]]] = []
                    if pid == "clue.mira_bribed" and _alive(wake, "mira"):
                        verbs = [
                            ("npc_say", {"npc": "mira", "line": "……你找到了。是维克丝拿我的旧债逼我。我没往你酒里放东西，我发誓。",
                                         "tone": "哽咽"}),
                            ("shift_attitude", {"npc": "mira", "toward": "vex", "delta": -0.3}),
                        ]
                    elif pid == "clue.keeper_log":
                        verbs = [("advance_clock", {"clock": "lighthouse_secret", "amount": 1})]
                    beat("reveal", f"玩家找到了 {pid}，真相露出一角", verbs, uses=[pid])
                    d.whisper = "你手里握着的，比你以为的更沉。"
                    th = pid.replace("clue.", "th.")
                    if th in open_ids:
                        d.thread_ops.append(ThreadOp(op="close", id=th, desc="玩家拿到了物证，当事人摊牌"))
                    d.intent = "兑现埋下的线索"

        # 4) 伏笔到期：用老线索做反转或收束
        due = types.get("thread_due")
        if due:
            th_id = due.ref or ""
            pid = th_id.replace("th.", "clue.")
            if pid in plants and plants[pid]["age_h"] >= 12:
                carrier = r.choice([i for i in alive if i not in ("vex",)] or alive)
                beat("twist", "到期的伏笔以流言的形式揭开", [
                    ("spread_rumor", {"npc": carrier, "about": "player", "content": f"有人说……{plants[pid]['desc']}"}),
                ], uses=[pid])
                d.thread_ops.append(ThreadOp(op="close", id=th_id, desc="真相以流言形式传开"))
            else:
                d.thread_ops.append(ThreadOp(op="abandon", id=th_id, desc="时机已过"))

        # 5) 濒危：温和面具给喘息，残酷面具雪上加霜
        if "danger" in types:
            if mask.cruelty < 0.6 and _alive(wake, "orsa"):
                beat("respite", "祭司恰好路过", [
                    ("move_npc", {"npc": "orsa", "location": here}),
                    ("npc_say", {"npc": "orsa", "line": "女神今天还不想收你。跟我回神殿。", "tone": "平静"}),
                ])
            else:
                beat("omen", "雨落下来，伤口更冷了", [("set_weather", {"kind": "rain"})])

        # 6) 无聊 / 需要升温：引入新东西
        if ("boredom" in types or wake.pacing.get("advice") == "escalate") and len(d.beats) < 2:
            choice = r.random()
            if choice < 0.4:
                beat("setup", "一个陌生人从海上来", [
                    ("schedule_happening", {"in_hours": 2, "kind": "visitor",
                                            "subject": r.choice(["独眼水手", "灰袍旅人", "沉默的女商人"])}),
                ])
            elif choice < 0.7:
                beat("omen", "灯塔在夜里亮了一下", [
                    ("schedule_happening", {"in_hours": max(1, 22 - wake.hour) if wake.hour < 22 else 1,
                                            "kind": "lighthouse_lit", "subject": ""}),
                ])
            else:
                carrier = r.choice(alive)
                beat("setup", "一条关于灯塔的旧传闻", [
                    ("spread_rumor", {"npc": carrier, "about": "greybeard",
                                      "content": "灰须以前不是乞丐。他在灯塔上住过好多年。"}),
                ])

        # 7) 故事进行中：轻推一下
        for hit in [h for h in wake.sifter_hits if not h.complete][:1]:
            if hit.pattern == "mercy_thrice" and not d.beats:
                carrier = r.choice([i for i in ("mira", "pip", "dorran") if i in alive] or alive)
                beat("setup", "仁慈的名声开始流传", [
                    ("spread_rumor", {"npc": carrier, "about": "player", "content": "外乡人打架从不下死手。"}),
                ])

        if not d.whisper and d.beats and r.random() < mask.whisper_rate * 0.4:
            d.whisper = r.choice(["雾里有东西在听。", "潮水记得一切。", "你确定那是你自己的主意吗？"])
        if not d.intent:
            d.intent = "顺势而为" if d.beats else "静观其变"
        if not wake.agenda:
            d.agenda = ["弄清这个外乡人是哪种人", "让灯塔的秘密在合适的时候浮出水面", "让盗贼公会的账有人来还"]
        return d

    # ------------------------------------------------------------------ 反思
    def reflect(self, wake: WakeContext) -> Reflection:
        mask = MASKS.get(wake.mask, MASKS["trickster"])
        out = Reflection(rationale="mock reflection")
        templates = {
            "kill": ("据说外乡人在{loc}杀了{t}，血顺着石缝流进了海里。", 0.2),
            "spare": ("镇上有人说，外乡人的刀从不见血——{t}就是活证据。", 0.4),
            "player_down": ("{a}把外乡人打得爬不起来，是神殿的人把他拖回去的。", 0.3),
            "secret_surfaced": ("老灰须终于开口说了灯塔那晚的事。", 0.1),
            "lighthouse_lit": ("旧灯塔又亮了，老人们说那是沉船的冤魂在找路。", 0.6),
            "caught_stealing": ("外乡人手脚不干净，被{t}当场抓住。", 0.3),
            "visitor": ("又有陌生人从雾里上岸了。", 0.2),
        }
        seen: set[str] = set()
        for e in wake.recent_events:
            tpl = templates.get(e["type"])
            if not tpl or e["type"] in seen:
                continue
            seen.add(e["type"])
            text, dist = tpl
            out.legends.append(LegendSpec(
                text=text.format(loc=_name(wake, e.get("location") or ""), t=_name(wake, e.get("target") or ""),
                                 a=_name(wake, e.get("actor") or "")),
                about=[x for x in (e.get("actor"), e.get("target")) if x],
                source_event_ids=[e["id"]], distortion=round(min(1.0, dist + mask.mystery * 0.3), 2)))
        counts: dict[str, int] = {}
        for e in wake.recent_events:
            if e.get("actor") == "player":
                counts[e["type"]] = counts.get(e["type"], 0) + 1
        if counts:
            top = sorted(counts.items(), key=lambda x: -x[1])[:3]
            out.dossier_notes.append(DossierNote(entity="player", note="今日主要行为：" + "、".join(f"{k}×{v}" for k, v in top)))
        for t in wake.threads_open:
            if t["debt"] >= 1.5:
                out.thread_ops.append(ThreadOp(op="abandon", id=t["id"], desc="拖得太久，已无人在意"))
        return out
