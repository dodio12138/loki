"""叙事实验环境：推进到决策点、提交、快照分岔、按记录重放。

快照就是 fork()：宿主、导演预算、唤醒状态、未完成计划一起复制，分支没有 journal，也拿不到任何模型后端。
"""

from __future__ import annotations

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
                 journal: str | Path | None = None):
        self.stage, self.seed, self.player = stage, seed, player
        self.cfg = {"stage": stage, "seed": seed, "player": player, "budget": budget, "cooldown": cooldown,
                    "authority": list(authority), "compose": compose}
        self.host = make_host(stage, seed, player)
        self.session = f"{stage}-s{seed}-{player}"
        self.director = DirectorRuntime(self.session, budget, authority, compose)
        self.wake = WakePlanner(cooldown)
        self.pulses: list[dict[str, Any]] = [self.host.pulse()]
        self.reasons: list[str] = []
        self.journal = Journal(journal) if journal else None
        if self.journal:
            self.journal.write("header", schema=SCHEMA, **self.cfg, **{"world": self.host.fingerprint()})

    # ------------------------------------------------------------ 推进
    @property
    def done(self) -> bool:
        return self.host.done

    def tick(self, player_action: Any = None) -> list[Event]:
        """世界走一个 tick。self.reasons 非空表示该请导演了。"""
        before = self.pulses[-1]
        events = self.host.step(player_action)
        now = self.host.pulse()
        self.pulses.append(now)
        self.reasons = [] if self.host.done else self.wake.check(self.host.tick, events, before, now)
        if self.journal:
            if player_action is not None:
                self.journal.write("player", tick=self.host.tick,
                                   value=_action_id(player_action))
            self.journal.write("tick", tick=self.host.tick, digest=self.digest())
        return events

    def next_decision(self) -> Request | None:
        while not self.host.done:
            self.tick()
            if self.reasons:
                return self.director.request(self.host, self.reasons)
        return None

    def submit(self, choice: Choice | None, policy: str, **kw: Any) -> Record:
        rec, _ = self.director.submit(self.host, choice, policy, **kw)
        if self.journal:
            comp = choice.composition.model_dump() if choice and choice.composition else None
            self.journal.write("director", tick=self.host.tick, record=rec.model_dump(), composition=comp,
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
    """只凭 journal 重建一局：不调用任何策略或模型，逐 tick 核对摘要。"""
    entries = Journal.read(path)
    head = entries[0]
    if head.get("schema") != SCHEMA:
        raise ValueError(f"journal 格式 {head.get('schema')} 与当前 {SCHEMA} 不符")
    env = NarrativeEnv(head["stage"], head["seed"], head["player"], budget=head["budget"], cooldown=head["cooldown"],
                       authority=tuple(head["authority"]), compose=head["compose"])
    if env.host.fingerprint() != head["world"]:
        raise ValueError(f"舞台内容已经改过，不能按这份记录重放：{env.host.fingerprint()} ≠ {head['world']}")
    pending: str | None = None
    for e in entries[1:]:
        if until is not None and e["tick"] > until:
            break
        if e["k"] == "player":
            pending = e["value"]
        elif e["k"] == "tick":
            env.tick(pending)
            pending = None
            if env.host.tick != e["tick"] or env.digest() != e["digest"]:
                raise Divergence(e["tick"], "世界摘要与记录不一致")
        elif e["k"] == "director":
            _replay_decision(env, e)
            if env.digest() != e["digest"]:
                raise Divergence(e["tick"], "导演提交后的摘要与记录不一致")
    return env


def _replay_decision(env: NarrativeEnv, e: dict[str, Any]) -> None:
    """重走一遍当时的提交流程（含被拒绝的），而不是直接改状态。"""
    rec = Record.model_validate(e["record"])
    req = env.director.request(env.host, env.reasons)
    if rec.status == "rejected":
        # 被拒绝的决策没有动过世界，照原样记账即可
        env.director._close(req.request_id)
        env.director.records.append(rec)
        return
    from loki.narrative.director import Composition, option_key
    comp = Composition.model_validate(e["composition"]) if e.get("composition") else None
    cid = ""
    if comp is None:
        want = option_key(rec.verb, rec.args)
        cid = next((c.id for c in req.candidates if c.key == want), "")
    choice = Choice(request_id=req.request_id, session=env.session, candidate_id=cid, composition=comp,
                    cites=rec.cites, reason_code=rec.reason_code, note=rec.note, expected=rec.expected)
    env.director.submit(env.host, choice, rec.policy)
