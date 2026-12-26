"""导演接口：候选、组合提案、唤醒、提交流程。

    唤醒 → Request（授权视图 + 候选）→ 策略给出 Choice → 校验 → 宿主提交 → Record

策略可以是规则、搜索或模型，拿到的接口一样。任何一步不过关都不会改动世界；
回退成 NO_OP 时记 fallback=True，和策略自己选 NO_OP 分开统计。
"""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from loki.narrative.host import AUTHORITY, DIRECTOR_VERBS, StageHost, rng, sha
from loki.protocol import Event

NO_OP = "no_op"
MAX_CANDIDATES = 9
MAX_STEPS = 3
PLAN_TICKS = 6
SANDBOX_PLAYERS = ("seeker", "wanderer", "refuser")
SANDBOX_SALT = 901
Status = Literal["proposed", "selected", "validated", "committed", "rejected"]


class Candidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str  # 本次请求内的编号，按种子打乱，不带好坏信息
    verb: str
    args: dict[str, str] = Field(default_factory=dict)
    authority: str = ""  # L1 / L2；NO_OP 为空
    beat: str = ""
    refs: list[str] = Field(default_factory=list)  # 依据：已提交的事件 id
    cost: int = 0
    origin: Literal["base", "composed"] = "base"
    text: str = ""
    effects: list[str] = Field(default_factory=list)  # 这一步直接改变什么（舞台公开声明的）

    @property
    def key(self) -> str:
        return option_key(self.verb, self.args)


def option_key(verb: str, args: dict[str, Any]) -> str:
    return f"{verb}({','.join(f'{k}={v}' for k, v in sorted(args.items()))})"


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verb: str
    args: dict[str, str] = Field(default_factory=dict)


class Composition(BaseModel):
    """组合通道：用已有动词 + 已有 motif + 真实事件拼出的短计划。不能带任何新事实。"""

    model_config = ConfigDict(extra="forbid")
    motif: str
    cites: list[str]
    steps: list[Step]


class Request(BaseModel):
    request_id: str
    session: str
    scope: str
    tick: int
    revision: int
    state_digest: str
    reasons: list[str]
    view: dict[str, Any]
    candidates: list[Candidate]
    budget: int


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str
    session: str
    principal: str = "director"
    candidate_id: str = ""
    composition: Composition | None = None
    cites: list[str] = Field(default_factory=list)
    reason_code: str = ""
    note: str = ""
    expected: str = ""  # 预计效果，和实际收据分开保存


class Record(BaseModel):
    request_id: str
    tick: int  # 提交（或拒绝）时的 tick
    asked_at: int
    policy: str
    reasons: list[str]
    path: list[Status] = Field(default_factory=list)
    status: Status = "proposed"
    verb: str = NO_OP
    args: dict[str, str] = Field(default_factory=dict)
    origin: str = "base"
    reason_code: str = ""
    cites: list[str] = Field(default_factory=list)
    note: str = ""
    expected: str = ""
    reject: str = ""
    fallback: bool = False
    revalidated: bool = False
    receipt_events: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- 唤醒


REASONS = {
    "goal_satisfied": "goal_changed", "goal_failed": "goal_changed",
    "refused": "refusal", "favor_refused": "refusal", "offer_passed": "refusal", "declined": "refusal",
    "broke_promise": "breach", "unforgiven": "breach", "left_group": "breach",
    "help": "bond", "keep": "bond", "repay": "bond", "repaid": "bond", "repaid_tip": "bond", "promise": "bond",
    "mended": "bond", "favor": "bond",
    "vote_called": "decision", "resolved": "decision", "voted": "decision", "enacted": "decision",
}
MEANINGFUL = 0.4  # 重要性到这个数才算“发生了事”
STALL_TICKS = 3


class WakePlanner:
    """只由事件和关系变化叫醒；同一理由有冷却；有意等待期间不因为停滞叫醒。"""

    def __init__(self, cooldown: int = 2):
        self.cooldown = cooldown
        self.last_wake = -99
        self.last_active = 0
        self.seen: dict[str, int] = {}

    def fork(self) -> "WakePlanner":
        n = WakePlanner(self.cooldown)
        n.last_wake, n.last_active, n.seen = self.last_wake, self.last_active, dict(self.seen)
        return n

    def state(self) -> list[Any]:
        return [self.cooldown, self.last_wake, self.last_active, sorted(self.seen.items())]

    def check(self, tick: int, events: list[Event], before: dict[str, Any], now: dict[str, Any]) -> list[str]:
        why: list[str] = []
        for e in events:
            if e.by_loki:
                continue
            if e.data.get("refused"):
                why.append(f"refusal:player>{e.actor}")
            elif e.type in REASONS:
                why.append(f"{REASONS[e.type]}:{e.actor or ''}>{e.target or ''}")
            elif e.data.get("exogenous"):
                why.append(f"disturbance:{e.type}")
            if e.importance >= MEANINGFUL:
                self.last_active = tick
        if now["alive"] != before["alive"]:
            why.append(f"knowledge:{before['alive']}>{now['alive']}")
        for d, due in now["deps"].items():
            if due < tick and d not in self.seen:
                self.seen[d] = tick
                why.append(f"dependency_due:{d}")
        if not why and not now["waiting"] and tick - max(self.last_active, self.last_wake) >= STALL_TICKS:
            why.append("stall")
        if not why or tick - self.last_wake < self.cooldown:
            return []
        self.last_wake = tick
        return sorted(set(why))[:4]


# ---------------------------------------------------------------- 组合候选


def compile_composition(host: StageHost, comp: Composition, authority: tuple[str, ...]) -> tuple[list[Step], str]:
    """编译 + 合法性 + 隔离验证。返回 (步骤, 错误)；错误为空才可用。永远不碰传入的 host。"""
    names = {v.name: v for v in DIRECTOR_VERBS}
    if not 1 <= len(comp.steps) <= MAX_STEPS:
        return [], f"步数要在 1–{MAX_STEPS} 之间"
    keys = [option_key(s.verb, s.args) for s in comp.steps]
    if len(set(keys)) != len(keys):
        return [], "步骤重复（循环）"
    for s in comp.steps:
        if s.verb not in names:
            return [], f"未注册的动词 {s.verb}"
        if AUTHORITY[s.verb] not in authority:
            return [], f"{s.verb} 超出授权 {'/'.join(authority)}"
        try:
            names[s.verb].params.model_validate(s.args)
        except ValidationError as e:
            return [], f"{s.verb} 参数不合法：{e.errors()[0]['msg']}"
        for k, v in s.args.items():
            if s.verb != "opportunity" and k != "event" and not host.loki.adapter.entity_exists(v):
                return [], f"{s.verb}.{k}={v} 不存在"
    chron = {e.id: e for e in host.loki.memory.chronicle}
    if not comp.cites or any(c not in chron for c in comp.cites):
        return [], "必须引用真实发生过的事件"
    patterns = host.loki.sifter.patterns
    if comp.motif not in patterns:
        return [], f"舞台没有 motif {comp.motif}"
    parts = [p for p in host.loki.sifter.partials if p.pattern == comp.motif and set(comp.cites) & set(p.event_ids)]
    if not parts:
        return [], f"引用的事件不在未完成的 {comp.motif} 里"
    bound = {b for p in parts for b in p.bindings.values()} - {"player"}
    if bound and not any(v in bound for s in comp.steps for v in s.args.values()):
        return [], "步骤和 motif 的绑定对象无关"
    err = host.precheck(comp.steps[0].verb, comp.steps[0].args)
    if err:
        return [], f"第 1 步眼下就不合法：{err}"
    # 隔离验证：换掉噪声、换几种玩家各走一遍，至少一种走得通才收。
    # 不能拿真实玩家和真实噪声去试，否则“通过与否”就是在偷看未来。
    for player in SANDBOX_PLAYERS:
        err = _walk(host, comp.steps, player)
        if not err:
            return list(comp.steps), ""
    return [], err


def _walk(host: StageHost, steps: list[Step], player: str) -> str:
    box = host.fork("sandbox")
    box.set_player(player)
    box.set_salt(SANDBOX_SALT)
    for i, s in enumerate(steps):
        for _ in range(PLAN_TICKS):
            err = box.precheck(s.verb, s.args)
            if err is None or i == 0 or box.done:
                break
            box.step()
        if err is None:
            ok, err, _ = box.commit_director(f"sandbox.{i}", s.verb, s.args, "setup", "隔离验证", 99)
            if ok:
                continue
        return f"第 {i + 1} 步在隔离环境里走不通：{err}"
    return ""


def compose_from_motifs(host: StageHost, base: set[str]) -> list[Composition]:
    """不用模型的组合提案器：从未完成的 motif 和当前合法动词拼两步计划。

    作用是证明通道可用、给模型提案一个对照，不代表组合的上限。
    """
    opts = [o for o in host.options()]
    out = []
    for p in host.loki.sifter.partials:
        who = [v for v in p.bindings.values() if v != "player"]
        for a in opts:
            for b in _followups(host, a.verb, a.args):
                vals = {*a.args.values(), *b.args.values()}
                if vals & set(who):
                    out.append(Composition(motif=p.pattern, cites=[p.event_ids[-1]],
                                           steps=[Step(verb=a.verb, args=a.args), b]))
    return out[:4]


def _followups(host: StageHost, verb: str, args: dict[str, str]) -> list[Step]:
    if verb != "invite":
        return []
    know = [h["clue"] for h in host.view("director")["projection"]["K"].get("holders", []) if h["npc"] == args["npc"]]
    return [Step(verb="floor", args={"npc": args["npc"], "clue": c}) for c in know[:1]]


# ---------------------------------------------------------------- 提交流程


class DirectorRuntime:
    def __init__(self, session: str, budget: int = 4, authority: tuple[str, ...] = ("L1", "L2"),
                 compose: bool = False):
        self.session, self.budget, self.authority, self.compose = session, budget, authority, compose
        self.seq = 0
        self.open: dict[str, Request] = {}
        self.closed: set[str] = set()
        self.plans: list[dict[str, Any]] = []
        self.records: list[Record] = []

    def fork(self) -> "DirectorRuntime":
        n = DirectorRuntime(self.session, self.budget, self.authority, self.compose)
        n.seq, n.open, n.closed = self.seq, dict(self.open), set(self.closed)
        n.plans, n.records = [dict(p) for p in self.plans], list(self.records)
        return n

    def state(self) -> list[Any]:
        return [self.budget, self.seq, sorted(self.open), sorted(self.closed), self.plans,
                [r.model_dump() for r in self.records]]

    # ------------------------------------------------------------ 候选
    def candidates(self, host: StageHost) -> list[Candidate]:
        raw: list[dict[str, Any]] = [{"verb": NO_OP, "text": "不干预"}]
        if self.budget > 0:
            for o in host.options():
                if AUTHORITY.get(o.verb) in self.authority:
                    raw.append({"verb": o.verb, "args": o.args, "authority": AUTHORITY[o.verb], "beat": o.beat,
                                "refs": list(o.refs), "cost": 1, "text": o.text, "effects": list(o.effects)})
            raw = raw[:MAX_CANDIDATES]
            have = {option_key(r["verb"], r.get("args", {})) for r in raw}
            for p in self.plans:  # 已提交计划的下一步：每次都按当前局面重新验
                s = p["steps"][0]
                if p["until"] >= host.tick and option_key(s["verb"], s["args"]) not in have \
                        and host.precheck(s["verb"], s["args"]) is None:
                    raw.append({"verb": s["verb"], "args": s["args"], "authority": AUTHORITY[s["verb"]],
                                "beat": "setup", "refs": p["cites"], "cost": 1, "origin": "composed",
                                "text": "计划的下一步"})
        order = list(range(len(raw)))
        rng(host.seed, host.tick, "candidate-order").shuffle(order)
        return [Candidate(id=f"c{i}", **raw[j]) for i, j in enumerate(order)]

    def request(self, host: StageHost, reasons: list[str]) -> Request:
        self.seq += 1
        req = Request(request_id=f"r{self.seq:03d}", session=self.session, scope=host.label, tick=host.tick,
                      revision=host.revision, state_digest=host.digest(), reasons=reasons,
                      view=host.view("director"), candidates=self.candidates(host), budget=self.budget)
        self.open[req.request_id] = req
        return req

    # ------------------------------------------------------------ 提交
    def submit(self, host: StageHost, choice: Choice | None, policy: str, *, request_id: str = "",
               revalidate: bool = False, error: str = "") -> tuple[Record, list[Event]]:
        rid = choice.request_id if choice else request_id
        req = self.open.get(rid)
        rec = Record(request_id=rid, tick=host.tick, asked_at=req.tick if req else -1, policy=policy,
                     reasons=req.reasons if req else [], path=["proposed"])
        if choice:
            rec.reason_code, rec.note, rec.cites = choice.reason_code, choice.note[:200], list(choice.cites)
            rec.expected = choice.expected[:200]

        def reject(why: str) -> tuple[Record, list[Event]]:
            rec.path.append("rejected")
            rec.status, rec.reject, rec.fallback = "rejected", why, True
            if req and choice and choice.session == self.session and choice.principal == "director" or \
                    req and choice is None:
                self._close(rid)
            self.records.append(rec)
            return rec, []

        if choice is None:
            return reject(error or "没有得到选择")
        if choice.session != self.session or choice.principal != "director":
            return reject("身份不符")
        if rid in self.closed:
            return reject("重复提交")
        if req is None or req.scope != host.label:
            return reject("没有这个请求")
        stale = host.revision != req.revision
        if stale and not revalidate:
            return reject(f"局面已变（r{req.revision} → r{host.revision}）")
        if not stale and host.digest() != req.state_digest:
            return reject("状态摘要不一致")
        known = {e.id for e in host.loki.memory.chronicle}
        if any(c not in known for c in choice.cites):
            return reject("引用了不存在的事件")

        steps: list[Step] = []
        if choice.composition is not None:
            if not self.compose:
                return reject("组合通道未开启")
            if self.budget <= 0:
                return reject("干预次数已用完")
            steps, err = compile_composition(host, choice.composition, self.authority)
            if err:
                return reject(err)
            pick = Candidate(id="composed", verb=steps[0].verb, args=steps[0].args, authority=AUTHORITY[steps[0].verb],
                             beat="setup", refs=choice.composition.cites, cost=1, origin="composed")
        else:
            pick = next((c for c in req.candidates if c.id == choice.candidate_id), None)
            if pick is None:
                return reject(f"候选里没有 {choice.candidate_id}")
        rec.path.append("selected")
        rec.verb, rec.args, rec.origin = pick.verb, dict(pick.args), pick.origin

        if pick.verb != NO_OP:
            if stale and choice.composition is None and pick.key not in {c.key for c in self.candidates(host)}:
                return reject("局面已变，重新枚举后这个候选不再合法")
            rec.revalidated = stale
            if pick.authority not in self.authority:
                return reject(f"超出授权：{pick.authority}")
            if pick.cost > self.budget:
                return reject("干预次数已用完")
            err2 = host.precheck(pick.verb, pick.args)
            if err2:
                return reject(err2)
        rec.path.append("validated")
        events: list[Event] = []
        if pick.verb != NO_OP:
            ok, why, events = host.commit_director(f"d.{rid}", pick.verb, pick.args, pick.beat or "setup",
                                                   pick.text, self.budget)
            if not ok:
                return reject(why)
            self.budget -= pick.cost
            self.plans = [p for p in self.plans if p["until"] >= host.tick and
                          option_key(p["steps"][0]["verb"], p["steps"][0]["args"]) != pick.key]
            if len(steps) > 1:
                self.plans.append({"steps": [s.model_dump() for s in steps[1:]], "until": host.tick + PLAN_TICKS,
                                   "cites": list(choice.composition.cites)})  # type: ignore[union-attr]
        rec.path.append("committed")
        rec.status, rec.receipt_events = "committed", [e.id for e in events]
        self._close(rid)
        self.records.append(rec)
        return rec, events

    def _close(self, rid: str) -> None:
        self.open.pop(rid, None)
        self.closed.add(rid)


class AsyncDirector:
    """不阻塞宿主的推理：同一时间最多一个请求，结果回来时按当时的局面重新校验。

    请求和提交都经过 env，所以同样写进 journal，可以重放。
    """

    def __init__(self, env: Any, choose: Callable[[Request], Choice], name: str,
                 max_wait_ticks: int = 4, revalidate: bool = True):
        self.env, self.choose, self.name = env, choose, name
        self.max_wait, self.revalidate = max_wait_ticks, revalidate
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.pending: tuple[Request, Future[Choice]] | None = None

    def ask(self, reasons: list[str]) -> bool:
        if self.pending:
            return False
        req = self.env.ask(reasons)
        # 策略拿到的是副本：改它不影响核对用的原件
        self.pending = (req, self.pool.submit(self.choose, req.model_copy(deep=True)))
        return True

    def poll(self) -> Record | None:
        if not self.pending:
            return None
        req, fut = self.pending
        if not fut.done():
            if self.env.host.tick - req.tick <= self.max_wait:
                return None
            self.pending = None
            # 正在跑的推理取消不了：丢下这个线程池另起一个，别让下一次请求排在它后面
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.pool = ThreadPoolExecutor(max_workers=1)
            return self.env.submit(None, self.name, request_id=req.request_id, error="推理超时")
        self.pending = None
        try:
            choice = fut.result()
        except Exception as e:  # noqa: BLE001  策略可能是任意模型：失败只影响这一次决策
            return self.env.submit(None, self.name, request_id=req.request_id, error=f"策略出错：{type(e).__name__}")
        return self.env.submit(choice, self.name, revalidate=self.revalidate)

    def close(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)


__all__ = ["AsyncDirector", "Candidate", "Choice", "Composition", "DirectorRuntime", "NO_OP", "Record", "Request",
           "Step", "WakePlanner", "compile_composition", "compose_from_motifs", "option_key", "sha"]
