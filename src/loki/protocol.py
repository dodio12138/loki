"""宿主游戏 <-> Loki 之间的协议。

这一层与具体游戏无关：任何游戏只要通过 Adapter 产出 Event、声明 VerbSpec、
执行 VerbCall，就能挂上 Loki。
"""

from __future__ import annotations

from typing import Any, Literal, Protocol, Union

from pydantic import BaseModel, ConfigDict, Field, create_model

Tier = Literal["T0", "T1", "T2", "T3"]
TIER_ORDER: dict[str, int] = {"T0": 0, "T1": 1, "T2": 2, "T3": 3}

BeatKind = Literal[
    "setup",  # 铺垫：引入人物、地点、线索
    "complication",  # 变故：让处境更难
    "callback",  # 回响：让过去的事以变形方式回来
    "omen",  # 征兆：预示即将到来的事
    "respite",  # 喘息：降低张力
    "reveal",  # 揭示：兑现之前埋下的线索（必须引用 plant）
    "twist",  # 反转：颠覆认知（必须引用足够老的 plant）
]


# ---------------------------------------------------------------- 游戏 -> Loki


class Event(BaseModel):
    """规范化后的游戏事件。Chronicle 只追加、不可篡改。"""

    id: str
    tick: int
    type: str
    actor: str | None = None
    target: str | None = None
    location: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    importance: float = 0.3
    # 谁亲眼看见了这件事；"player" 在列表里表示玩家知情。是认知分层的基础。
    witnesses: list[str] = Field(default_factory=list)
    # 由 Loki 的动词直接引起的事件，方便区分"世界自己发生的"和"导演插手的"
    by_loki: bool = False
    # 直接原因：其他事件 id，或 Loki 的 beat_id / wake_id。用于因果追溯（why-query）
    causes: list[str] = Field(default_factory=list)


class VerbSpec(BaseModel):
    """游戏开放给 Loki 的一个动词（affordance）。"""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    description: str
    params: type[BaseModel]
    cost: int = 1


class VerbCall(BaseModel):
    """内部通用的动词调用（参数是 dict，由 Validator 按 VerbSpec.params 校验）。"""

    verb: str
    args: dict[str, Any] = Field(default_factory=dict)


class VerbReceipt(BaseModel):
    verb: str
    ok: bool
    message: str = ""


class HostAdapter(Protocol):
    """每个宿主游戏实现一个。"""

    def affordances(self) -> list[VerbSpec]: ...
    def snapshot(self, focus: list[str]) -> dict[str, Any]: ...
    def facts(self) -> dict[str, Any]: ...
    def entity_exists(self, entity_id: str, kind: str | None = None) -> bool: ...
    def entity_alive(self, entity_id: str) -> bool: ...
    def apply(self, call: VerbCall, cause: str = "") -> VerbReceipt: ...
    def whisper(self, text: str, cause: str = "") -> None: ...
    def describe_entities(self, ids: list[str]) -> dict[str, str]: ...


# ---------------------------------------------------------------- Loki 内部


class Trigger(BaseModel):
    type: str  # dawn / clock_filled / boredom / danger / sifter_partial / ...
    tier: Tier
    ref: str | None = None
    detail: str = ""
    event_id: str | None = None  # 由某个具体事件触发时，记下它（因果追溯用）


class SifterHit(BaseModel):
    pattern: str
    description: str
    progress: str  # "2/3"
    complete: bool
    bindings: dict[str, str]
    event_ids: list[str]


class WakeContext(BaseModel):
    """一次唤醒时 Loki 拿到的全部输入。会被完整写进日志，可复盘。"""

    wake_id: str
    tick: int
    day: int
    hour: int
    tier: Tier
    triggers: list[Trigger]
    mask: str
    world: dict[str, Any]
    recent_events: list[dict[str, Any]]
    recalled_events: list[dict[str, Any]]
    sifter_hits: list[SifterHit]
    threads_open: list[dict[str, Any]]
    plants_unrevealed: list[dict[str, Any]]
    plants_revealed: list[dict[str, Any]]
    legends: list[str]
    agenda: list[str]
    dossiers: dict[str, list[str]]
    lore: list[str]
    pacing: dict[str, Any]
    budget: dict[str, int]
    verbs: list[dict[str, Any]]


# ---------------------------------------------------------------- Loki -> 游戏


class PlantSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="线索 id，如 clue.guild_coin")
    desc: str = Field(description="这条线索的真相是什么（只有 Loki 知道）")
    item_id: str = Field(default="", description="如果线索是本 Beat 里 place_item 放下的物品，填它的 item_id；否则留空")


class ThreadOp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["open", "advance", "close", "abandon"]
    id: str = Field(description="线程 id，如 th.mira_bribed")
    desc: str = Field(description="这条悬念/伏笔/承诺是什么；advance/close 时写进展")
    payoff_in_hours: int | None = Field(
        default=None, description="open 时：预计多少小时内回收"
    )
    evidence: str = Field(default="", description="记账模式 close 时必填：玩家见过的、了结这条线的那个事件 id，如 e00042；否则留空")


class DossierNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity: str
    note: str


class ScheduleItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    in_hours: int = Field(description="多少小时后唤醒 Loki（1-240）")
    reason: str


class Beat(BaseModel):
    id: str
    kind: BeatKind
    summary: str = Field(description="这个 Beat 想达成什么（给日志看）")
    verbs: list[VerbCall] = Field(default_factory=list)
    plants: list[PlantSpec] = Field(default_factory=list, description="本 Beat 新埋下的线索")
    uses_plants: list[str] = Field(
        default_factory=list, description="本 Beat 兑现的旧线索 id（reveal/twist 必填）"
    )


class Decision(BaseModel):
    """Loki 一次唤醒的输出（内部通用形式）。"""

    intent: str = ""
    beats: list[Beat] = Field(default_factory=list)
    whisper: str = Field(default="", description="对玩家的低语；空字符串表示不说话")
    thread_ops: list[ThreadOp] = Field(default_factory=list)
    dossier_notes: list[DossierNote] = Field(default_factory=list)
    agenda: list[str] = Field(default_factory=list, description="更新后的完整议程；空表示不变")
    schedule: list[ScheduleItem] = Field(default_factory=list)
    rationale: str = Field(default="", description="私下的理由，只进日志")


class LegendSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(description="一句传说，用镇民口吻，可以有轻微失真")
    about: list[str] = Field(description="相关实体 id")
    source_event_ids: list[str]
    distortion: float = Field(description="0 = 忠实，1 = 严重失真")


class Reflection(BaseModel):
    """T3 后台反思的输出：压缩记忆、传说化、更新议程。"""

    model_config = ConfigDict(extra="forbid")

    legends: list[LegendSpec] = Field(default_factory=list)
    dossier_notes: list[DossierNote] = Field(default_factory=list)
    thread_ops: list[ThreadOp] = Field(default_factory=list)
    agenda: list[str] = Field(default_factory=list)
    rationale: str = ""


# ---------------------------------------------------------------- LLM 用的严格 schema


def build_llm_decision_model(specs: list[VerbSpec]) -> type[BaseModel]:
    """根据游戏注册的动词，动态生成给 LLM 的严格 Decision schema。

    每个动词一个 {verb: Literal[name], args: <参数模型>} 的分支，组成 Union。
    这样无论是 Claude 的结构化输出还是 llama.cpp 的语法约束解码，都只能产出
    游戏真正支持的动词和参数。
    """
    strict = ConfigDict(extra="forbid")
    branches = []
    for s in specs:
        branches.append(
            create_model(
                f"Call_{s.name}",
                __config__=strict,
                __doc__=s.description,
                verb=(Literal[s.name], ...),  # type: ignore[valid-type]
                args=(s.params, ...),
            )
        )
    call_union = Union[tuple(branches)] if len(branches) > 1 else branches[0]  # type: ignore[valid-type]

    beat = create_model(
        "LLMBeat",
        __config__=strict,
        id=(str, ...),
        kind=(BeatKind, ...),
        summary=(str, ...),
        verbs=(list[call_union], ...),  # type: ignore[valid-type]
        plants=(list[PlantSpec], ...),
        uses_plants=(list[str], ...),
    )
    return create_model(
        "LLMDecision",
        __config__=strict,
        intent=(str, ...),
        beats=(list[beat], ...),  # type: ignore[valid-type]
        whisper=(str, ...),
        thread_ops=(list[ThreadOp], ...),
        dossier_notes=(list[DossierNote], ...),
        agenda=(list[str], ...),
        schedule=(list[ScheduleItem], ...),
        rationale=(str, ...),
    )


def llm_to_decision(obj: BaseModel) -> Decision:
    """把 LLM 的严格输出转换成内部通用 Decision。"""
    return Decision.model_validate(obj.model_dump())
