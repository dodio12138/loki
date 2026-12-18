"""试验场宿主游戏：雾港（Fog Harbor）的世界模型。

这是一个刻意做小的 tick 式文本世界：1 tick = 1 游戏小时。
它扮演"传统游戏"的角色——有自己的规则和状态，完全不依赖 Loki 也能运行。
"""

from __future__ import annotations

import random
from typing import Any

from pydantic import BaseModel, Field

from loki.host.case import Case, CaseState, load_case
from loki.protocol import Event


class Location(BaseModel):
    id: str
    name: str
    desc: str
    tags: list[str] = Field(default_factory=list)


class NPC(BaseModel):
    id: str
    name: str
    role: str
    faction: str | None = None
    location: str
    # [(起始小时, 地点)]，按小时升序
    schedule: list[tuple[int, str]] = Field(default_factory=list)
    alive: bool = True
    hp: float = 1.0
    gold: int = 10
    traits: list[str] = Field(default_factory=list)
    relations: dict[str, float] = Field(default_factory=dict)  # 对其他实体的态度 -1..1
    beliefs: list[str] = Field(default_factory=list)  # 这个 NPC 相信的事（可以是谣言）
    belief_causes: dict[str, str] = Field(default_factory=dict)  # 信念 -> 来源事件 id
    pending_lines: list[dict[str, str]] = Field(default_factory=list)  # Loki 安排的台词
    secret: str = ""  # 真相层，只有 Loki 和游戏知道
    pinned_until: int = -1  # 被 Loki move_npc 后，在此 tick 前不按日程移动

    def attitude(self, other: str) -> float:
        return self.relations.get(other, 0.0)


class Faction(BaseModel):
    id: str
    name: str
    attitude_player: float = 0.0


class Player(BaseModel):
    name: str = "旅人"
    location: str = "harbor"
    hp: float = 1.0
    gold: int = 30
    inventory: list[str] = Field(default_factory=list)
    known_events: list[str] = Field(default_factory=list)


class Clock(BaseModel):
    """Blades in the Dark 式进度钟。"""

    id: str
    name: str
    segments: int
    filled: int = 0
    desc: str = ""

    @property
    def full(self) -> bool:
        return self.filled >= self.segments


class Item(BaseModel):
    id: str
    desc: str
    holder: str  # 地点 id、NPC id 或 "player"
    hidden: bool = False
    placed_by_loki: bool = False
    placed_event: str = ""
    owner: str = ""  # 物证的主人（命案用：出示给主人看会有反应）


class PendingHappening(BaseModel):
    at_tick: int
    kind: str
    subject: str = ""
    by_loki: bool = False
    cause: str = ""


class World(BaseModel):
    tick: int = 0
    weather: str = "fog"
    locations: dict[str, Location]
    npcs: dict[str, NPC]
    factions: dict[str, Faction]
    player: Player
    clocks: dict[str, Clock]
    items: dict[str, Item] = Field(default_factory=dict)
    flags: dict[str, str] = Field(default_factory=dict)
    pending: list[PendingHappening] = Field(default_factory=list)
    seed: int = 0
    event_seq: int = 0
    case: CaseState | None = None  # 命案进度（没有命案时为空）

    # ---------------------------------------------------------- 时间
    @property
    def day(self) -> int:
        return self.tick // 24 + 1

    @property
    def hour(self) -> int:
        return self.tick % 24

    @property
    def season(self) -> str:
        return "风暴季" if self.clocks["storm_season"].filled >= 6 else "雾季"

    # ---------------------------------------------------------- 工具
    def rng(self) -> random.Random:
        return random.Random(self.seed * 100_003 + self.tick)

    def new_event(self, type: str, **kw: Any) -> Event:
        self.event_seq += 1
        witnesses = kw.pop("witnesses", None)
        location = kw.get("location")
        if witnesses is None and location:
            witnesses = self.present_at(location)
        return Event(
            id=f"e{self.event_seq:05d}",
            tick=self.tick,
            type=type,
            witnesses=witnesses or [],
            **kw,
        )

    def present_at(self, location: str) -> list[str]:
        ids = [n.id for n in self.npcs.values() if n.alive and n.location == location]
        if self.player.location == location:
            ids.append("player")
        return ids

    def npcs_at(self, location: str) -> list[NPC]:
        return [n for n in self.npcs.values() if n.alive and n.location == location]

    def name_of(self, entity_id: str | None) -> str:
        if entity_id is None:
            return "?"
        if entity_id == "player":
            return self.player.name
        if entity_id in self.npcs:
            return self.npcs[entity_id].name
        if entity_id in self.locations:
            return self.locations[entity_id].name
        if entity_id in self.factions:
            return self.factions[entity_id].name
        if entity_id in self.items:
            return self.items[entity_id].desc
        return entity_id


# ---------------------------------------------------------------- 初始场景


def make_fog_harbor(seed: int = 7, case: str | None = None) -> World:
    L = Location
    locations = {
        "harbor": L(id="harbor", name="港口", desc="潮湿的码头，桅杆在雾里若隐若现", tags=["water"]),
        "market": L(id="market", name="集市", desc="鱼腥味和讨价还价声混在一起", tags=["crowd"]),
        "tavern": L(id="tavern", name="锚与灯酒馆", desc="炉火、麦酒和过期的消息", tags=["rest"]),
        "temple": L(id="temple", name="潮汐神殿", desc="供奉潮汐女神的石殿，钟声沉闷", tags=["holy"]),
        "slums": L(id="slums", name="鼠巷", desc="窄巷交错，适合藏东西也适合藏人", tags=["shady"]),
        "lighthouse": L(id="lighthouse", name="旧灯塔", desc="废弃多年的灯塔，据说夜里偶尔会亮", tags=["mystery"]),
        "road": L(id="road", name="北方林道", desc="通往内陆的泥泞小路", tags=["wild"]),
    }

    def sched(*pairs: tuple[int, str]) -> list[tuple[int, str]]:
        return list(pairs)

    npcs = {
        "mira": NPC(
            id="mira", name="米拉", role="酒馆女招待", location="tavern",
            schedule=sched((8, "market"), (12, "tavern")),
            traits=["健谈", "缺钱"], relations={"player": 0.5},
            secret="欠了盗贼公会一笔旧债",
        ),
        "rook": NPC(
            id="rook", name="鲁克", role="扒手", faction="thieves_guild", location="market",
            schedule=sched((0, "slums"), (9, "market"), (18, "harbor")),
            traits=["莽撞", "记仇"], relations={"player": -0.7, "vex": 0.6}, gold=5,
        ),
        "vex": NPC(
            id="vex", name="维克丝", role="盗贼公会头目", faction="thieves_guild", location="slums",
            schedule=sched((0, "slums"), (20, "tavern"), (23, "slums")),
            traits=["精明", "耐心"], relations={"player": -0.2, "rook": 0.3}, gold=200,
        ),
        "greybeard": NPC(
            id="greybeard", name="灰须", role="老乞丐", location="harbor",
            schedule=sched((0, "harbor"), (10, "temple"), (16, "harbor")),
            traits=["寡言", "眼神清醒"], relations={"player": 0.0}, gold=0,
            secret="二十年前的灯塔看守人，灯塔熄灭那夜他在场",
        ),
        "orsa": NPC(
            id="orsa", name="奥尔莎", role="潮汐神殿祭司", faction="temple", location="temple",
            schedule=sched((0, "temple")), traits=["虔诚", "多疑"], relations={"player": 0.1},
        ),
        "dorran": NPC(
            id="dorran", name="多兰", role="布商", location="market",
            schedule=sched((0, "tavern"), (7, "market"), (19, "tavern")),
            traits=["吝啬", "胆小"], relations={"player": 0.0}, gold=80,
        ),
        "helga": NPC(
            id="helga", name="海尔格", role="港务长", faction="town_watch", location="harbor",
            schedule=sched((0, "tavern"), (6, "harbor"), (21, "tavern")),
            traits=["严厉", "公正"], relations={"player": 0.0, "vex": -0.6},
        ),
        "pip": NPC(
            id="pip", name="皮普", role="街头孤儿", location="slums",
            schedule=sched((0, "slums"), (9, "market"), (17, "harbor"), (21, "slums")),
            traits=["机灵", "饿"], relations={"player": 0.0, "rook": 0.4}, gold=0,
        ),
    }
    factions = {
        "thieves_guild": Faction(id="thieves_guild", name="盗贼公会", attitude_player=-0.2),
        "town_watch": Faction(id="town_watch", name="港口守卫", attitude_player=0.0),
        "temple": Faction(id="temple", name="潮汐神殿", attitude_player=0.1),
    }
    clocks = {
        "guild_revenge": Clock(id="guild_revenge", name="盗贼公会的报复", segments=6,
                               desc="玩家每次招惹公会成员 +1；满格时公会出手"),
        "storm_season": Clock(id="storm_season", name="风暴季", segments=8,
                              desc="每天黎明 +1；过半后风暴频繁"),
        "lighthouse_secret": Clock(id="lighthouse_secret", name="灯塔之秘", segments=4,
                                   desc="在灯塔调查或与知情人交谈时 +1；满格时真相浮出"),
    }
    w = World(
        locations=locations, npcs=npcs, factions=factions,
        player=Player(), clocks=clocks, seed=seed, tick=6,
    )
    if case:
        setup_case(w, case)
    return w


def setup_case(w: World, case_id: str) -> None:
    """命案开局：受害者已死，相关的人被安排到现场。"""
    d = load_case(case_id)
    w.case = Case.start(case_id, w.seed)
    w.tick = d.start_tick
    victim = w.npcs[d.victim]
    victim.alive = False
    victim.location = d.scene
    w.player.location = d.scene
    for npc_id, cfg in d.npc_setup.items():
        n = w.npcs[npc_id]
        if "location" in cfg:
            n.location = cfg["location"]
        n.pinned_until = cfg.get("pinned_until", n.pinned_until)
        for k, v in cfg.get("relations", {}).items():
            n.relations[k] = v
