"""叙事实验环境：推进到决策点、提交、快照分岔、按记录重放。

快照就是 fork()：宿主、导演预算、唤醒状态、未完成计划一起复制，分支没有 journal，也拿不到任何模型后端。
"""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Any, Protocol

from loki.core.journal import Divergence, Journal
from loki.narrative import SCHEMA
from loki.narrative.director import Choice, DirectorRuntime, Record, Request, WakePlanner, compose_from_motifs
from loki.narrative.host import RuleHost, StageHost, sha
from loki.protocol import Event


class DirectorPolicy(Protocol):
    name: str
    privileged: bool  # 是否用到宿主快照（搜索 / 教师）；模型策略必须是 False

    def choose(self, req: Request, env: "NarrativeEnv | None") -> Choice: ...


def make_host(stage: str, seed: int, player: str) -> StageHost:
    if stage.startswith("fog:"):
        from loki.narrative.fog import FogStage
        return FogStage(stage.split(":", 1)[1], seed, player)
    return RuleHost(stage, seed, player)


class NarrativeEnv:
    def __init__(self, stage: str, seed: int, player: str = "seeker", *, budget: int = 4, cooldown: int = 2,
                 authority: tuple[str, ...] = ("L1", "L2"), compose: bool = False,
                 journal: str | Path | None = None, session: str = ""):
        self.stage, self.seed, self.player = stage, seed, player
        self.cfg = {"stage": stage, "seed": seed, "player": player, "budget": budget, "cooldown": cooldown,
                    "authority": list(authority), "compose": compose}
        self.host = make_host(stage, seed, player)
        # 不透明标识：策略会看到它，所以里面不能有舞台、种子、玩家类型
        self.session = session or secrets.token_hex(8)
        self.director = DirectorRuntime(self.session, budget, authority, compose)
        self.wake = WakePlanner(cooldown)
        self.pulses: list[dict[str, Any]] = [{**self.host.pulse(), "closed": {}}]
        self.reasons: list[str] = []
        self.journal = Journal(journal) if journal else None
        if self.journal:
            self.journal.write("header", schema=SCHEMA, session=self.session, **self.cfg, **{"world": self.host.fingerprint()})

    # ------------------------------------------------------------ 推进
    @property
    def done(self) -> bool:
        return self.host.done

    def tick(self, player_action: Any = None) -> list[Event]:
        """世界走一个 tick。self.reasons 非空表示该请导演了。"""
        before = self.pulses[-1]
        events = self.host.step(player_action)
        now = self.host.pulse()
        now["closed"] = {d: self.host.closure(d) for d in before["deps"] if d not in now["deps"]}
        self.pulses.append(now)
        self.reasons = [] if self.host.done else self.wake.check(self.host.tick, events, before, now)
        if self.journal:
            if player_action is not None:
                self.journal.write("player", tick=self.host.tick,
                                   value=_action_id(player_action))
            self.journal.write("tick", tick=self.host.tick, digest=self.digest())
        return events

    def ask(self, reasons: list[str] | None = None) -> Request:
        """开一个决策请求。请求也写进 journal，重放时照样开。"""
        reasons = self.reasons if reasons is None else reasons
        req = self.director.request(self.host, reasons)
        if self.journal:
            self.journal.write("ask", tick=self.host.tick, reasons=reasons, digest=self.digest())
        return req

    def next_decision(self) -> Request | None:
        while not self.host.done:
            self.tick()
            if self.reasons:
                return self.ask()
        return None

    def submit(self, choice: Choice | None, policy: str, *, request_id: str = "", revalidate: bool = False,
               error: str = "") -> Record:
        rec, _ = self.director.submit(self.host, choice, policy, request_id=request_id, revalidate=revalidate, error=error)
        if self.journal:
            self.journal.write("answer", tick=self.host.tick, policy=policy, choice=choice.model_dump() if choice else None,
                               request_id=request_id, revalidate=revalidate, error=error, record=rec.model_dump(),
                               digest=self.digest())
        return rec

    def run(self, policy: DirectorPolicy) -> "NarrativeEnv":
        while (req := self.next_decision()) is not None:
            try:
                choice = policy.choose(req.model_copy(deep=True), self if policy.privileged else None)
            except Exception as e:  # noqa: BLE001
                self.submit(None, policy.name, request_id=req.request_id, error=f"策略出错：{type(e).__name__}: {e}")
                continue
            self.submit(choice, policy.name)
        return self

    # ------------------------------------------------------------ 快照
    def fork(self, label: str = "branch", *, player: str | None = None, salt: int | None = None) -> "NarrativeEnv":
        n = object.__new__(NarrativeEnv)
        n.__dict__.update(self.__dict__)
        n.host = self.host.fork(label)
        n.director = self.director.fork()
        n.wake = self.wake.fork()
        n.pulses, n.reasons, n.journal = list(self.pulses), list(self.reasons), None
        if player is not None:
            n.host.set_player(player)
        if salt is not None:
            n.host.set_salt(salt)
        return n

    def digest(self) -> str:
        return sha([self.host.digest(), self.director.state(), self.wake.state()])

    def compositions(self) -> list[Any]:
        return compose_from_motifs(self.host, set())


def _action_id(a: Any) -> str:
    if isinstance(a, str):
        return a
    return f"{a[0]}:{a[1] or ''}" if len(a) == 2 else a.id


def replay(path: str | Path, until: int | None = None) -> NarrativeEnv:
    """只凭 journal 重建一局：不调用任何策略或模型，逐条核对摘要。

    请求照样开，提交（包括冒名、重复、陈旧、超时的）照样走一遍校验，结论必须和当时一样。
    """
    entries = Journal.read(path)
    head = entries[0]
    if head.get("schema") != SCHEMA:
        raise ValueError(f"journal 格式 {head.get('schema')} 与当前 {SCHEMA} 不符")
    env = NarrativeEnv(head["stage"], head["seed"], head["player"], budget=head["budget"], cooldown=head["cooldown"],
                       authority=tuple(head["authority"]), compose=head["compose"], session=head["session"])
    if env.host.fingerprint() != head["world"]:
        raise ValueError(f"舞台内容已经改过，不能按这份记录重放：{env.host.fingerprint()} ≠ {head['world']}")
    pending: str | None = None
    for e in entries[1:]:
        if until is not None and e["tick"] > until:
            break
        what = "世界摘要"
        if e["k"] == "player":
            pending = e["value"]
            continue
        if e["k"] == "tick":
            env.tick(pending)
            pending = None
        elif e["k"] == "ask":
            env.ask(e["reasons"])
            what = "决策请求"
        elif e["k"] == "answer":
            choice = Choice.model_validate(e["choice"]) if e["choice"] else None
            rec = env.submit(choice, e["policy"], request_id=e["request_id"], revalidate=e["revalidate"], error=e["error"])
            what = "导演提交"
            if rec.model_dump() != e["record"]:
                raise Divergence(e["tick"], "提交的结论与记录不一致")
        if env.host.tick != e["tick"] or env.digest() != e["digest"]:
            raise Divergence(e["tick"], f"{what}与记录不一致")
    return env
