"""一局游戏 = 宿主世界 + Loki + journal。负责记录、重放、分叉的接线。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel

from loki.backends.base import Backend
from loki.core.journal import Divergence, Journal, ReplaySource, digest
from loki.core.ledger import epilogue
from loki.core.runtime import Loki
from loki.core.worldpack import WorldPack
from loki.host.adapter import FogHarborAdapter
from loki.host.player import InteractivePlayer, ScriptedPlayer
from loki.host.sim import PlayerPolicy, Simulation
from loki.host.witness import start_ledger
from loki.host.world import NPC, World, make_fog_harbor
from loki.protocol import Event

JOURNAL_VERSION = 1


class Switch(BaseModel):
    """在某个 tick（该 tick 的摘要写完之后）切换面具 / 玩家。分叉就是在分叉点加一个 Switch。"""

    at: int
    mask: str | None = None
    player: str | None = None


class RunConfig(BaseModel):
    seed: int = 7
    mask: str = "trickster"  # 初始面具
    pack: str = "fog_harbor"
    backend: str = "mock"
    player: str = "scripted"  # 初始玩家：scripted / interactive
    switches: list[Switch] = []
    forked_from: str = ""
    grounded: bool = False  # 记账模式；旧存档没有这一项，按旧规则重放
    case: str = ""  # 命案范本 id（如 lighthouse）；空 = 自由沙盒


def make_player(kind: str, seed: int) -> PlayerPolicy:
    return InteractivePlayer() if kind == "interactive" else ScriptedPlayer(seed=seed)


class JournaledPolicy:
    """记录每一次玩家输入；重放阶段从 journal 读输入。

    重放阶段如果原来是脚本玩家，会同时让脚本玩家算一遍并核对（verify），
    这样它的 RNG 和世界保持同步，分叉后可以无缝接着玩。
    """

    def __init__(self, journal: Journal, replay: ReplaySource | None,
                 replay_inner: PlayerPolicy | None, live_inner: PlayerPolicy,
                 verify_until: int | None = None):
        self.journal = journal
        self.replay = replay
        self.replay_inner = replay_inner
        self.live_inner = live_inner
        self.verify_until = verify_until  # None = 一直核对

    def _do(self, fn: str, tick: int, call: Callable[[PlayerPolicy], Any]) -> Any:
        if self.replay and self.replay.active(tick):
            value = self.replay.next_player(tick, fn)
            verify = self.verify_until is None or tick <= self.verify_until
            if self.replay_inner is not None and verify:
                got = call(self.replay_inner)
                got = list(got) if isinstance(got, tuple) else got
                if got != value:
                    raise Divergence(tick, f"脚本玩家的 {fn} 与记录不同：实际 {got}，记录 {value}")
        else:
            value = call(self.live_inner)
            value = list(value) if isinstance(value, tuple) else value
        self.journal.write("player", tick=tick, fn=fn, value=value)
        return tuple(value) if fn == "choose" else value

    def choose(self, w: World) -> tuple[str, str | None]:
        return self._do("choose", w.tick, lambda p: p.choose(w))

    def spare_or_kill(self, w: World, npc: NPC) -> str:
        return self._do("spare_or_kill", w.tick, lambda p: p.spare_or_kill(w, npc))

    def converse(self, w: World, npc: NPC, left: int) -> dict[str, Any] | None:
        return self._do("converse", w.tick, lambda p: p.converse(w, npc, left))


class Session:
    def __init__(
        self,
        cfg: RunConfig,
        out_dir: str | Path,
        backends: dict[str, Backend] | None = None,
        replay: ReplaySource | None = None,
        player: PlayerPolicy | None = None,  # 外部提供的实时玩家（如网页前端）
    ):
        self.cfg = cfg
        self.out_dir = Path(out_dir)
        self.replay = replay
        self.switches = {s.at: s for s in cfg.switches}
        self.world = make_fog_harbor(seed=cfg.seed, case=cfg.case or None)
        self.start_tick = self.world.tick

        # 脚本玩家什么时候"离开"过（换成交互玩家）——之后它的 RNG 就不再同步，不能再拿来核对
        kind, left_at = cfg.player, None
        for s in sorted(cfg.switches, key=lambda s: s.at):
            if s.player:
                kind = s.player
                if kind != "scripted" and left_at is None:
                    left_at = s.at
        scripted0 = ScriptedPlayer(seed=cfg.seed) if cfg.player == "scripted" else None
        replay_inner = scripted0 if replay else None
        verify_until = left_at if cfg.player == "scripted" else -1
        if scripted0 is not None and kind == "scripted" and left_at is None:
            live_inner: PlayerPolicy = scripted0  # 同一个实例：RNG 一直和世界同步
        else:
            live_inner = player or make_player(kind, cfg.seed)

        self.journal = Journal(self.out_dir / "journal.jsonl")
        self.journal.write("header", version=JOURNAL_VERSION, **cfg.model_dump())
        self.on_events: Callable[[list[Event], dict[str, Any] | None], None] | None = None  # 谈话中途也要让界面看到
        self.policy = JournaledPolicy(self.journal, replay, replay_inner, live_inner, verify_until)
        self.sim = Simulation(self.world, self.policy)
        self.sim.strict = cfg.grounded
        self.sim.exchange = self.exchange
        self.adapter = FogHarborAdapter(self.sim)
        pack = WorldPack.load(cfg.pack)
        ledger = start_ledger(self.world, pack.canon) if cfg.grounded else None
        self.loki = Loki(self.adapter, pack, ledger=ledger, mask=cfg.mask, backends=backends or {},
                         log_dir=self.out_dir, journal=self.journal, replay=replay)
        self.divergences: list[tuple[int, str]] = []

    @property
    def ticks_done(self) -> int:
        return self.world.tick - self.start_tick

    @property
    def over(self) -> bool:
        """命案结了（指认或死线到了）。"""
        return self.world.case is not None and bool(self.world.case.ending)

    def exchange(self) -> list[Event]:
        """一小时之内的一个来回：把刚发生的事给导演看，让他当场反应。时间不动。"""
        w = self.world
        events = self.sim.drain()
        rec = self.loki.observe(events, w.tick, w.hour, w.weather)
        self.sim.deliver_lines()
        extra = self.sim.drain()
        if extra:
            self.loki.absorb(extra, w.tick, w.weather)
        if self.on_events:
            self.on_events(events + extra, rec)
        return events + extra

    def step(self) -> tuple[list[Event], dict[str, Any] | None]:
        w = self.world
        events = self.sim.step()
        rec = self.loki.observe(events, w.tick, w.hour, w.weather)
        if rec:
            # Loki 刚出手：在场 NPC 的台词同一小时送达（否则玩家问一句，要等下一步才有回应）
            self.sim.deliver_lines()
            extra = self.sim.drain()
            if extra:
                self.loki.absorb(extra, w.tick, w.weather)
                events = events + extra
        self.checkpoint()
        sw = self.switches.get(w.tick)
        if sw and sw.mask:
            self.loki.set_mask(sw.mask)  # 在该 tick 的摘要写完之后再换，保证分叉点之前完全一致
        return events, rec

    def checkpoint(self) -> None:
        w = self.world
        wd = digest(w.model_dump_json())
        ld = self.loki.state_digest()
        self.journal.write("tick", tick=w.tick, world=wd, loki=ld)
        if self.replay and self.replay.active(w.tick):
            exp = self.replay.expected(w.tick)
            if exp is None:
                self.divergences.append((w.tick, "记录里没有这个 tick"))
            else:
                bad = [k for k, v in (("world", wd), ("loki", ld)) if exp[k] != v]
                if bad:
                    self.divergences.append((w.tick, "摘要不一致：" + "、".join(bad)))

    def epilogue(self) -> list[str]:
        """收场时还欠着的账，逐条交代。只在记账模式下有。"""
        loki, w = self.loki, self.world
        if loki.ledger is None:
            return []
        def hidden(e: Event) -> str:
            m = loki.ledger.memo(e.data["basis"])  # type: ignore[union-attr]
            return m.text if m else self.adapter.guilt(e.actor or "")
        heard = [e for e in loki.memory.chronicle if "player" in e.witnesses]
        lies = [(e.actor or "", str(e.data.get("line")), hidden(e)) for e in heard if e.type == "npc_line" and e.data.get("mode") == "lie"]
        rumors = [(e.actor or "", str(e.data.get("rumor"))) for e in heard if e.type == "rumor_heard"]
        return epilogue(loki.ledger, list(loki.memory.threads.values()), lies, w.name_of, rumors).lines

    def finish(self) -> None:
        self.loki.save(self.out_dir / "loki_state.json")
        (self.out_dir / "world.json").write_text(self.world.model_dump_json(indent=1), encoding="utf-8")


def load_run(run_dir: str | Path) -> tuple[RunConfig, list[dict[str, Any]]]:
    entries = Journal.read(Path(run_dir) / "journal.jsonl")
    header = next(e for e in entries if e["k"] == "header")
    if header.get("version") != JOURNAL_VERSION:
        raise ValueError(f"journal 版本 {header.get('version')} 与当前 {JOURNAL_VERSION} 不符")
    # 头部记录的是初始参数 + 全部切换点，按它重建就能从头复现（包括分叉出来的局）
    cfg = RunConfig(**{k: header[k] for k in RunConfig.model_fields if k in header})
    return cfg, entries


def fork_config(cfg: RunConfig, run_dir: str | Path, at: int, mask: str | None,
                player: str | None, backend: str | None) -> RunConfig:
    """在 at 处分叉：保留 at 之前的切换点，追加新的切换点。"""
    kept = [s for s in cfg.switches if s.at < at]
    if mask or player:
        kept.append(Switch(at=at, mask=mask, player=player))
    return cfg.model_copy(update={"switches": kept, "forked_from": str(run_dir),
                                  "backend": backend or cfg.backend})
