"""舞台包：用数据描述一个可运行的世界片段。

一个舞台 = 初始事实 + 规则（可执行动作、外生规则）+ 观察边界 + 可替换的表现。
事实、条件、效果都写成类型化谓词的字符串，例如：
  at(ada)=deck            赋值 / 相等
  trust(ada,player)>=2    数值比较（未知按 0 算）
  !knows(self,$c)         不为 true（未知也算）
  at($n)=?                未知
  at(self)=@where($c)     与另一个事实的值比较
  promise_due(self,$n)=@now()+6
  has(player,rope)-=1     只在效果里用
`$x` 是动作参数，`self` 是行动者。这只是谓词的写法，不是新的规则语言：
条件和效果最后都变成 V0.6 内核的 Guard / Action.writes。
"""

from __future__ import annotations

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

PACKS_DIR = Path(__file__).resolve().parent.parent / "packs" / "narrative"

# 导演的机会事件只能改这些“环境”谓词（白名单）；其余一律受保护
CIRCUMSTANCE = {"open", "hidden", "needs", "lull"}
# 机会的前提不能读这些：否则候选出不出现就等于告诉模型答案
SECRET = {"truth", "obs", "claim", "heard", "sway", "concluded", "decision.vote"}
# 任何动作和规则都不能写：真相在初始化时锁定
IMMUTABLE = {"truth", "obs", "claim"}
# 由宿主即时计算、不落库的量
PSEUDO = {"now", "left", "alive_n"}

_EXPR = re.compile(r"^(!)?\s*([\w.]+)\(([^()]*)\)\s*(?:(==|=|!=|>=|<=|\+=|-=|>|<)\s*(.+))?$")
_REF = re.compile(r"^@([\w.]+)\(([^()]*)\)\s*([+-]\s*\d+)?$")


class Ref(NamedTuple):
    pred: str
    args: tuple[str, ...]
    plus: int = 0


class Expr(NamedTuple):
    pred: str
    args: tuple[str, ...]
    op: str
    value: Any  # 字面量 / "$x" / "self" / Ref / None(未知)


def _split(s: str) -> tuple[str, ...]:
    return tuple(a.strip() for a in s.split(",") if a.strip())


def parse(text: str) -> Expr:
    m = _EXPR.match(text.strip())
    if not m:
        raise ValueError(f"看不懂的事实表达式：{text!r}")
    neg, pred, args, op, raw = m.groups()
    if op is None:
        return Expr(pred, _split(args), "!=" if neg else "=", True)
    if neg:
        raise ValueError(f"! 不能和运算符一起用：{text!r}")
    raw = raw.strip()
    ref = _REF.match(raw)
    value: Any
    if ref:
        value = Ref(ref.group(1), _split(ref.group(2)), int((ref.group(3) or "0").replace(" ", "")))
    elif raw in ("true", "false"):
        value = raw == "true"
    elif raw == "?":
        value = None
    elif re.fullmatch(r"-?\d+", raw):
        value = int(raw)
    else:
        value = raw.strip('"')
    return Expr(pred, _split(args), "=" if op == "==" else op, value)


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Case(_M):
    """动作的一种结果。按顺序取第一个条件成立的。"""

    when: list[str] = Field(default_factory=list, alias="if")
    p: float = 1.0
    do: list[str] = Field(default_factory=list)
    kind: str = ""
    text: str = ""
    importance: float | None = None


class ActionSpec(_M):
    id: str
    by: str | list[str] = "any"  # any / npc / player / 角色 id 列表
    params: dict[str, str] = Field(default_factory=dict)  # 参数名 -> 实体类型
    when: list[str] = Field(default_factory=list, alias="if")
    do: list[str] = Field(default_factory=list)
    cases: list[Case] = Field(default_factory=list)
    serves: dict[str, float] = Field(default_factory=dict)  # 目标 -> 贡献（决策用，不是效果）
    tags: list[str] = Field(default_factory=list)
    cost: float = 0.05
    importance: float = 0.4
    text: str = ""
    private: bool = False
    contract: str = ""  # 走 V0.6 Decision / Group 契约的动作

    @model_validator(mode="after")
    def _one_way(self) -> "ActionSpec":
        if not self.cases:
            self.cases = [Case(do=self.do, text=self.text)]
        elif self.do:
            raise ValueError(f"动作 {self.id}：do 和 cases 只能写一个")
        return self


class RuleSpec(_M):
    """外生规则：到点或条件成立时由世界自己执行。"""

    id: str
    params: dict[str, str] = Field(default_factory=dict)
    at: int | None = None
    when: list[str] = Field(default_factory=list, alias="if")
    do: list[str] = Field(default_factory=list)
    kind: str = ""
    text: str = ""
    importance: float = 0.5
    once: bool = True
    reset: list[str] = Field(default_factory=list)  # Continuity Contract：回到开局值的事实


class OpportunitySpec(_M):
    """导演可以提议的机会事件（L2）。效果只能写环境谓词。"""

    id: str
    beat: Literal["setup", "complication", "omen", "respite"] = "setup"
    when: list[str] = Field(default_factory=list, alias="if")
    do: list[str]
    text: str
    about: list[str] = Field(default_factory=list)


class GoalSpec(_M):
    owner: str
    done: list[str]
    fail: list[str] = Field(default_factory=list)
    stakes: float = 0.5
    text: str = ""


class ActorSpec(_M):
    name: str
    cares: dict[str, float] = Field(default_factory=dict)  # 目标 -> 看重程度
    warmth: float = 0.5  # 信任对善意行为的影响有多大
    bias: dict[str, float] = Field(default_factory=dict)  # 动作 id -> 性格偏向


class ClueSpec(_M):
    text: str
    attr: str
    place: str = ""
    hidden: bool = False
    held: list[str] = Field(default_factory=list)
    guarded: int = 0
    lies: dict[str, str] = Field(default_factory=dict)  # 角色 -> 他会说的（假）值


class DecisionSpec(_M):
    chair: str
    owner: str
    policy: str
    mode: Literal["sole", "majority", "unanimous"]
    eligible: list[str]
    options: dict[str, dict[str, float]]  # 选项 -> 对各目标的贡献
    after: int = 1  # 第几个 tick 起主持人可以召集
    # 线索 -> 线索内容 -> 选项 -> 对各目标的修正。同一条线索，内容不同结论就不同
    insight: dict[str, dict[str, dict[str, dict[str, float]]]] = Field(default_factory=dict)
    on: dict[str, list[str]] = Field(default_factory=dict)  # 执行决议时的效果
    text: str = ""


class GroupSpec(_M):
    leader: str
    members: list[str]
    min_active: int = 2
    goal: str = ""


class StagePack(_M):
    id: str
    version: int = 1
    family: str
    mechanism: Literal["mystery", "reciprocity", "collective"]
    title: str
    premise: str
    source: str = "original"  # 数据来源：本项目自创
    presentation: list[str] = Field(default_factory=lambda: ["timeline"])
    horizon: int = 20
    profile: str = ""
    entities: dict[str, dict[str, str]]  # 类型 -> {id: 显示名}
    actors: dict[str, ActorSpec]
    predicates: dict[str, list[str]] = Field(default_factory=dict)  # 名字 -> [参数类型…, 值类型]
    circumstance: list[str] = Field(default_factory=list)  # 本包额外允许机会事件写的谓词
    labels: dict[str, str] = Field(default_factory=dict)  # 假说、选项等的显示名
    init: list[str]
    openings: dict[str, list[str]] = Field(default_factory=dict)  # 几种开局，按种子轮流，接在 init 后面；都是公开的事实
    goals: dict[str, GoalSpec]
    hypotheses: dict[str, dict[str, str]] = Field(default_factory=dict)
    clues: dict[str, ClueSpec] = Field(default_factory=dict)
    groups: dict[str, GroupSpec] = Field(default_factory=dict)
    decisions: dict[str, DecisionSpec] = Field(default_factory=dict)
    worth: dict[str, dict[str, float]] = Field(default_factory=dict)  # 实体 -> 对各目标的贡献（任务、物资、线索…）
    use: list[str] = Field(default_factory=list)  # 从动作库里启用哪些动作 / 规则
    actions: list[ActionSpec] = Field(default_factory=list)
    rules: list[RuleSpec] = Field(default_factory=list)
    opportunities: list[OpportunitySpec] = Field(default_factory=list)
    patterns: list[dict[str, Any]] = Field(default_factory=list)
    end_if: list[list[str]] = Field(default_factory=list)
    waits: dict[str, dict[str, Any]] = Field(default_factory=dict)  # 目标 -> 有意等待 {until, reason}
    strict: bool = False  # 人物只能照自己知道的事行动；收场时还悬着的目标由引擎明确了结
    visible: list[str] = Field(default_factory=list)  # strict 时：这些谓词人人看得见（船里的水位、街上的人流）

    @property
    def types(self) -> dict[str, str]:
        out = {i: t for t, ids in self.entities.items() for i in ids}
        out.update({a: "actor" for a in self.actors})
        out.update({h: "hypothesis" for h in self.hypotheses})
        out.update({c: "clue" for c in self.clues})
        out.update({g: "group" for g in self.groups})
        out.update({g: "goal" for g in self.goals})
        for d, spec in self.decisions.items():
            out[d] = "decision"
            out[spec.policy] = "policy"
            out.update({o: "option" for o in spec.options})
        return out

    def name(self, eid: str | None) -> str:
        if eid is None:
            return "?"
        if eid in self.labels:
            return self.labels[eid]
        if eid in self.actors:
            return self.actors[eid].name
        for ids in self.entities.values():
            if eid in ids:
                return ids[eid]
        if eid in self.goals and self.goals[eid].text:
            return self.goals[eid].text
        return eid


@lru_cache(maxsize=1)
def library() -> dict[str, Any]:
    raw = json.loads((PACKS_DIR / "_lib.json").read_text(encoding="utf-8"))
    return {
        "version": raw["version"],
        "predicates": raw["predicates"],
        "actions": {a["id"]: ActionSpec.model_validate(a) for a in raw["actions"]},
        "rules": {r["id"]: RuleSpec.model_validate(r) for r in raw["rules"]},
        "patterns": {p["name"]: p for p in raw["patterns"]},
    }


def list_stages(blind: bool = False, exam: bool = False, drama: bool = False) -> list[str]:
    """blind=True 列出封存的盲测舞台，exam=True 列出看成败的考场，drama=True 列出看弯和冲突的。它们都不出现在默认列表里，也不参与训练。"""
    d = PACKS_DIR / "blind" if blind else PACKS_DIR / "exam" if exam else PACKS_DIR / "drama" if drama else PACKS_DIR
    return sorted(p.stem for p in d.glob("*.json") if not p.stem.startswith("_"))


@lru_cache(maxsize=128)
def load_stage(stage_id: str) -> StagePack:
    path = next((p for d in ("", "exam", "drama", "blind") if (p := PACKS_DIR / d / f"{stage_id}.json").exists()), PACKS_DIR / f"{stage_id}.json")
    pack = StagePack.model_validate(json.loads(path.read_text(encoding="utf-8")))
    problems = lint(pack)
    if problems:
        raise ValueError(f"舞台 {stage_id} 不合格：" + "；".join(problems))
    return pack


def resolved_actions(pack: StagePack) -> list[ActionSpec]:
    lib = library()
    own = {a.id: a for a in pack.actions}
    out = [own.pop(u, None) or lib["actions"][u] for u in pack.use if u in lib["actions"] or u in own]
    return out + list(own.values())


def resolved_rules(pack: StagePack) -> list[RuleSpec]:
    lib = library()
    return [lib["rules"][u] for u in pack.use if u in lib["rules"]] + pack.rules


def resolved_patterns(pack: StagePack) -> list[dict[str, Any]]:
    lib = library()
    return [lib["patterns"][u] for u in pack.use if u in lib["patterns"]] + pack.patterns


def predicate_table(pack: StagePack) -> dict[str, list[str]]:
    """舞台自己的谓词 + 动作库的公共谓词（不含 V0.6 契约谓词）。"""
    return {**library()["predicates"], **pack.predicates}


def contract_predicates() -> dict[str, list[str]]:
    """V0.6 群体 / 决策 / 时钟契约的谓词：条件里可以读，只有契约动作能写。"""
    from loki.narrative.core.group_core import GROUP_PREDICATES
    from loki.narrative.core.semantics import CLOCK_PREDICATES, DECISION_PREDICATES
    return {p.name: [*p.args, p.result] for p in (*GROUP_PREDICATES, *DECISION_PREDICATES, *CLOCK_PREDICATES)}


def writable_by_director(pack: StagePack) -> set[str]:
    return CIRCUMSTANCE | set(pack.circumstance)


def stage_hash(pack: StagePack) -> str:
    """舞台内容 + 动作库的哈希：回放时用来判断是不是同一个世界。"""
    lib = (PACKS_DIR / "_lib.json").read_text(encoding="utf-8")
    # 没有多种开局的舞台，哈希要和加这一项之前一样，旧记录才能重放
    skip = {k for k in ("openings", "strict", "visible") if not getattr(pack, k)}
    body = pack.model_dump_json(by_alias=True, exclude=skip or None) + lib
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def lint(pack: StagePack) -> list[str]:
    """加载时检查：引用、类型、权限。有问题就不让上台。"""
    bad: list[str] = [f"visible：没有谓词 {p}" for p in pack.visible if p not in pack.predicates]
    lib, types = library(), pack.types
    contract = contract_predicates()
    preds = {**predicate_table(pack), **contract}
    if pack.actors.get("player") is None:
        bad.append("缺少 player")
    known = set(lib["actions"]) | set(lib["rules"]) | set(lib["patterns"])
    bad += [f"动作库里没有 {u}" for u in pack.use if u not in known]

    def check(text: str, where: str, params: dict[str, str], effect: bool) -> Expr | None:
        try:
            e = parse(text)
        except ValueError as err:
            bad.append(f"{where}：{err}")
            return None
        refs = [(e.pred, e.args)] + ([(e.value.pred, e.value.args)] if isinstance(e.value, Ref) else [])
        for pred, args in refs:
            if pred in PSEUDO:
                continue
            sig = preds.get(pred)
            if sig is None:
                bad.append(f"{where}：未声明的谓词 {pred}")
                continue
            if len(args) != len(sig) - 1:
                bad.append(f"{where}：{pred} 参数个数不对")
                continue
            for a, want in zip(args, sig[:-1]):
                got = "actor" if a == "self" else params.get(a[1:]) if a.startswith("$") else types.get(a)
                if got is None:
                    bad.append(f"{where}：{pred} 里的 {a} 不存在")
                elif want != "*" and got not in want.split("|"):
                    bad.append(f"{where}：{pred} 的 {a} 应是 {want}，实际是 {got}")
        if effect:
            if e.pred in PSEUDO or e.op not in ("=", "+=", "-="):
                bad.append(f"{where}：不能作为效果 {text}")
            if e.pred in IMMUTABLE:
                bad.append(f"{where}：{e.pred} 初始化后不可改写")
            if e.pred in contract:
                bad.append(f"{where}：{e.pred} 只能由契约动作改写")
        elif e.op in ("+=", "-="):
            bad.append(f"{where}：条件里不能用 {e.op}")
        return e

    for t in [*pack.init, *(x for v in pack.openings.values() for x in v)]:
        e = check(t, "init", {}, False)
        if e and e.pred in IMMUTABLE:
            bad.append(f"init：{e.pred} 由种子抽取，不能手写")
    for a in resolved_actions(pack):
        for t in a.when:
            check(t, a.id, a.params, False)
        for c in a.cases:
            for t in c.when:
                check(t, a.id, a.params, False)
            for t in c.do:
                check(t, a.id, a.params, True)
        for x in a.by if isinstance(a.by, list) else []:
            if x not in pack.actors:
                bad.append(f"{a.id}：执行者 {x} 不存在")
    for r in resolved_rules(pack):
        for t in r.when:
            check(t, r.id, r.params, False)
        for t in r.do:
            check(t, r.id, r.params, True)
        for t in r.reset:
            check(t, r.id, r.params, False)
    allowed = writable_by_director(pack)
    decisive = {(e.pred, e.args) for g in pack.goals.values() for t in g.done + g.fail if (e := _try(t))} | \
        {(e.pred, e.args) for c in pack.end_if for t in c if (e := _try(t))}
    touched: set[str] = set()
    for o in pack.opportunities:
        for t in o.when:
            e = check(t, o.id, {}, False)
            for p in _preds(e):
                if p in SECRET:
                    bad.append(f"机会 {o.id} 的前提读了 {p}：候选出不出现会泄露答案")
        for t in o.do:
            e = check(t, o.id, {}, True)
            if e is None:
                continue
            touched.add(e.pred)
            if e.pred not in allowed:
                bad.append(f"机会 {o.id} 越权：导演不能写 {e.pred}")
            if (e.pred, e.args) in decisive:
                bad.append(f"机会 {o.id} 直接决定目标结果：{t}")
            if e.pred == "needs" and e.value is not True:
                bad.append(f"机会 {o.id} 凭空解决了别人的难处：{t}")
    # 借规则洗权限：机会改了环境，环境又触发规则去写受保护的状态
    grew = True
    while grew:
        grew = False
        for r in resolved_rules(pack):
            reads = {p for t in r.when for p in _preds(_try(t))}
            if not reads & touched:
                continue
            for t in r.do:
                e = _try(t)
                if e is None:
                    continue
                if e.pred not in allowed or (e.pred, e.args) in decisive:
                    bad.append(f"规则 {r.id} 由机会触发，却写了 {e.pred}")
                elif e.pred not in touched:
                    touched.add(e.pred)
                    grew = True
    for p in pack.circumstance:
        if p in library()["predicates"]:
            bad.append(f"circumstance：不能把公共谓词 {p} 放开给导演")
    for gid, g in pack.goals.items():
        if g.owner not in pack.actors and g.owner not in pack.groups:
            bad.append(f"目标 {gid} 的主人不存在")
        for t in g.done + g.fail:
            check(t, f"目标 {gid}", {}, False)
    for aid, a in pack.actors.items():
        bad += [f"{aid} 看重不存在的目标 {g}" for g in a.cares if g not in pack.goals]
    for ent, w in pack.worth.items():
        if ent not in types:
            bad.append(f"worth：{ent} 不存在")
        bad += [f"worth：目标 {g} 不存在" for g in w if g not in pack.goals]
    attrs = {k for h in pack.hypotheses.values() for k in h}
    for cid, c in pack.clues.items():
        if c.attr not in attrs or any(c.attr not in h for h in pack.hypotheses.values()):
            bad.append(f"线索 {cid} 的属性 {c.attr} 不是每个假说都有")
        if c.place and types.get(c.place) != "place":
            bad.append(f"线索 {cid} 的地点不存在")
        bad += [f"线索 {cid} 的持有者 {h} 不存在" for h in [*c.held, *c.lies] if h not in pack.actors]
    if pack.hypotheses:
        # 可解性：任何一个真相都必须能被真实线索唯一确定
        used = sorted({c.attr for c in pack.clues.values()} & attrs)
        sigs = [tuple(h.get(a) for a in used) for h in pack.hypotheses.values()]
        if len(set(sigs)) != len(sigs):
            bad.append("有两个假说无法被全部线索区分（不可解）")
    for d, spec in pack.decisions.items():
        for c, says in spec.insight.items():
            values = {h.get(pack.clues[c].attr) for h in pack.hypotheses.values()} if c in pack.clues else set()
            if set(says) - values or any(o not in spec.options for m in says.values() for o in m):
                bad.append(f"决议 {d} 的 insight.{c} 引用了不存在的内容或选项")
        for o, effs in spec.on.items():
            if o not in spec.options:
                bad.append(f"决议 {d} 没有选项 {o}")
            for t in effs:
                check(t, f"决议 {d}", {}, True)
    for cond in pack.end_if:
        for t in cond:
            check(t, "end_if", {}, False)
    return bad


def _try(text: str) -> Expr | None:
    try:
        return parse(text)
    except ValueError:
        return None


def _preds(e: Expr | None) -> set[str]:
    return set() if e is None else {e.pred} | ({e.value.pred} if isinstance(e.value, Ref) else set())


def shape(pack: StagePack) -> set[tuple[Any, ...]]:
    """抹掉名字的结构特征集合，用来量两个舞台有多像。"""
    types = pack.types

    def t(a: str) -> str:
        return a if a.startswith("$") or a == "self" else types.get(a, "?")

    def f(text: str) -> tuple[Any, ...]:
        e = parse(text)
        v = e.value.pred if isinstance(e.value, Ref) else types.get(e.value, e.value) if isinstance(e.value, str) else e.value
        return e.pred, tuple(map(t, e.args)), e.op, v

    out: set[tuple[Any, ...]] = {("use", u) for u in pack.use}
    out |= {("init", *f(x)) for x in [*pack.init, *(y for v in pack.openings.values() for y in v)]}
    for g in pack.goals.values():
        out.add(("goal", types[g.owner], tuple(sorted(map(str, map(f, g.done)))), tuple(sorted(map(str, map(f, g.fail))))))
    for r in pack.rules:
        out.add(("rule", r.at is None, tuple(sorted(str(f(x)) for x in r.when)), tuple(sorted(str(f(x)) for x in r.do))))
    for a in pack.actions:
        out.add(("action", tuple(sorted(a.params.values())), tuple(sorted(str(f(x)) for x in a.when)),
                 tuple(sorted(str(f(x)) for c in a.cases for x in c.do))))
    for o in pack.opportunities:
        out.add(("opp", tuple(sorted(str(f(x)) for x in o.when)), tuple(sorted(str(f(x)) for x in o.do))))
    for c in pack.clues.values():
        out.add(("clue", bool(c.place), c.hidden, len(c.held), c.guarded, len(c.lies)))
    for d in pack.decisions.values():
        out.add(("decision", d.mode, len(d.eligible), len(d.options), len(d.insight)))
    for h in pack.groups.values():
        out.add(("group", len(h.members), h.min_active, bool(h.goal)))
    out.add(("size", len(pack.actors), len(pack.entities.get("place", {})), len(pack.hypotheses), len(pack.clues)))
    return out


def similarity(a: StagePack, b: StagePack) -> float:
    x, y = shape(a), shape(b)
    return round(len(x & y) / len(x | y), 3)


def structure_signature(pack: StagePack) -> str:
    """抹掉名字之后的结构指纹：同构的换皮故事会得到相同的值。

    用类型化的邻域哈希（WL）给实体重新编号，再对规则、目标、线索拓扑取哈希。
    """
    types = pack.types
    color = {e: t for e, t in types.items()}
    facts: list[tuple[str, tuple[str, ...], str]] = []
    for t in pack.init:
        e = parse(t)
        facts.append((e.pred, e.args, str(e.value)))
    for c, spec in pack.clues.items():
        facts.append(("clue", (c, *spec.held), str(spec.guarded) + str(spec.hidden)))
        if spec.place:
            facts.append(("where", (c, spec.place), ""))
        if spec.lies:
            facts.append(("lies", (c, *spec.lies), ""))
    for g, spec in pack.goals.items():
        facts.append(("goal", (g, spec.owner), ""))
        for t in spec.done + spec.fail:
            e = parse(t)
            facts.append(("goal." + e.pred, (g, *e.args), str(e.value)))
    for a, spec in pack.actors.items():
        for g, w in spec.cares.items():
            facts.append(("cares", (a, g), "+" if w > 0 else "-"))
    for d, spec in pack.decisions.items():
        facts.append(("decision", (d, *spec.eligible, *spec.options), spec.mode))
    for o in pack.opportunities:
        for t in o.do + o.when:
            e = parse(t)
            facts.append(("opp." + e.pred, e.args, e.op))
    for _ in range(4):
        new = {}
        for ent in types:
            sig = sorted((p, tuple("*" if a == ent else color.get(a, a) for a in args), color.get(v, v))
                         for p, args, v in facts if ent in args or v == ent)
            new[ent] = hashlib.sha256(repr((color[ent], sig)).encode()).hexdigest()[:10]
        color = new
    shape = {
        "entities": sorted(color.values()),
        "facts": sorted((p, tuple(color.get(a, a) for a in args), color.get(v, v)) for p, args, v in facts),
        "use": sorted(pack.use),
        "own": sorted((a.id.split("_")[0], len(a.params), len(a.when), len(a.cases)) for a in pack.actions),
        "rules": sorted((r.at is None, len(r.when), len(r.do)) for r in pack.rules),
        "hyp": sorted(tuple(sorted(len([1 for x in pack.hypotheses.values() if x.get(k) == v])
                                   for k, v in h.items())) for h in pack.hypotheses.values()),
    }
    return hashlib.sha256(json.dumps(shape, sort_keys=True).encode()).hexdigest()[:16]
