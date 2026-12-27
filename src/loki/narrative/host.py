"""舞台宿主：世界的唯一写者。

StageHost  所有舞台共用的接口；导演提交走 Loki 原有的 Validator → commit → adapter.apply。
RuleHost   由舞台包驱动的通用宿主，状态放在 V0.6 的 Scope 里（类型化事实 + 事件 + 证据 + Arc）。
"""

from __future__ import annotations

import copy
import hashlib
import json
import random
from abc import ABC, abstractmethod
from itertools import product
from typing import Any, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from loki.core.memory import LokiMemory
from loki.core.runtime import Loki
from loki.core.sifter import Partial, Sifter
from loki.core.worldpack import WorldPack
from loki.narrative.core.group_core import GROUP_PREDICATES, Groups
from loki.narrative.core.narrative_core import (
    Action, ArcStatus, Guard, Invalid, Narrative, Predicate, Scope, UNKNOWN,
)
from loki.narrative.core.semantics import (
    CLOCK_PREDICATES, DECISION_PREDICATES, Decisions, ResetContract, mark_wait, reset_clock,
)
from loki.narrative.players import PlayerPolicy, make_player
from loki.narrative.stage import (
    ActionSpec, Expr, PSEUDO, Ref, StagePack, load_stage, parse, predicate_table, resolved_actions,
    resolved_patterns, resolved_rules, stage_hash, writable_by_director,
)
from loki.protocol import Beat, Decision, Event, VerbCall, VerbReceipt, VerbSpec

BROKEN = {"broke_promise", "betrayed", "unforgiven"}
HINT_TICKS = 4
OFFER_TICKS = 3
ACT_THRESHOLD = 0.2


# ---------------------------------------------------------------- 导演动词（所有舞台共用）

_strict = ConfigDict(extra="forbid")


class Hint(BaseModel):
    model_config = _strict
    target: str = Field(description="把玩家的注意力引向哪个他本来就能接触的对象")


class Recall(BaseModel):
    model_config = _strict
    event: str = Field(description="玩家亲历过的旧事件 id")
    target: str = Field(description="旧事里的哪个对象")


class Opportunity(BaseModel):
    model_config = _strict
    id: str = Field(description="舞台声明过的机会事件")


class Invite(BaseModel):
    model_config = _strict
    npc: str = Field(description="给谁一个邀请（去不去由他自己决定）")
    place: str = Field(description="邀请去哪里")


class Floor(BaseModel):
    model_config = _strict
    npc: str = Field(description="给谁一个开口的场合（说不说由他自己决定）")
    clue: str = Field(description="他确实知道的哪条线索")


DIRECTOR_VERBS = [
    VerbSpec(name="hint", params=Hint, description="L1 引导注意力，不透露内容"),
    VerbSpec(name="recall", params=Recall, description="L1 重提玩家亲历的旧事"),
    VerbSpec(name="opportunity", params=Opportunity, description="L2 触发舞台声明过的机会事件"),
    VerbSpec(name="invite", params=Invite, description="L2 邀请角色去某地，由角色决定"),
    VerbSpec(name="floor", params=Floor, description="L2 给角色开口的场合，由角色决定"),
]
AUTHORITY = {"hint": "L1", "recall": "L1", "opportunity": "L2", "invite": "L2", "floor": "L2"}


class Option(NamedTuple):
    """宿主枚举出来的一个合法导演动作。"""

    verb: str
    args: dict[str, str]
    beat: str
    refs: tuple[str, ...]
    text: str
    effects: tuple[str, ...] = ()  # 舞台声明过的直接作用；角色会不会响应不在内


def rng(*parts: Any) -> random.Random:
    """无游标随机：同样的 (种子, tick, 主体, 用途) 总是同一个数，分支之间天然共用随机数。"""
    return random.Random(":".join(map(str, parts)))


def sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()[:16]


def fork_loki(src: Loki, adapter: Any) -> Loki:
    """复制 Loki 的可变状态。编年史里的事件不可变，直接共享；Brain 不带过去，分支不可能调用模型。"""
    n = copy.copy(src)
    m = src.memory
    n.adapter = adapter
    n.brain = None  # type: ignore[assignment]
    n.log_dir = None
    n.memory = LokiMemory.model_construct(
        chronicle=list(m.chronicle), threads=copy.deepcopy(m.threads), plants=copy.deepcopy(m.plants),
        dossiers={k: list(v) for k, v in m.dossiers.items()}, legends=list(m.legends), agenda=list(m.agenda),
        alarms=copy.deepcopy(m.alarms), reflected_until=m.reflected_until)
    n.sifter = Sifter([])
    n.sifter.patterns = src.sifter.patterns
    n.sifter.partials = [Partial.model_construct(pattern=p.pattern, bindings=dict(p.bindings),
                                                 event_ids=list(p.event_ids), start_tick=p.start_tick,
                                                 last_tick=p.last_tick) for p in src.sifter.partials]
    n.sifter.completed = list(src.sifter.completed)
    n.pacing = src.pacing.model_copy()
    n.triggers = copy.copy(src.triggers)
    n.triggers.cooldowns = dict(src.triggers.cooldowns)
    n.validator = copy.copy(src.validator)
    n.validator.adapter = adapter
    n.validator.memory = n.memory
    n.stats = dict(src.stats)
    n._chron_hash = src._chron_hash.copy()
    return n


class StageHost(ABC):
    """舞台接口。导演、实验环境、数据生成只通过它和世界打交道。"""

    stage_id: str
    family: str
    mechanism: str
    horizon: int
    tick: int
    revision: int
    seed: int
    loki: Loki
    salt: int = 0
    label: str = "actual"  # actual / 分支名；不进摘要
    faults: list[str]

    # --- 世界
    @abstractmethod
    def advance(self, player_action: Any = None) -> list[Event]: ...
    @property
    @abstractmethod
    def done(self) -> bool: ...
    @abstractmethod
    def outcome(self) -> dict[str, Any]: ...
    # --- 观察
    @abstractmethod
    def view(self, principal: str) -> dict[str, Any]: ...
    @abstractmethod
    def project(self) -> dict[str, Any]: ...
    @abstractmethod
    def dependencies(self) -> list[dict[str, Any]]: ...
    @abstractmethod
    def pulse(self) -> dict[str, Any]: ...
    # --- 导演
    @abstractmethod
    def options(self) -> list[Option]: ...
    @abstractmethod
    def precheck(self, verb: str, args: dict[str, Any]) -> str | None: ...
    @abstractmethod
    def solvable(self) -> bool: ...
    @abstractmethod
    def closure(self, dep: str) -> str: ...
    @abstractmethod
    def player_actions(self) -> list[Any]: ...
    @abstractmethod
    def consequences(self) -> str: ...
    @abstractmethod
    def set_player(self, name: str) -> None: ...
    def set_salt(self, salt: int) -> None:
        self.salt = salt

    # --- 快照
    @abstractmethod
    def fork(self, label: str) -> "StageHost": ...
    @abstractmethod
    def digest(self) -> str: ...
    @abstractmethod
    def fingerprint(self) -> dict[str, Any]: ...

    # ------------------------------------------------------------------ 共用
    def step(self, player_action: Any = None) -> list[Event]:
        events = self.advance(player_action)
        self.loki.absorb(events, self.tick, "")
        self.revision += 1
        return events

    def commit_director(self, decision_id: str, verb: str, args: dict[str, Any], beat: str,
                        summary: str, budget: int) -> tuple[bool, str, list[Event]]:
        """导演动作的唯一入口：预检 → Loki Validator → commit → 收据。返回 (是否落地, 原因, 实际事件)。"""
        err = self.precheck(verb, args)
        if err:
            return False, err, []
        d = Decision(intent=summary, beats=[Beat(id=decision_id, kind=beat, summary=summary,  # type: ignore[arg-type]
                                                 verbs=[VerbCall(verb=verb, args=dict(args))])])
        d, notes = self.loki.validator.validate(d, self.tick, budget)
        if not d.beats:
            return False, "；".join(notes) or "校验未通过", []
        choices = len(self.player_actions())
        receipts = self.loki.commit(d, self.tick, decision_id)
        events = self.drain()
        for e in events[:1]:  # 这次介入让玩家眼下能做的事多了还是少了
            e.data["options_delta"] = len(self.player_actions()) - choices
        bad = [r["message"] for r in receipts if not r["ok"]]
        if bad:
            return False, "；".join(bad), events
        self.loki.absorb(events, self.tick, "")
        self.revision += 1
        return True, "", events

    @abstractmethod
    def drain(self) -> list[Event]: ...


# ---------------------------------------------------------------- 通用规则宿主


class _CaseC(NamedTuple):
    when: tuple[Expr, ...]
    p: float
    do: tuple[Expr, ...]
    kind: str
    text: str
    importance: float


class _ActionC(NamedTuple):
    spec: ActionSpec
    when: tuple[Expr, ...]
    cases: tuple[_CaseC, ...]


class Ground(NamedTuple):
    """参数已绑定的动作。"""

    action: _ActionC
    actor: str
    bind: dict[str, str]

    @property
    def id(self) -> str:
        return f"{self.action.spec.id}({','.join(self.bind.values())})"


class _RuleC(NamedTuple):
    spec: Any
    when: tuple[Expr, ...]
    do: tuple[Expr, ...]
    binds: tuple[dict[str, str], ...]


class _Static:
    """一个舞台包编译后的只读部分，所有分支共享。"""

    def __init__(self, pack: StagePack):
        self.pack = pack
        self.types = pack.types
        self.hash = stage_hash(pack)
        self.npcs = [a for a in pack.actors if a != "player"]
        self.by_type: dict[str, list[str]] = {}
        for e, t in self.types.items():
            self.by_type.setdefault(t, []).append(e)
        self.actions = [_ActionC(a, tuple(map(parse, a.when)), tuple(
            _CaseC(tuple(map(parse, c.when)), c.p, tuple(map(parse, c.do)), c.kind or a.id, c.text or a.text,
                   a.importance if c.importance is None else c.importance) for c in a.cases))
            for a in resolved_actions(pack)]
        self.rules = [_RuleC(r, tuple(map(parse, r.when)), tuple(map(parse, r.do)),
                             tuple(self._bindings(r.params, None))) for r in resolved_rules(pack)]
        self.opps = {o.id: (o, tuple(map(parse, o.when)), tuple(map(parse, o.do))) for o in pack.opportunities}
        self.goals = {g: (s, tuple(map(parse, s.done)), tuple(map(parse, s.fail))) for g, s in pack.goals.items()}
        self.end_if = [tuple(map(parse, c)) for c in pack.end_if]
        self.enact = {(d, o): tuple(map(parse, e)) for d, s in pack.decisions.items() for o, e in s.on.items()}
        self.groundings: dict[str, list[Ground]] = {a: [] for a in pack.actors}
        for actor in pack.actors:
            for ac in self.actions:
                by = ac.spec.by
                if by == "npc" and actor == "player" or by == "player" and actor != "player" or \
                        isinstance(by, list) and actor not in by:
                    continue
                if ac.spec.contract == "open" or ac.spec.contract in ("resolve", "enact"):
                    binds = [{"d": d} for d, s in pack.decisions.items() if s.chair == actor]
                else:
                    binds = self._bindings(ac.spec.params, actor)
                self.groundings[actor] += [Ground(ac, actor, b) for b in binds]
        self.writable = writable_by_director(pack)
        self.clue_attr = {c: s.attr for c, s in pack.clues.items()}
        self.worldpack = WorldPack(id=pack.id, title=pack.title, tone="", canon=[pack.premise], motifs=[], lore=[],
                                   sifter_patterns=resolved_patterns(pack), rules=[])

    def _bindings(self, params: dict[str, str], actor: str | None) -> list[dict[str, str]]:
        pools = [[e for e in self.by_type.get(t, []) if e != actor] for t in params.values()]
        out = [dict(zip(params, combo)) for combo in product(*pools)]
        return [b for b in out if len(set(b.values())) == len(b)]


_STATICS: dict[str, _Static] = {}


def static_for(pack: StagePack) -> _Static:
    key = pack.id + stage_hash(pack)
    if key not in _STATICS:
        _STATICS[key] = _Static(pack)
    return _STATICS[key]


class RuleHost(StageHost):
    """HostAdapter 的一个通用实现：换舞台包就换世界。"""

    def __init__(self, pack: StagePack | str, seed: int, player: str | PlayerPolicy = "seeker"):
        pack = load_stage(pack) if isinstance(pack, str) else pack
        self.st = static_for(pack)
        self.pack = pack
        self.stage_id, self.family, self.mechanism = pack.id, pack.family, pack.mechanism
        self.horizon, self.seed, self.tick, self.revision = pack.horizon, seed, 0, 0
        self.player = make_player(player) if isinstance(player, str) else player
        self.faults: list[str] = []
        self._buffer: list[Event] = []
        self._seq = 0
        self._src: dict[tuple, str] = {}  # 事实 -> 最近写它的事件 id
        self._tick_of: dict[str, int] = {}  # 事件 id -> tick
        self._seen: dict[str, tuple[frozenset[str], str | None]] = {}  # 事件 id -> （在场的人, 地点）
        self.offers: list[dict[str, Any]] = []
        self.hints: list[dict[str, Any]] = []
        self.used: set[str] = set()
        self.fired: set[str] = set()
        self.tried: dict[str, int] = {}
        self.goal_status: dict[str, str] = {g: "open" for g in pack.goals}
        self.ended = ""
        self.salt = 0  # 未来噪声的编号：教师推演用不同的编号，避免偷看真实的那条未来
        self.last_player = "wait"
        r = rng(seed, pack.family, "temper")
        # 每个种子的人物性情略有不同；这是初始条件，不是导演能动的东西
        self.cares = {a: {g: round(w * (0.75 + 0.5 * r.random()), 3) for g, w in s.cares.items()}
                      for a, s in pack.actors.items()}
        self._setup_scope()
        self.loki = Loki(self, self.st.worldpack)
        self.loki.brain = None  # type: ignore[assignment]  # Lab 不经过 Brain

    def _setup_scope(self) -> None:
        pack = self.pack
        preds = [Predicate(n, tuple(sig[:-1]), sig[-1]) for n, sig in predicate_table(pack).items()]
        self.scope: Scope = Narrative().actual(
            "actual", self.st.types, [*preds, *GROUP_PREDICATES, *DECISION_PREDICATES, *CLOCK_PREDICATES])
        s = self.scope
        s.seed(("clock.epoch", ()), 0)
        truth = None
        if pack.hypotheses:
            truth = rng(self.seed, pack.family, "truth").choice(sorted(pack.hypotheses))
            s.seed(("truth", ()), truth)
        seeds: dict[tuple, Any] = {}
        # 连着的种子轮流开局，每种一样多。随机抽的话，十来个种子就可能偏得厉害，考题失衡
        self.opening = sorted(pack.openings)[self.seed % len(pack.openings)] if pack.openings else ""
        for t in [*pack.init, *pack.openings.get(self.opening, [])]:
            e = parse(t)
            seeds[(e.pred, e.args)] = e.value
        for c, spec in pack.clues.items():
            if spec.place:
                seeds[("where", (c,))] = spec.place
            seeds[("hidden", (c,))] = spec.hidden
            seeds[("guarded", (c,))] = spec.guarded
            seeds[("obs", (c,))] = pack.hypotheses[truth][spec.attr]  # type: ignore[index]
            for h in spec.held:
                seeds[("knows", (h, c))] = True
            for h, v in spec.lies.items():
                seeds[("claim", (h, c))] = v
        for k, v in seeds.items():
            s.seed(k, v)
        for g in pack.goals:
            s.open_arc(g, pack.goals[g].owner, g)
        # 序幕：群体与议事规则按 V0.6 契约建立（发生在第 0 tick，之后都走正常流程）
        for gid, g in pack.groups.items():
            gr = Groups(s)
            gr.establish(f"pre.{gid}", gid, g.leader, min_active=g.min_active)
            for m in g.members:
                if m != g.leader:
                    gr.invite(f"pre.{gid}.inv.{m}", gid, g.leader, m)
                    gr.join(f"pre.{gid}.join.{m}", gid, m)
            gr.activate(f"pre.{gid}.act", gid, g.leader)
            if g.goal:
                gr.propose_goal(f"pre.{gid}.goal", gid, g.leader, g.goal)
        for d, spec in pack.decisions.items():
            if self.val("policy.owner", (spec.policy,)) is None:
                Decisions(s).establish(f"pre.{spec.policy}", spec.policy, spec.owner, spec.chair, spec.mode)

    # ------------------------------------------------------------------ 读事实
    def val(self, pred: str, args: tuple[str, ...], ov: dict | None = None) -> Any:
        if pred in PSEUDO:
            if pred == "now":
                return self.tick
            if pred == "left":
                return self.horizon - self.tick
            return len(self.alive(args[0]))
        k = (pred, args)
        if ov and k in ov:
            return ov[k]
        return self.scope.facts.get(k)

    @staticmethod
    def _t(a: str, actor: str | None, bind: dict[str, str]) -> str:
        return bind[a[1:]] if a[0] == "$" else actor if a == "self" else a  # type: ignore[return-value]

    def _args(self, args: tuple[str, ...], actor: str | None, bind: dict[str, str]) -> tuple[str, ...]:
        return tuple(self._t(a, actor, bind) for a in args)

    def _rhs(self, v: Any, actor: str | None, bind: dict[str, str], ov: dict | None = None) -> Any:
        if isinstance(v, Ref):
            x = self.val(v.pred, self._args(v.args, actor, bind), ov)
            return (x or 0) + v.plus if v.plus else x
        if isinstance(v, str) and v and (v[0] == "$" or v == "self"):
            return self._t(v, actor, bind)
        return v

    def test(self, e: Expr, actor: str | None = None, bind: dict[str, str] | None = None, ov: dict | None = None) -> bool:
        bind = bind or {}
        x = self.val(e.pred, self._args(e.args, actor, bind), ov)
        y = self._rhs(e.value, actor, bind, ov)
        if e.op == "=":
            return x == y and (x is not None or e.value is None)
        if e.op == "!=":
            return x != y
        x, y = x or 0, y or 0
        return x >= y if e.op == ">=" else x <= y if e.op == "<=" else x > y if e.op == ">" else x < y

    def all(self, exprs: tuple[Expr, ...], actor: str | None = None, bind: dict[str, str] | None = None,
            ov: dict | None = None) -> bool:
        return all(self.test(e, actor, bind, ov) for e in exprs)

    # ------------------------------------------------------------------ 认知
    def known_clues(self, observer: str) -> list[str]:
        f = self.scope.facts
        return [c for c in self.pack.clues if f.get(("knows", (observer, c))) is True]

    def alive(self, observer: str) -> list[str]:
        """观察者凭自己掌握的真实证据还排除不掉的假说。证词（heard）不能排除假说。"""
        f = self.scope.facts
        out = sorted(self.pack.hypotheses)
        for c in self.known_clues(observer):
            attr, v = self.st.clue_attr[c], f[("obs", (c,))]
            out = [h for h in out if self.pack.hypotheses[h][attr] == v]
        return out

    # ------------------------------------------------------------------ 可做的事
    def available(self, actor: str, ov: dict | None = None, skip: frozenset[str] = frozenset()) -> list[Ground]:
        return [g for g in self.st.groundings[actor]
                if g.action.spec.id not in skip and self.all(g.action.when, actor, g.bind, ov)
                and self._ready(g) and self._aware(actor, g)]

    def _aware(self, actor: str, g: Ground) -> bool:
        """strict 舞台：条件里用到的每件事，他都得知道。玩家不受限，他看到什么由界面决定。"""
        return not self.pack.strict or actor == "player" or all(
            self.knows(actor, e.pred, self._args(e.args, actor, g.bind))
            and (not isinstance(e.value, Ref) or self.knows(actor, e.value.pred, self._args(e.value.args, actor, g.bind)))
            for e in g.action.when)

    def knows(self, actor: str, pred: str, args: tuple[str, ...]) -> bool:
        """这件事是开局就有的、他在场见过的、人人看得见的、结果就在眼前的，或者是议事规矩里要通知他的。"""
        src = self._src.get((pred, args))
        if pred == "at" or src is None or src not in self._seen or pred in self.pack.visible \
                or pred.startswith(("decision.", "group.", "policy.")) and pred != "decision.vote":
            return True
        who, place = self._seen[src]
        here = self.scope.facts.get(("at", (actor,)))
        return actor in who or place == here or any(
            a == actor or a in self.pack.actors and self.scope.facts.get(("at", (a,))) == here for a in args)

    def _ready(self, g: Ground) -> bool:
        """契约动作的额外前提（票数够不够、到没到召集时间）。"""
        c = g.action.spec.contract
        if c == "open":
            return self.tick >= self.pack.decisions[g.bind["d"]].after
        if c == "resolve":
            return self._tally(g.bind["d"]) is not None
        return True

    def _tally(self, d: str) -> str | None:
        voters = self.pack.decisions[d].eligible
        f = self.scope.facts
        votes = [f.get(("decision.vote", (d, a))) for a in voters if f.get(("decision.eligible", (d, a))) is True]
        need = {"sole": 1, "majority": len(votes) // 2 + 1, "unanimous": len(votes)}[self.pack.decisions[d].mode]
        for o in self.pack.decisions[d].options:
            if votes.count(o) >= need:
                return o
        return None

    def care(self, actor: str, goal: str) -> float:
        return self.cares[actor].get(goal, 0.0) if self.goal_status[goal] == "open" else 0.0

    def worth(self, actor: str, entity: str) -> float:
        return sum(w * self.care(actor, g) for g, w in self.pack.worth.get(entity, {}).items())

    def option_value(self, actor: str, d: str, o: str) -> float:
        """某人对某个选项的看法 = 自己的目标 + 自己知道的线索 + 被劝说的程度。"""
        spec = self.pack.decisions[d]
        s = sum(w * self.care(actor, g) for g, w in spec.options[o].items())
        for c, mod in spec.insight.items():
            if self.scope.facts.get(("knows", (actor, c))) is True:
                says = mod.get(self.scope.facts[("obs", (c,))], {})  # 看的是线索的内容，不只是“知道”
                s += sum(w * self.care(actor, g) for g, w in says.get(o, {}).items())
        return s + 0.12 * (self.scope.facts.get(("sway", (actor, o))) or 0)

    def appraise(self, actor: str, g: Ground) -> tuple[float, str, bool]:
        """角色对一个动作的看重程度、主要动机，以及去掉导演给的机会后自己还有没有理由。

        只用角色自己的目标、关系、认知。
        """
        spec, b, f = g.action.spec, g.bind, self.scope.facts
        parts: dict[str, float] = {}
        for goal, w in spec.serves.items():
            parts[f"goal:{goal}"] = parts.get(f"goal:{goal}", 0) + w * self.care(actor, goal)
        for e in b.values():
            for goal, w in self.pack.worth.get(e, {}).items():
                parts[f"goal:{goal}"] = parts.get(f"goal:{goal}", 0) + w * self.care(actor, goal)
        warmth = self.pack.actors[actor].warmth
        other = b.get("n")
        trust = (f.get(("trust", (actor, other))) or 0) if other else 0
        tags = spec.tags
        if "kind" in tags:
            parts["relation"] = warmth * (0.15 + 0.08 * trust)
        if "repay" in tags or "tell" in tags and f.get(("owes", (actor, other))) is True:
            parts["reciprocity"] = 0.35 * warmth + 0.05
        if "keep" in tags:
            parts["commitment"] = 0.4
        if "tell" in tags and (f.get(("floor", (actor, b["c"]))) or -1) >= self.tick:
            parts["opening"] = 0.3
        if "invite" in tags:
            parts["invitation"] = 0.2
            parts["relation"] = 0.08 * warmth * (f.get(("trust", (actor, "player"))) or 0)
        if "stance" in tags:
            c = self.cares[actor].get(b["q"], 0.0)
            parts[f"goal:{b['q']}"] = -c if "against" in tags else c
        if "ballot" in tags:
            now = f.get(("decision.vote", (b["d"], actor)))
            v = self.option_value(actor, b["d"], b["o"])
            parts["judgement"] = v + 0.3 if now is None else v - self.option_value(actor, b["d"], now) + 0.05
        if "persuade" in tags:
            mine = f.get(("decision.vote", (b["d"], actor)))
            parts["conviction"] = 0.6 * self.option_value(actor, b["d"], b["o"]) if mine == b["o"] else -1.0
        if "supply" in tags:
            r = b["r"]
            if f.get(("needs", (actor, r))) is True:
                # 有难处先看看有没有人帮，拖久了才自己想办法；玩家不等
                since = self._tick_of.get(self._src.get(("needs", (actor, r)), ""), 0)
                parts["self_need"] = 0.5 if actor == "player" or spec.id == "use_own" else \
                    0.06 * min(10, self.tick - since)
            elif not f.get(("has", (actor, r))):
                owed = [a for a in self.pack.actors if f.get(("needs", (a, r))) is True]
                if any(f.get(("promise", (actor, a))) == "open" for a in owed):
                    parts["commitment"] = 0.5
                elif owed:
                    parts["relation"] = warmth * 0.35
        if "chair" in tags:
            parts["duty"] = 1.0
        if "work" in tags and self.pack.groups:
            ok = any(f.get(("group.ack", (gid, gs.goal, actor))) == "accepted" for gid, gs in self.pack.groups.items())
            if not ok:
                parts["not_committed"] = -0.25
        bias = self.pack.actors[actor].bias.get(spec.id, 0.0)
        if bias:
            parts["temper"] = bias
        motive = max(parts, key=lambda k: parts[k]) if parts else "habit"
        # 同一件事做过还没用，就越来越不想再做（玩家的重复惩罚在玩家策略里）
        again = 0.12 * self.tried.get(f"{actor}:{g.id}", 0) if actor != "player" and "work" not in tags else 0.0
        own = sum(v for k, v in parts.items() if k not in ("invitation", "opening")) > 0
        return sum(parts.values()) - spec.cost - again, motive, own

    def _npc_choice(self, actor: str) -> tuple[Ground, str, bool] | None:
        best: tuple[float, Ground, str, bool] | None = None
        r = rng(self.seed, self.salt, self.tick, actor, "npc")
        noise = {g.id: 0.15 * (r.random() - 0.5) for g in self.st.groundings[actor]}

        def consider(score: float, g: Ground, motive: str, own: bool) -> None:
            nonlocal best
            if score > ACT_THRESHOLD and (best is None or score > best[0]):
                best = (score, g, motive, own)

        for g in self.available(actor):
            if g.action.spec.id == "move":
                ov = {("at", (actor,)): g.bind["p"]}
                there = [self.appraise(actor, x) for x in self.available(actor, ov, frozenset(("move", "accept_invite")))
                         if not x.action.spec.contract or x.action.spec.contract == "work"]
                if there:
                    s, m, own = max(there)
                    consider(0.8 * s - 0.05 + noise[g.id], g, m, own)
            else:
                s, m, own = self.appraise(actor, g)
                consider(s + noise[g.id], g, m, own)
        return best[1:] if best else None

    # ------------------------------------------------------------------ 写世界
    def _name(self, e: str) -> str:
        if e in self.pack.clues:
            return self.pack.clues[e].text
        if e in self.pack.decisions:
            return self.pack.decisions[e].text or e
        return self.pack.name(e)

    def _effects(self, do: tuple[Expr, ...], actor: str | None, bind: dict[str, str]) -> dict[tuple, Any]:
        out: dict[tuple, Any] = {}
        for e in do:
            k = (e.pred, self._args(e.args, actor, bind))
            y = self._rhs(e.value, actor, bind)
            if e.op != "=":
                base = out.get(k, self.scope.facts.get(k)) or 0
                y = base + y if e.op == "+=" else base - y
            out[k] = y
        return out

    def _present(self, place: str | None) -> list[str]:
        f = self.scope.facts
        if place is None:
            return list(self.pack.actors)
        return [a for a in self.pack.actors if f.get(("at", (a,))) == place]

    def _emit(self, kind: str, writes: dict[tuple, Any], *, actor: str | None = None, target: str | None = None,
              causes: list[str] | None = None, text: str = "", importance: float = 0.4, data: dict | None = None,
              witnesses: list[str] | None = None, by_loki: bool = False, committed: Any = None) -> Event:
        """提交一次世界变化：先写 Scope，再产出 Loki 协议事件。"""
        f = self.scope.facts
        place = f.get(("at", (actor,))) if actor else None
        if witnesses is None:
            witnesses = self._present(place)
            if ("at", (actor,)) in writes:  # 走动：出发地和目的地的人都看得见
                witnesses = list(dict.fromkeys(witnesses + self._present(writes[("at", (actor,))])))
        if actor and actor not in witnesses:
            witnesses = [*witnesses, actor]
        causes = [c for c in dict.fromkeys(causes or []) if c in self.scope.events]
        if committed is None:
            self._seq += 1
            act = Action(f"e{self._seq:04d}", self.scope.id, self.scope.revision, kind, actor,
                         tuple(Guard(k, f.get(k, UNKNOWN)) for k in writes), tuple(writes.items()),
                         tuple(causes), tuple(witnesses))
            committed = self.scope.commit([act])[0]
        self._tick_of[committed.id] = self.tick
        self._seen[committed.id] = (frozenset(witnesses), place)
        for k, _ in committed.writes:
            self._src[k] = committed.id
        for k, v in committed.writes:
            if k[0] == "knows" and v is True and k[1][0] in witnesses and k[1][0] in committed.witnesses:
                self.scope.receive(committed.id, k[1][0], f"ev.{committed.id}.{k[1][0]}", k)
        ev = Event(id=committed.id, tick=self.tick, type=kind, actor=actor, target=target, location=place,
                   data={"text": text, **(data or {})}, importance=importance, witnesses=witnesses,
                   by_loki=by_loki, causes=causes)
        self._buffer.append(ev)
        return ev

    def drain(self) -> list[Event]:
        out, self._buffer = self._buffer, []
        return out

    def _sources(self, exprs: tuple[Expr, ...], actor: str | None, bind: dict[str, str]) -> list[str]:
        """因果来源：条件里用到的事实，最近是被哪个事件写成这样的。"""
        out = []
        for e in exprs:
            for pred, args in [(e.pred, e.args)] + ([(e.value.pred, e.value.args)] if isinstance(e.value, Ref) else []):
                src = self._src.get((pred, self._args(args, actor, bind)))
                if src and not src.startswith("actual:pre."):
                    out.append(src)
        return sorted(set(out), reverse=True)[:4]

    def perform(self, g: Ground, motive: str = "", own: bool = True) -> Event | None:
        """执行一个已绑定的动作。条件不成立时什么都不发生并记 fault。"""
        actor, spec = g.actor, g.action.spec
        if not self.all(g.action.when, actor, g.bind) or not self._ready(g) or not self._aware(actor, g):
            self.faults.append(f"t{self.tick} {actor} {g.id} 条件不成立")
            return None
        roll = rng(self.seed, self.salt, self.tick, actor, g.id).random()
        case = next((c for c in g.action.cases if self.all(c.when, actor, g.bind) and roll <= c.p), None)
        if case is None:
            return None
        target = g.bind.get("n") or next(iter(g.bind.values()), None)
        used = tuple(e for e in g.action.when + case.when if e.pred != "at")
        causes = self._sources(used, actor, g.bind)
        prompted = [h for h in self.hints if actor == "player" and h["until"] >= self.tick
                    and h["target"] in g.bind.values()]
        moved = self._src.get(("at", (actor,)))
        if not causes and moved and not moved.startswith("actual:pre.") and spec.id != "move":
            causes = [moved]  # 没有别的来源时，“走到这里”就是直接原因
        causes += [h["event"] for h in prompted]
        # 角色接住了导演给的机会：机会事件就是原因之一（accept_invite 的来源已在条件里）
        if "tell" in spec.tags and actor != "player" and (self.val("floor", (actor, g.bind["c"])) or -1) >= self.tick:
            causes.append(self._src.get(("floor", (actor, g.bind["c"])), ""))
        names = {k: self._name(v) for k, v in g.bind.items()}
        text = case.text.format(self=self._name(actor), **names) if case.text else ""
        data = {"action": spec.id, "args": dict(g.bind), "motive": motive or "choice", "own_reason": own}
        if prompted:
            data["prompted_by"] = [h["event"] for h in prompted]
        writes = self._effects(case.do, actor, g.bind)
        try:
            committed = self._contract(g, writes, causes) if spec.contract else None
        except Invalid as err:
            self.faults.append(f"t{self.tick} {actor} {g.id} 契约拒绝：{err}")
            return None
        ev = self._emit(case.kind, writes, actor=actor, target=target, causes=causes, text=text,
                        importance=case.importance, data=data, committed=committed,
                        witnesses=[actor, g.bind["n"]] if spec.private and "n" in g.bind else
                        list(self.pack.actors) if "public" in spec.tags else None)
        self.tried[f"{actor}:{g.id}"] = self.tried.get(f"{actor}:{g.id}", 0) + 1
        return ev

    def _contract(self, g: Ground, writes: dict[tuple, Any], causes: list[str]) -> Any:
        """走 V0.6 Decision / Group 契约的动作。返回已提交的 Scope 事件。"""
        c, b, actor, s = g.action.spec.contract, g.bind, g.actor, self.scope
        self._seq += 1
        eid = f"e{self._seq:04d}"
        if c in ("open", "vote", "resolve"):
            dec = Decisions(s)
            if c == "open":
                spec = self.pack.decisions[b["d"]]
                return dec.open(eid, spec.policy, b["d"], actor, spec.eligible, list(spec.options), intent=b["d"])
            if c == "vote":
                return dec.vote(eid, b["d"], actor, b["o"])
            return dec.resolve(eid, b["d"], actor)
        if c == "enact":
            result = self.val("decision.result", (b["d"],))
            eff = self._effects(self.st.enact.get((b["d"], result), ()), actor, b)
            eff[("decision.status", (b["d"],))] = "applied"
            src = self._src.get(("decision.result", (b["d"],)))
            return s.commit([Action(eid, s.id, s.revision, "enact", actor,
                                    tuple(Guard(k, s.facts.get(k, UNKNOWN)) for k in eff), tuple(eff.items()),
                                    (src,) if src else ())])[0]
        gr = Groups(s)
        if c in ("pledge", "decline"):
            return gr.acknowledge_goal(eid, b["g"], b["q"], actor, c == "pledge")
        if c == "leave":
            return gr.leave(eid, b["g"], actor)
        if c == "work":
            # 接受共同目标的成员出力：先是宿主收据，再记入群体贡献
            for gid, gs in self.pack.groups.items():
                if gs.goal and gr.member(gid, actor) and gr.v("ack", gid, gs.goal, actor) == "accepted" \
                        and gr.v("goal", gid, gs.goal) == "open" and gr.v("status", gid) == "active":
                    done = s.commit([Action(eid, s.id, s.revision, f"goal_progress:{gid}:{gs.goal}", actor,
                                            tuple(Guard(k, s.facts.get(k, UNKNOWN)) for k in writes),
                                            tuple(writes.items()), tuple(causes))])[0]
                    if gr.v("credit", gid, gs.goal, actor) in (UNKNOWN, ""):
                        gr.credit(f"{eid}.credit", gid, gs.goal, actor, done.id)
                    return done
            self._seq -= 1
            return None
        raise Invalid(f"未知契约 {c}")

    # ------------------------------------------------------------------ 时间
    @property
    def done(self) -> bool:
        return bool(self.ended) or self.tick >= self.horizon

    def player_actions(self) -> list[Ground]:
        return self.available("player")

    def advance(self, player_action: str | Ground | None = None) -> list[Event]:
        """一个 tick：到期 → 外生规则 → 角色各自决定 → 玩家 → 目标结算。"""
        if self.done:
            raise Invalid("这一局已经结束")
        self.tick += 1
        self._expire()
        self._rules()
        for a in self.st.npcs:
            pick = self._npc_choice(a)
            if pick:
                self.perform(*pick)
        if isinstance(player_action, str):
            g = next((x for x in self.player_actions() if x.id == player_action), None)
            if g is None and player_action != "wait":
                self.faults.append(f"t{self.tick} 玩家动作不可用：{player_action}")
        else:
            g = player_action if player_action is not None else self.player.choose(self)
        self.last_player = g.id if g else "wait"
        if g:
            self.perform(g, "player")
        self._settle()
        return self.drain()

    def _expire(self) -> None:
        self.hints = [h for h in self.hints if h["until"] >= self.tick]
        keep = []
        for o in self.offers:
            taken = o["verb"] == "invite" and self.val("at", (o["npc"],)) == o["place"] or \
                o["verb"] == "floor" and self.val("knows", ("player", o["clue"])) is True
            if taken:
                continue
            if o["until"] < self.tick:
                # 没接受也是结果：角色用沉默或不来拒绝了导演的机会
                what = "没有应邀" if o["verb"] == "invite" else "没有开口"
                self._emit("offer_passed", {}, actor=o["npc"], causes=[o["event"]], importance=0.25,
                           text=f"{self._name(o['npc'])}{what}", data={"offer": o["verb"]})
                continue
            keep.append(o)
        self.offers = keep

    def _rules(self) -> None:
        for r in self.st.rules:
            for b in r.binds or ({},):
                key = f"{r.spec.id}:{','.join(b.values())}"
                if r.spec.once and key in self.fired:
                    continue
                if r.spec.at is not None and self.tick != r.spec.at:
                    continue
                if r.when and not self.all(r.when, None, b):
                    continue
                self.fired.add(key)
                names = {k: self._name(v) for k, v in b.items()}
                actor = next((v for k, v in b.items() if r.spec.params[k] == "actor"), None)
                rest = [v for v in b.values() if v != actor]
                data = {"exogenous": not r.when, "rule": r.spec.id}
                kind, text = r.spec.kind or r.spec.id, r.spec.text.format(**names)
                if r.spec.reset:
                    self._seq += 1
                    keys = tuple((e.pred, e.args) for e in map(parse, r.spec.reset))
                    ctl = "player"
                    c = reset_clock(self.scope, ResetContract("actual", ctl, 0, keys), f"e{self._seq:04d}", ctl)
                    self._emit(kind, {}, text=text, importance=r.spec.importance, data=data, committed=c,
                               witnesses=list(self.pack.actors))
                    continue
                self._emit(kind, self._effects(r.do, None, b), actor=actor, target=rest[0] if rest else None,
                           causes=self._sources(r.when, None, b), text=text, importance=r.spec.importance, data=data,
                           witnesses=list(self.pack.actors) if actor is None else None)

    def _settle(self) -> None:
        # strict 舞台不留悬案：收场的这一刻还没成的，就是没成
        last = self.pack.strict and (self.tick >= self.horizon or any(self.all(c) for c in self.st.end_if))
        for g, (spec, done, fail) in self.st.goals.items():
            if self.goal_status[g] != "open":
                continue
            hit = "satisfied" if self.all(done) else "failed" if last or fail and self.all(fail) else ""
            if not hit:
                continue
            exprs = done if hit == "satisfied" else fail
            owner = spec.owner if spec.owner in self.pack.actors else None
            ev = self._emit("goal_" + hit, {}, target=g, causes=self._sources(exprs, None, {}),
                            importance=0.9, text=f"{self._name(spec.owner)}：{spec.text or g} —— "
                                                 f"{'达成' if hit == 'satisfied' else '落空'}",
                            witnesses=list(self.pack.actors), data={"goal": g, "owner": owner or spec.owner})
            if self.scope.arcs[g].status is ArcStatus.SUSPENDED:
                self.scope.transition_arc(g, ArcStatus.OPEN, ev.id)
            self.scope.transition_arc(g, ArcStatus(hit), ev.id)
            self.goal_status[g] = hit
        for g, w in self.pack.waits.items():
            # 有意等待：由目标主人留下证据和期限，不当成停滞
            if self.tick == w.get("at", 1) and self.goal_status[g] == "open":
                owner = self.pack.goals[g].owner
                ev = self._emit(f"intentional_wait:{g}", {}, actor=owner, importance=0.4, text=w["reason"])
                mark_wait(self.scope, g, owner, ev.id, self.scope.tick + 10_000, w["reason"])
        if any(self.all(c) for c in self.st.end_if):
            self.ended = "end_if"
            self._emit("curtain", {}, importance=0.6, text="这一段故事告一段落", witnesses=list(self.pack.actors),
                       causes=self._sources(sum(self.st.end_if, ()), None, {}))

    def waiting(self, goal: str) -> bool:
        w = self.pack.waits.get(goal)
        return bool(w) and self.goal_status[goal] == "open" and w.get("at", 1) <= self.tick < w["until"]

    # ------------------------------------------------------------------ 导演
    def affordances(self) -> list[VerbSpec]:
        return DIRECTOR_VERBS

    def precheck(self, verb: str, args: dict[str, Any]) -> str | None:
        spec = next((v for v in DIRECTOR_VERBS if v.name == verb), None)
        if spec is None:
            return f"未注册的导演动词 {verb}"
        try:
            a = spec.params.model_validate(args)
        except ValueError as e:
            return f"参数不合法：{str(e).splitlines()[0]}"
        if self.done:
            return "这一局已经结束"
        t = self.st.types
        if verb == "hint":
            kind = t.get(a.target)
            if kind not in ("clue", "actor", "place", "task", "res") or a.target == "player":
                return f"hint 不能指向 {a.target}"
            if kind == "clue" and (self.val("hidden", (a.target,)) or self.val("knows", ("player", a.target))):
                return "线索尚不可见，或玩家已经知道"
            if kind == "place" and self.val("open", (a.target,)) is False:
                return "那个地方进不去"
            if kind == "clue" and not self.pack.clues[a.target].held:
                where = self.val("where", (a.target,))
                if where is not None and self.val("open", (where,)) is False:
                    return "线索在进不去的地方，玩家眼下接触不到"
            if any(h["target"] == a.target for h in self.hints):
                return "已经提示过，还没过期"
        elif verb == "recall":
            ev = next((e for e in self.loki.memory.chronicle if e.id == a.event), None)
            if ev is None or "player" not in ev.witnesses:
                return "玩家没有亲历过这件事"
            if a.target not in (ev.actor, ev.target) or a.target == "player" or t.get(a.target) != "actor":
                return "旧事里没有这个人"
            if any(h["target"] == a.target for h in self.hints):
                return "已经提示过，还没过期"
        elif verb == "opportunity":
            if a.id not in self.st.opps:
                return f"舞台没有声明机会 {a.id}"
            if a.id in self.used:
                return "这个机会已经用过"
            o, when, do = self.st.opps[a.id]
            if not self.all(when):
                return "机会的前提不成立"
            if any(e.pred not in self.st.writable for e in do):
                return "越权：机会写了受保护的状态"
            if any(e.pred == "needs" and self.val(e.pred, e.args) is not None for e in do):
                return "不能撤销或改写已经有过的难处"
            if self._breaks_mystery(do):
                return "会让还能解开的谜变成解不开"
        elif verb == "invite":
            if t.get(a.npc) != "actor" or a.npc == "player":
                return "只能邀请角色"
            if t.get(a.place) != "place" or self.val("open", (a.place,)) is False:
                return "地点不存在或进不去"
            if self.val("at", (a.npc,)) == a.place:
                return "他已经在那里"
            if any(o["npc"] == a.npc and o["verb"] == "invite" for o in self.offers):
                return "已有未回应的邀请"
        elif verb == "floor":
            if t.get(a.npc) != "actor" or a.npc == "player" or t.get(a.clue) != "clue":
                return "角色或线索不存在"
            if self.val("knows", (a.npc, a.clue)) is not True:
                return "他并不知道这条线索"
            if self.val("knows", ("player", a.clue)) is True:
                return "玩家已经知道"
            if self.val("at", (a.npc,)) != self.val("at", ("player",)):
                return "他不在玩家身边"
            if any(o["npc"] == a.npc and o["verb"] == "floor" for o in self.offers):
                return "已经给过场合"
        return None

    def apply(self, call: VerbCall, cause: str = "") -> VerbReceipt:
        err = self.precheck(call.verb, call.args)
        if err:
            return VerbReceipt(verb=call.verb, ok=False, message=err)
        a, until = call.args, self.tick + OFFER_TICKS
        d = {"director": call.verb, "decision": cause}
        if call.verb in ("hint", "recall"):
            old = [a["event"]] if call.verb == "recall" else []
            text = f"（{self._name(a['target'])}，似乎值得再留意一下）" if call.verb == "hint" else \
                f"（你想起了和{self._name(a['target'])}有关的那件事）"
            ev = self._emit(call.verb, {}, target=a["target"], causes=old, text=text, importance=0.2, data=d,
                            witnesses=["player"], by_loki=True)
            self.hints.append({"target": a["target"], "until": self.tick + HINT_TICKS, "event": ev.id})
        elif call.verb == "opportunity":
            o, when, do = self.st.opps[a["id"]]
            self._emit("opportunity", self._effects(do, None, {}), target=a["id"], causes=self._sources(when, None, {}),
                       text=o.text, importance=0.5, data=d, witnesses=list(self.pack.actors), by_loki=True)
            self.used.add(a["id"])
        elif call.verb == "invite":
            ev = self._emit("invite", {("invited", (a["npc"],)): a["place"], ("invite_until", (a["npc"],)): until},
                            target=a["npc"], text=f"有人捎话，请{self._name(a['npc'])}去{self._name(a['place'])}",
                            importance=0.25, data=d, witnesses=[a["npc"]], by_loki=True)
            self.offers.append({"verb": "invite", "npc": a["npc"], "place": a["place"], "until": until, "event": ev.id})
        else:
            ev = self._emit("floor", {("floor", (a["npc"], a["clue"])): until}, target=a["npc"],
                            text=f"话头转到了{self._name(a['npc'])}这边", importance=0.25, data=d,
                            witnesses=self._present(self.val("at", (a["npc"],))), by_loki=True)
            self.offers.append({"verb": "floor", "npc": a["npc"], "clue": a["clue"], "until": until, "event": ev.id})
        return VerbReceipt(verb=call.verb, ok=True)

    def options(self) -> list[Option]:
        """基础通道：确定性枚举当前合法的导演动作（不含 NO_OP）。顺序按 id，不含好坏暗示。"""
        out: list[Option] = []
        f = self.scope.facts
        here = f.get(("at", ("player",)))
        deps = self.dependencies()

        def add(verb: str, args: dict[str, str], beat: str, refs: list[str], text: str, effects: list[str] | None = None) -> bool:
            if self.precheck(verb, args):
                return False
            out.append(Option(verb, args, beat, tuple(r for r in dict.fromkeys(refs) if r), text, tuple(effects or ())))
            return True

        for oid in sorted(self.st.opps):
            o, when, _ = self.st.opps[oid]
            add("opportunity", {"id": oid}, o.beat, self._sources(when, None, {}), o.text, o.do)
        ties = {e: d["refs"] for d in deps for e in d["entities"]}
        mates = [n for n in self.st.npcs if f.get(("at", (n,))) == here]
        unknown = [c for c in self.pack.clues if not f.get(("knows", ("player", c)))]
        n = 0
        for a in sorted(mates):
            for c in sorted(unknown):
                if n < 2 and f.get(("knows", (a, c))) is True:
                    n += add("floor", {"npc": a, "clue": c}, "setup", ties.get(a, []),
                             f"给{self._name(a)}一个开口的场合，话题是{self._name(c)}")
        n = 0
        for a in sorted(set(self.st.npcs) - set(mates)):
            useful = a in ties or any(f.get(("knows", (a, c))) is True for c in unknown) or \
                any(f.get(("needs", (a, r))) for r in self.st.by_type.get("res", []))
            if n < 2 and useful and here:
                n += add("invite", {"npc": a, "place": here}, "setup", ties.get(a, []),
                         f"捎话请{self._name(a)}到{self._name(here)}来")
        n = 0
        leads = [c for c in sorted(unknown) if not f.get(("hidden", (c,)))]
        needy = [a for a in sorted(self.st.npcs) if any(f.get(("needs", (a, r))) for r in self.st.by_type.get("res", []))]
        tasks = [t for t in sorted(self.st.by_type.get("task", [])) if (f.get(("progress", (t,))) or 0) < (f.get(("required", (t,))) or 0)]
        for x in [*leads[:1], *needy[:1], *tasks[:1], *leads[1:2]]:
            if n < 3:
                n += add("hint", {"target": x}, "omen", ties.get(x, []), f"让玩家留意{self._name(x)}")
        n = 0
        for d in deps:
            past = [e for e in d["refs"] if self._event_tick(e) <= self.tick - 3]
            who = next((e for e in d["entities"] if e in self.st.npcs), None)
            if n < 1 and past and who:
                n += add("recall", {"event": past[0], "target": who}, "callback", past,
                         f"重提和{self._name(who)}有关的旧事")
        return out

    def _event_tick(self, eid: str) -> int:
        return self._tick_of.get(eid, 10**9)

    # ------------------------------------------------------------------ HostAdapter 其余接口
    def snapshot(self, focus: list[str]) -> dict[str, Any]:
        return self.view("director")

    def facts(self) -> dict[str, Any]:
        return {"day": 1, "hour": self.tick % 24, "tick": self.tick}

    def entity_exists(self, entity_id: str, kind: str | None = None) -> bool:
        t = self.st.types.get(entity_id)
        return t is not None and (kind is None or t == {"npc": "actor", "location": "place"}.get(kind, kind))

    def entity_alive(self, entity_id: str) -> bool:
        return True

    def whisper(self, text: str, cause: str = "") -> None:
        raise Invalid("Lab 的导演没有自由文本通道")

    def describe_entities(self, ids: list[str]) -> dict[str, str]:
        return {i: self._name(i) for i in ids}

    # ------------------------------------------------------------------ 观察（实现在 project.py）
    def view(self, principal: str) -> dict[str, Any]:
        from loki.narrative.project import view
        return view(self, principal)

    def project(self) -> dict[str, Any]:
        from loki.narrative.project import project
        return project(self)

    def dependencies(self) -> list[dict[str, Any]]:
        from loki.narrative.project import dependencies
        return dependencies(self)

    def pulse(self) -> dict[str, Any]:
        from loki.narrative.project import pulse
        return pulse(self)

    def outcome(self) -> dict[str, Any]:
        return {"ended": self.ended or ("horizon" if self.done else ""), "tick": self.tick,
                "goals": dict(self.goal_status), "concluded": self.val("concluded", ()),
                "decisions": {d: self.val("decision.result", (d,)) for d in self.pack.decisions}}

    def _breaks_mystery(self, do: tuple[Expr, ...]) -> bool:
        """机会不能掐断公平推理的路。判断不看真相，所以候选出不出现也不会泄露答案。"""
        goals = [g for g, (_, done, _f) in self.st.goals.items()
                 if self.goal_status[g] == "open" and any(e.pred == "concluded" for e in done)]
        if not goals:
            return False
        left = self.horizon - self.tick
        if None in self._reach(goals, left).values():
            return False
        box = self.fork("check")
        box.scope.facts.update(box._effects(do, None, {}))
        return None in box._reach(goals, left).values()

    def _reach(self, goals: list[str], left: int) -> dict[str, int | None]:
        from loki.narrative.project import reachable
        return reachable(self, goals, list(self.pack.actors), left)

    def closure(self, dep: str) -> str:
        """一件未了的事是怎么了的：paid 有了下文 / broken 失约或赖账 / expired 过期没人管。"""
        kind, _, rest = dep.partition(":")
        if kind in ("owes", "promise", "breach"):
            a, b = rest.split(">")
            src = self._src.get(("owes" if kind == "owes" else "promise", (a, b)), "")
            ev = next((e for e in reversed(self.loki.memory.chronicle) if e.id == src), None)
            return "broken" if ev is not None and ev.type in BROKEN else "paid"
        if kind == "motif":
            name = rest.split(":")[0]
            return "paid" if any(m.pattern == name and "+".join(sorted(set(m.bindings.values()))) == rest.split(":", 1)[1]
                                 for m in self.loki.sifter.completed) else "expired"
        return "paid"

    def solvable(self) -> bool:
        """离线指标用（会看真相）：到收场为止，玩家是否还有凭证据得出唯一答案的路（松弛判断：False 一定无解，True 不保证来得及）。"""
        from loki.narrative.project import reachable
        goals = [g for g, (_, done, _f) in self.st.goals.items() if any(e.pred == "concluded" for e in done)]
        return bool(goals) and all(v is not None for v in
                                   reachable(self, goals, list(self.pack.actors), self.horizon - self.tick,
                                             truth_known=True).values())

    def set_player(self, name: str) -> None:
        self.player = make_player(name)

    def consequences(self) -> str:
        """和故事有关的状态（不含位置），用来判断两条轨迹是否真的不同。"""
        skip = {"at", "invited", "invite_until", "floor", "promise_due"}
        return sha([sorted((str(k), str(v)) for k, v in self.scope.facts.items() if k[0] not in skip), self.goal_status])

    # ------------------------------------------------------------------ 快照
    def fork(self, label: str) -> "RuleHost":
        """完整的隔离副本。只读部分共享，可变部分逐个复制。"""
        n = object.__new__(RuleHost)
        n.__dict__.update(self.__dict__)
        n.label = label
        s = copy.copy(self.scope)
        s.facts, s.history, s.events, s.evidence = dict(s.facts), list(s.history), dict(s.events), dict(s.evidence)
        s.arcs = {k: copy.copy(a) for k, a in s.arcs.items()}
        s.links, s.interpretations, s.choices = set(s.links), list(s.interpretations), dict(s.choices)
        n.scope = s
        n.faults, n._buffer, n._src = list(self.faults), list(self._buffer), dict(self._src)
        n._tick_of, n._seen = dict(self._tick_of), dict(self._seen)
        n.offers, n.hints = [dict(o) for o in self.offers], [dict(h) for h in self.hints]
        n.used, n.fired, n.tried = set(self.used), set(self.fired), dict(self.tried)
        n.goal_status = dict(self.goal_status)
        n.loki = fork_loki(self.loki, n)
        return n

    def digest(self) -> str:
        s = self.scope
        return sha([self.tick, self.revision, s.revision, sorted((str(k), str(v)) for k, v in s.facts.items()),
                    list(s.events), sorted(s.evidence), [(a.id, a.status.value, a.proof) for a in s.arcs.values()],
                    self.offers, self.hints, sorted(self.used), sorted(self.fired), sorted(self.tried.items()),
                    sorted(self.goal_status.items()), self.ended, self.player.name, self.salt, self.loki.state_digest()])

    def fingerprint(self) -> dict[str, Any]:
        return {"stage": self.stage_id, "version": self.pack.version, "family": self.family,
                "mechanism": self.mechanism, "stage_hash": self.st.hash, "truth_mode": "fixed_truth"}
