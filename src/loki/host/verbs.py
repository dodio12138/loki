"""雾港开放给 Loki 的动词（affordances）。

Loki 能做的一切都在这里：它不能直接改 HP、不能复活死人、不能替玩家做选择。
参数模型同时也是给 LLM 的严格 schema（extra="forbid"）。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from loki.core.ledger import LINE_LIFE
from loki.host.sim import Simulation
from loki.host.world import Item, PendingHappening
from loki.protocol import VerbCall, VerbReceipt, VerbSpec

_strict = ConfigDict(extra="forbid")


class NpcSay(BaseModel):
    model_config = _strict
    npc: str = Field(description="说话的 NPC id")
    line: str = Field(description="台词原文（简短，符合人物身份）")
    tone: str = Field(description="语气，如 闪躲/威胁/温和")


class SpreadRumor(BaseModel):
    model_config = _strict
    npc: str = Field(description="让哪个 NPC 相信并传播这条谣言")
    about: str = Field(description="谣言关于谁（实体 id）")
    content: str = Field(description="谣言内容，可以是真的、半真的或假的")


class SetWeather(BaseModel):
    model_config = _strict
    kind: Literal["clear", "fog", "rain", "storm"]


class PlaceItem(BaseModel):
    model_config = _strict
    item_id: str = Field(description="新物品 id，如 item.guild_coin")
    desc: str = Field(description="物品描述")
    holder: str = Field(description="放在哪个地点 id 或 NPC id")
    hidden: bool = Field(description="是否需要调查才能发现")


class ShiftAttitude(BaseModel):
    model_config = _strict
    npc: str
    toward: str = Field(description="对谁的态度（实体 id，玩家为 player）")
    delta: float = Field(description="-0.3 到 0.3")


class MoveNpc(BaseModel):
    model_config = _strict
    npc: str
    location: str


class AdvanceClock(BaseModel):
    model_config = _strict
    clock: str
    amount: int = Field(description="1 或 2")


class ScheduleHappening(BaseModel):
    model_config = _strict
    in_hours: int = Field(description="多少小时后发生（1-72）")
    kind: Literal["visitor", "ambush", "storm", "theft", "lighthouse_lit"]
    subject: str = Field(description="visitor: 来客名字；ambush: 袭击者 npc id；theft: 受害者 npc id；其他留空")


class SteerTruth(BaseModel):
    model_config = _strict
    solution: str = Field(description="case.solutions_alive 里的一个候选解，形如 vex/M1；之后的线索会朝它收窄")


class NpcSayGrounded(NpcSay):
    mode: Literal["memory", "lie", "guess"] = Field(
        description="memory=照自己的记忆说（basis 必填）；lie=故意说谎；guess=猜测、态度、打岔，不能讲发生过的事")
    basis: str = Field(description="这个 NPC 自己的一条记忆编号，如 pip.3。memory=照哪条说；lie=瞒的是哪条；guess 留空")


class SpreadRumorGrounded(SpreadRumor):
    basis: str = Field(description="消息出自谁的哪条记忆，如 mira.4；没有来历就留空（结尾会写明查无实据）")


class AddFact(BaseModel):
    model_config = _strict
    id: str = Field(description="新事实编号，如 fact.pip_saw")
    text: str = Field(description="一句话写清这件事。登记了就是真的，不能再改")
    known_by: str = Field(description="哪个 NPC 知道它（他会多一条记忆，之后才能说出来）")
    thread: str = Field(description="它欠在哪条开着的线程上；那条线凭证据 close 时，这件事才算收了")
    clears: str = Field(description="它若为真，会排除哪个嫌疑人；没有就留空")


class SetFlag(BaseModel):
    model_config = _strict
    key: str
    value: str


SPECS: list[VerbSpec] = [
    VerbSpec(name="npc_say", params=NpcSay,
             description="让 NPC 在玩家下次与其同处一地时说一句话"),
    VerbSpec(name="spread_rumor", params=SpreadRumor,
             description="让 NPC 相信一条消息；玩家与其交谈时会听到"),
    VerbSpec(name="set_weather", params=SetWeather, description="改变天气"),
    VerbSpec(name="place_item", params=PlaceItem,
             description="在某处放一件物品（常用来埋线索）"),
    VerbSpec(name="shift_attitude", params=ShiftAttitude,
             description="微调 NPC 对某实体的态度"),
    VerbSpec(name="move_npc", params=MoveNpc, description="让 NPC 去某地待上几小时"),
    VerbSpec(name="advance_clock", params=AdvanceClock, cost=2, description="推进一个进度钟"),
    VerbSpec(name="schedule_happening", params=ScheduleHappening, cost=2,
             description="安排一件未来会发生的事"),
    VerbSpec(name="set_flag", params=SetFlag, description="设置一个世界标记"),
]

# 只在有命案时开放：Loki 在仍存活的候选解里选定真相倾向（不花预算，玩家看不见）
STEER_TRUTH = VerbSpec(name="steer_truth", params=SteerTruth, cost=0,
                       description="命案：选定/改变真相倾向（只能选仍存活的候选解）")


# 记账模式（RunConfig.grounded）：台词要有依据，新事实要登记
GROUNDED = [
    VerbSpec(name="npc_say", params=NpcSayGrounded,
             description="让 NPC 说一句话（在场就当场说，不在场就等下次见面，12 小时没机会就作废）"),
    VerbSpec(name="spread_rumor", params=SpreadRumorGrounded, description="让 NPC 相信一条消息；玩家与其交谈时会听到"),
    VerbSpec(name="add_fact", params=AddFact, description="登记一件故事里新多出来的事"),
]
SPECS_GROUNDED = [*(s for s in SPECS if s.name not in ("npc_say", "spread_rumor")), *GROUNDED]


def apply_verb(sim: Simulation, call: VerbCall, cause: str = "") -> VerbReceipt:
    """执行一个已通过校验的动词。这里仍做防御性检查：游戏永远是最后一道关。"""
    w = sim.w
    spec = {s.name: s for s in (SPECS_GROUNDED if sim.strict else SPECS) + [STEER_TRUTH]}.get(call.verb)
    if spec is None:
        return VerbReceipt(verb=call.verb, ok=False, message="未注册的动词")
    a = spec.params.model_validate(call.args)
    v = call.verb

    def fail(msg: str) -> VerbReceipt:
        return VerbReceipt(verb=v, ok=False, message=msg)

    if v == "npc_say":
        n = w.npcs.get(a.npc)
        if not n or not n.alive:
            return fail("NPC 不存在或已死亡")
        line = {"line": a.line, "tone": a.tone, "cause": cause}
        if sim.strict:
            line |= {"mode": a.mode, "basis": a.basis, "until": str(w.tick + LINE_LIFE)}
        n.pending_lines.append(line)
    elif v == "add_fact":
        pass  # 事实记在 Loki 的账本里，游戏世界不变
    elif v == "spread_rumor":
        n = w.npcs.get(a.npc)
        if not n or not n.alive:
            return fail("NPC 不存在或已死亡")
        if a.content in n.beliefs:
            return fail("这个 NPC 已经相信这条消息了")
        n.beliefs = (n.beliefs + [a.content])[-5:]
        ev = sim.emit("rumor_planted", actor=n.id, target=a.about, witnesses=[], by_loki=True,
                      data={"content": a.content}, importance=0.3)
        n.belief_causes[a.content] = ev.id
    elif v == "set_weather":
        w.weather = a.kind
        sim.emit("weather", data={"weather": a.kind}, witnesses=["player"], by_loki=True)
    elif v == "place_item":
        if a.holder not in w.locations and a.holder not in w.npcs:
            return fail("holder 不存在")
        if a.item_id in w.items:
            return fail("物品 id 已存在")
        ev = sim.emit("item_placed", target=a.item_id, location=a.holder, witnesses=[], by_loki=True,
                      data={"desc": a.desc, "hidden": a.hidden}, importance=0.2)
        w.items[a.item_id] = Item(id=a.item_id, desc=a.desc, holder=a.holder,
                                  hidden=a.hidden, placed_by_loki=True, placed_event=ev.id)
    elif v == "shift_attitude":
        n = w.npcs.get(a.npc)
        if not n or not n.alive:
            return fail("NPC 不存在或已死亡")
        d = max(-0.3, min(0.3, a.delta))
        n.relations[a.toward] = max(-1.0, min(1.0, n.attitude(a.toward) + d))
    elif v == "move_npc":
        n = w.npcs.get(a.npc)
        if not n or not n.alive or a.location not in w.locations:
            return fail("NPC 或地点无效")
        n.location = a.location
        n.pinned_until = w.tick + 4
        if w.player.location == a.location:
            sim.emit("npc_arrives", actor=n.id, location=a.location, by_loki=True)
    elif v == "advance_clock":
        if a.clock not in w.clocks:
            return fail("进度钟不存在")
        sim.advance_clock(a.clock, max(1, min(2, a.amount)), reason="命运推了一把", by_loki=True)
    elif v == "schedule_happening":
        w.pending.append(PendingHappening(at_tick=w.tick + max(1, min(72, a.in_hours)),
                                          kind=a.kind, subject=a.subject, by_loki=True, cause=cause))
    elif v == "steer_truth":
        if w.case is None:
            return fail("当前没有命案")
        from loki.host.case import case_for
        err = case_for(w).steer(a.solution, w.tick)
        if err:
            return fail(err)
        sim.emit("truth_steered", witnesses=[], by_loki=True, importance=0.1, data={"solution": a.solution})
    elif v == "set_flag":
        w.flags[a.key] = a.value
    return VerbReceipt(verb=v, ok=True)
