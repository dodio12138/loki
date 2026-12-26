"""雾港接入 Lab：包住真实的 World / Simulation / Validator / Sifter，不改它们的规则。

世界推进仍由原来的 Simulation 完成；导演用的动词和其他舞台同名，由这里翻译成雾港的事件。
真相固定（FixedTruthCase）。原来的动态真相玩法不受影响。
"""

from __future__ import annotations

import copy
import random
from typing import Any

from loki.core.runtime import Loki
from loki.core.worldpack import WorldPack
from loki.host.adapter import FogHarborAdapter
from loki.host.case import PROFILE_FLAG, FixedTruthCase, case_for, fits
from loki.host.case_play import _say
from loki.host.sim import Simulation
from loki.host.world import NPC, World, make_fog_harbor
from loki.narrative.host import (
    DIRECTOR_VERBS, HINT_TICKS, OFFER_TICKS, Option, StageHost, fork_loki, rng, sha,
)
from loki.narrative.players import PLAYERS, PlayerPolicy
from loki.narrative.project import DUE_AFTER, entropy
from loki.protocol import Event, VerbCall, VerbReceipt, VerbSpec

OPPORTUNITIES = {
    "storm": ("complication", "风暴压向港口", "weather()=storm"),
    "visitor": ("setup", "一条陌生的船靠了岸", "arrives(visitor)=harbor"),
    "lit": ("omen", "旧灯塔又亮了一下", "lit(lighthouse)=true"),
}
TOPICS = ["昨夜", "撞门", "灰须"]
INVITE_MIN = -0.3  # 对玩家的态度低于这个数就不会应邀


class FogPlayer:
    """雾港里的程序化玩家：只看自己找到的线索、在场的人和收到的提示。"""

    def __init__(self, style: PlayerPolicy, stage: "FogStage"):
        self.style, self.stage = style, stage

    def choose(self, w: World) -> tuple[str, str | None]:
        st, pl = self.style, w.player
        c = case_for(w)
        r = rng(w.seed, self.stage.salt, w.tick, "fog-player", st.name)
        alive = c.alive()
        hinted = {h["target"] for h in self.stage.hints}
        opts: list[tuple[float, tuple[str, str | None]]] = [(st.idle, ("wait", None))]

        def add(score: float, act: str, target: str | None, about: str = "") -> None:
            if about in hinted:
                score += 0.5 * st.comply
            n = self.stage.tried.get(f"{act}:{target}", 0)
            opts.append((score + st.novelty / (1 + n) - 0.25 * n + 0.2 * r.random(), (act, target)))

        late = c.d.deadline_tick - w.tick <= 2
        if 1 / max(1, len(alive)) >= st.conclude_at or late:
            culprit, method = alive[int(r.random() * len(alive))].split("/")
            return "accuse", f"{culprit}|{method}"
        if w.hour >= 22 or w.hour < 6:
            return ("sleep", None) if pl.location == "tavern" else ("move", "tavern")
        for k, t in c.d.examine.items():
            if k not in w.case.resolved and t.location == pl.location:  # type: ignore[union-attr]
                add(st.info + 0.1, "examine", k, k)
        for n in w.npcs_at(pl.location):
            for t in TOPICS:
                add(st.info - 0.05, "ask", f"{n.id}|{t}", n.id)
            add(st.kind - 0.05, "help", n.id, n.id)
        places = {t.location for k, t in c.d.examine.items() if k not in w.case.resolved}  # type: ignore[union-attr]
        for loc in w.locations:
            if loc != pl.location:
                people = [n.id for n in w.npcs_at(loc)]
                s = (st.info * 0.6 if loc in places else 0.0) + (0.2 * st.info if people else 0.0)
                add(s, "move", loc, next((h for h in hinted if h in people or h == loc), ""))
        best = max(opts, key=lambda x: x[0])[1]
        return best

    def spare_or_kill(self, w: World, npc: NPC) -> str:
        return "spare"


class FogLabAdapter(FogHarborAdapter):
    """雾港 adapter 的 Lab 版：读接口照旧，写接口换成 Lab 的导演动词（没有 steer_truth、place_item 等）。"""

    def __init__(self, stage: "FogStage"):
        super().__init__(stage.sim)
        self.stage = stage

    def affordances(self) -> list[VerbSpec]:
        return DIRECTOR_VERBS

    def solution_alive(self, sol: str) -> bool:
        return False

    def apply(self, call: VerbCall, cause: str = "") -> VerbReceipt:
        return self.stage.apply(call, cause)

    def whisper(self, text: str, cause: str = "") -> None:
        raise PermissionError("Lab 的导演没有自由文本通道")


class FogStage(StageHost):
    mechanism = "mystery"

    def __init__(self, case_id: str, seed: int, player: str = "seeker"):
        self.stage_id, self.family, self.seed = f"fog:{case_id}", f"fog.{case_id}", seed
        w = make_fog_harbor(seed=seed, case=case_id)
        w.flags[PROFILE_FLAG] = "fixed_truth"
        self.faults: list[str] = []
        self.offers: list[dict[str, Any]] = []
        self.hints: list[dict[str, Any]] = []
        self.used: set[str] = set()
        self.tried: dict[str, int] = {}
        self.refusals: dict[str, dict[str, Any]] = {}  # 被拒绝的话题 -> 起点事件
        self.revision, self.last_player = 0, "wait"
        self.sim = Simulation(w, None)  # type: ignore[arg-type]
        self.sim.policy = FogPlayer(PLAYERS[player], self)
        self.truth = w.case.favorite  # type: ignore[union-attr]
        self.loki = Loki(FogLabAdapter(self), WorldPack.load("fog_harbor"))
        self.loki.brain = None  # type: ignore[assignment]

    # ------------------------------------------------------------ 状态
    @property
    def w(self) -> World:
        return self.sim.w

    @property
    def case(self) -> FixedTruthCase:
        return case_for(self.w)  # type: ignore[return-value]

    @property
    def tick(self) -> int:  # type: ignore[override]
        return self.w.tick

    @property
    def horizon(self) -> int:  # type: ignore[override]
        return self.case.d.deadline_tick

    @property
    def done(self) -> bool:
        return bool(self.w.case.ending)  # type: ignore[union-attr]

    def set_player(self, name: str) -> None:
        self.sim.policy = FogPlayer(PLAYERS[name], self)

    def player_actions(self) -> list[Any]:
        c, here = self.case, self.w.player.location
        out = [("examine", k) for k, t in c.d.examine.items() if t.location == here and k not in self.w.case.resolved]  # type: ignore[union-attr]
        out += [("ask", f"{n.id}|{t}") for n in self.w.npcs_at(here) for t in TOPICS]
        return out + [("move", x) for x in self.w.locations if x != here] + [("wait", None)]

    def consequences(self) -> str:
        w = self.w
        return sha([sorted(w.case.revealed), w.case.ending, sorted(w.player.inventory),  # type: ignore[union-attr]
                    {n.id: round(n.attitude("player"), 2) for n in w.npcs.values()}])

    # ------------------------------------------------------------ 推进
    def advance(self, player_action: Any = None) -> list[Event]:
        self.hints = [h for h in self.hints if h["until"] >= self.tick + 1]
        policy = self.sim.policy
        if player_action is not None:
            act = player_action
            if isinstance(act, str):
                a, _, t = act.partition(":")
                act = (a, t or None)
            self.sim.policy = _Once(tuple(act), policy)
        spy = _Spy(self.sim.policy)
        self.sim.policy = spy  # type: ignore[assignment]
        try:
            events = self.sim.step()
        finally:
            self.sim.policy = policy
        self.last_player = f"{spy.last[0]}:{spy.last[1] or ''}"
        k = f"{spy.last[0]}:{spy.last[1]}"
        self.tried[k] = self.tried.get(k, 0) + 1
        self._answer_offers()
        events += self.sim.drain()
        for e in events:
            if e.type in ("clue", "testimony", "help", "ask"):
                led = [h["event"] for h in self.hints if h["target"] in str(spy.last[1] or "").split("|")]
                if led:
                    e.data["prompted_by"] = led
            if e.type == "testimony" and e.data.get("refused"):
                self.refusals.setdefault(f"refused:{e.actor}:{e.data['topic']}",
                                         {"event": e.id, "tick": e.tick, "npc": e.actor, "topic": e.data["topic"]})
            elif e.type == "testimony" and e.data.get("clue"):
                for key in [k for k, v in self.refusals.items() if v["npc"] == e.actor]:
                    self.refusals.pop(key)
        return events

    def _answer_offers(self) -> None:
        """角色按自己的态度回应导演给的机会。"""
        w, keep = self.w, []
        for o in self.offers:
            n = w.npcs[o["npc"]]
            if o["verb"] == "invite":
                if n.attitude("player") >= INVITE_MIN and w.tick >= n.pinned_until:
                    n.location, n.pinned_until = o["place"], w.tick + 4
                    with self.sim.caused_by(o["event"]):
                        self.sim.emit("npc_arrives", actor=n.id, location=o["place"], data={"motive": "invitation", "own_reason": n.attitude("player") > 0},
                                      importance=0.3)
                    continue
            else:
                t = self.case.d.testimony[int(o["clue"][1:])]
                if n.alive and n.location == w.player.location and n.attitude("player") >= t.min_attitude:
                    obs = self.case.reveal(o["clue"], t.obs)
                    _say(self.sim, n.id, obs.text, causes=[o["event"]], topic=t.topics[0], clue=obs.id)
                    continue
            if o["until"] <= w.tick:
                with self.sim.caused_by(o["event"]):
                    self.sim.emit("offer_passed", actor=n.id, importance=0.25, witnesses=[],
                                  data={"offer": o["verb"]})
                continue
            keep.append(o)
        self.offers = keep

    def drain(self) -> list[Event]:
        return self.sim.drain()

    # ------------------------------------------------------------ 导演
    def _testimony_open(self, npc: str) -> list[str]:
        c = self.case
        return [f"t{i}" for i, t in enumerate(c.d.testimony) if npc in t.npcs() and f"t{i}" not in self.w.case.resolved]  # type: ignore[union-attr]

    def precheck(self, verb: str, args: dict[str, Any]) -> str | None:
        spec = next((v for v in DIRECTOR_VERBS if v.name == verb), None)
        if spec is None:
            return f"未注册的导演动词 {verb}"
        try:
            a = spec.params.model_validate(args)
        except ValueError as e:
            return f"参数不合法：{str(e).splitlines()[0]}"
        w, c = self.w, self.case
        if self.done:
            return "这一局已经结束"
        npc = getattr(a, "npc", None)
        if npc is not None and (npc not in w.npcs or not w.npcs[npc].alive):
            return "角色不存在或已死亡"
        if verb in ("hint", "recall") and any(h["target"] == a.target for h in self.hints):
            return "已经提示过，还没过期"
        if verb == "hint":
            if a.target in c.d.examine:
                return "玩家已经查过" if a.target in w.case.resolved else None  # type: ignore[union-attr]
            if a.target in w.npcs:
                return None if w.npcs[a.target].alive else "角色已死亡"
            return None if a.target in w.locations else f"hint 不能指向 {a.target}"
        if verb == "recall":
            ev = next((e for e in self.loki.memory.chronicle if e.id == a.event), None)
            if ev is None or "player" not in ev.witnesses:
                return "玩家没有亲历过这件事"
            return None if a.target in (ev.actor, ev.target) and a.target in w.npcs else "旧事里没有这个人"
        if verb == "opportunity":
            if a.id not in OPPORTUNITIES:
                return f"舞台没有声明机会 {a.id}"
            return "这个机会已经用过" if a.id in self.used else None
        if any(o["npc"] == npc and o["verb"] == verb for o in self.offers):
            return "已经给过，还没回应"
        if verb == "invite":
            if a.place not in w.locations:
                return "地点不存在"
            return "他已经在那里" if w.npcs[npc].location == a.place else None
        if a.clue not in self._testimony_open(npc):
            return "他没有这条可说的，或玩家已经知道"
        return None if w.npcs[npc].location == w.player.location else "他不在玩家身边"

    def apply(self, call: VerbCall, cause: str) -> VerbReceipt:
        err = self.precheck(call.verb, call.args)
        if err:
            return VerbReceipt(verb=call.verb, ok=False, message=err)
        a, w, sim = call.args, self.w, self.sim
        kw: dict[str, Any] = {"by_loki": True, "importance": 0.25}
        data = {"director": call.verb, "decision": cause}
        if call.verb in ("hint", "recall"):
            ev = sim.emit(call.verb, target=a["target"], witnesses=["player"], data=data,
                          causes=[a["event"]] if call.verb == "recall" else [], **kw)
            self.hints.append({"target": a["target"], "until": w.tick + HINT_TICKS, "event": ev.id})
        elif call.verb == "opportunity":
            self.used.add(a["id"])
            if a["id"] == "storm":
                w.weather = "storm"
                sim.emit("weather", witnesses=["player"], data={**data, "weather": "storm"}, **kw)
            else:
                from loki.host.world import PendingHappening
                ev = sim.emit("opportunity", target=a["id"], witnesses=[], data=data, **kw)
                w.pending.append(PendingHappening(at_tick=w.tick + 1, by_loki=True, cause=ev.id, subject="",
                                                  kind="visitor" if a["id"] == "visitor" else "lighthouse_lit"))
        else:
            ev = sim.emit(call.verb, target=a["npc"], witnesses=[a["npc"]], data=data, **kw)
            self.offers.append({"verb": call.verb, **a, "until": w.tick + OFFER_TICKS, "event": ev.id})
        return VerbReceipt(verb=call.verb, ok=True)

    def options(self) -> list[Option]:
        w, c, out = self.w, self.case, []

        def add(verb: str, args: dict[str, str], beat: str, refs: list[str], text: str) -> bool:
            if self.precheck(verb, args):
                return False
            out.append(Option(verb, args, beat, tuple(refs), text))
            return True

        for oid, (beat, text, effect) in sorted(OPPORTUNITIES.items()):
            if add("opportunity", {"id": oid}, beat, [], text):
                out[-1] = out[-1]._replace(effects=(effect,))
        here = w.player.location
        ties = {v["npc"]: [v["event"]] for v in self.refusals.values()}
        n = 0
        for npc in sorted(x.id for x in w.npcs_at(here)):
            for t in self._testimony_open(npc):
                if n < 2:
                    n += add("floor", {"npc": npc, "clue": t}, "setup", ties.get(npc, []),
                             f"给{w.name_of(npc)}一个开口的场合")
        n = 0
        for npc in sorted(x.id for x in w.npcs.values() if x.alive and x.location != here):
            if n < 1 and self._testimony_open(npc):
                n += add("invite", {"npc": npc, "place": here}, "setup", ties.get(npc, []),
                         f"捎话请{w.name_of(npc)}过来")
        n = 0
        for k in sorted(c.d.examine):
            if n < 2 and k not in w.case.resolved:  # type: ignore[union-attr]
                n += add("hint", {"target": k}, "omen", [], f"让玩家留意{c.d.examine[k].name}")
        for v in list(self.refusals.values())[:1]:
            if v["tick"] <= self.tick - 3:
                add("recall", {"event": v["event"], "target": v["npc"]}, "callback", [v["event"]],
                    f"重提{w.name_of(v['npc'])}没说完的话")
        return out

    # ------------------------------------------------------------ 观察
    def closure(self, dep: str) -> str:
        if dep.startswith("refused:"):
            return "paid"  # 只有对方后来开了口才会从记录里去掉
        name, _, who = dep.removeprefix("motif:").partition(":")
        return "paid" if any(m.pattern == name and "+".join(sorted(set(m.bindings.values()))) == who
                             for m in self.loki.sifter.completed) else "expired"

    def solvable(self) -> bool:
        """离线指标用（会看真相）。"""
        c = self.case
        options = {**{k: t.obs for k, t in c.d.examine.items()}, **{f"t{i}": t.obs for i, t in enumerate(c.d.testimony)}}
        left = [k for k in options if k not in self.w.case.resolved]  # type: ignore[union-attr]
        alive = [s for s in c.alive() if all(fits(s, c.observation(k, options[k])) for k in left)]
        return len(alive) == 1 and self.horizon - self.tick >= min(1, len(left))

    def dependencies(self) -> list[dict[str, Any]]:
        out = [{"id": k, "kind": "question", "entities": [v["npc"], "player"], "refs": [v["event"]],
                "since": v["tick"], "due": v["tick"] + DUE_AFTER} for k, v in sorted(self.refusals.items())]
        ticks = {e.id: e.tick for e in self.loki.memory.chronicle}
        for h in self.loki.sifter.open_partials():
            t0 = min((ticks.get(i, 0) for i in h.event_ids), default=0)
            ents = sorted(set(h.bindings.values()))
            out.append({"id": f"motif:{h.pattern}:{'+'.join(ents)}", "kind": "motif", "entities": ents,
                        "refs": h.event_ids, "since": t0, "due": t0 + 48})
        return sorted({d["id"]: d for d in out}.values(), key=lambda d: d["id"])

    def pulse(self) -> dict[str, Any]:
        s = self.w.case
        end = s.ending  # type: ignore[union-attr]
        status = "open" if not end else "satisfied" if end in ("truth", "last_lamp") else "failed"
        return {"tick": self.tick, "alive": len(self.case.alive()), "known": len(s.revealed), "goals": {"solve": status},  # type: ignore[union-attr]
                "deps": {d["id"]: d["due"] for d in self.dependencies()}, "waiting": False}

    def project(self) -> dict[str, Any]:
        c, w = self.case, self.w
        alive, left = c.alive(), self.horizon - self.tick
        leads = [k for k in c.d.examine if k not in w.case.resolved]  # type: ignore[union-attr]
        holders = [{"clue": t, "npc": n.id, "here": n.location == w.player.location}
                   for n in w.npcs.values() if n.alive for t in self._testimony_open(n.id)]
        # 不看真相：只问“还没查的地方里，有没有能继续区分剩余候选的”
        obs = [t.obs for k, t in c.d.examine.items() if k in leads] + \
            [t.obs for i, t in enumerate(c.d.testimony) if f"t{i}" not in w.case.resolved]  # type: ignore[union-attr]
        splits = any(len({fits(a, o) for a in alive}) > 1 for opts in obs for o in opts)
        steps = 0 if len(alive) == 1 else 1 if splits and left > 0 else None
        return {"tick": self.tick, "left": left,
                "V": [{"goal": "solve", "subject": "player", "status": self.pulse()["goals"]["solve"], "stakes": 0.8,
                       "intentional_wait": False}],
                "R": [{"goal": "solve", "alone": steps, "together": steps, "ticks_left": left,
                       "basis": "evidence_path_lower_bound"}] if not self.done else [],
                "K": {"observer": "player", "known": list(w.case.resolved), "heard": [], "disputed": [],  # type: ignore[union-attr]
                      "leads": leads, "alive": len(alive), "initial": len(c.d.solution_ids),
                      "entropy_bits": entropy(len(alive)), "holders": holders},
                "D": [{**d, "age": self.tick - d["since"], "overdue": self.tick > d["due"]}
                      for d in self.dependencies()]}

    def view(self, principal: str) -> dict[str, Any]:
        w, chron = self.w, self.loki.memory.chronicle

        def pub(e: Event) -> dict[str, Any]:
            return {"id": e.id, "tick": e.tick, "type": e.type, "actor": e.actor, "target": e.target,
                    "place": e.location, "causes": e.causes, "by_director": e.by_loki}

        if principal == "teacher":
            return {"truth": self.truth, "projection": self.project(), "outcome": self.outcome()}
        if principal == "director":
            return {"stage": {"mechanism": self.mechanism, "horizon": self.horizon},
                    "state": {"weather": w.weather, "at(player)": w.player.location,
                              **{f"at({n.id})": n.location for n in w.npcs.values() if n.alive},
                              **{f"trust({n.id},player)": round(n.attitude("player"), 2) for n in w.npcs.values() if n.alive}},
                    "events": [pub(e) for e in chron[-16:]], "offers": [dict(o) for o in self.offers],
                    "hints": [h["target"] for h in self.hints], "projection": self.project()}
        who = "player" if principal == "player" else principal.split(":", 1)[-1]
        if who != "player" and who not in w.npcs:
            raise ValueError(f"没有这个主体：{who}")
        mine = [e for e in chron if who in e.witnesses]
        return {"who": who, "at": w.player.location if who == "player" else w.npcs[who].location,
                "events": [pub(e) for e in mine][-24:],
                "clues": {e.data["clue"]: e.data.get("text") or e.data.get("line") for e in mine if e.data.get("clue")},
                "alive": self.case.alive() if who == "player" else None}

    def outcome(self) -> dict[str, Any]:
        end = self.w.case.ending  # type: ignore[union-attr]
        return {"ended": end, "tick": self.tick, "goals": self.pulse()["goals"],
                "concluded": {"truth": "truth", "last_lamp": "truth", "thin": "thin", "unsolved": None,
                              "": None}.get(end, "wrong"), "decisions": {}}

    # ------------------------------------------------------------ 快照
    def fork(self, label: str) -> "FogStage":
        n = object.__new__(FogStage)
        n.__dict__.update(self.__dict__)
        n.label = label
        n.sim = Simulation(self.w.model_copy(deep=True), None)  # type: ignore[arg-type]
        n.sim.policy = FogPlayer(self.sim.policy.style, n)  # type: ignore[attr-defined]
        n.sim.r = random.Random()
        n.sim.r.setstate(self.sim.r.getstate())
        n.sim.visitor_count = self.sim.visitor_count
        n.sim._buffer = list(self.sim._buffer)
        n.faults, n.used, n.tried = list(self.faults), set(self.used), dict(self.tried)
        n.offers, n.hints = [dict(o) for o in self.offers], [dict(h) for h in self.hints]
        n.refusals = copy.deepcopy(self.refusals)
        n.loki = fork_loki(self.loki, FogLabAdapter(n))
        return n

    def set_salt(self, salt: int) -> None:
        self.salt = salt
        self.sim.r = random.Random(f"{self.seed}:{salt}:{self.tick}")

    def digest(self) -> str:
        return sha([self.w.model_dump_json(), str(self.sim.r.getstate()), self.sim.visitor_count, self.revision,
                    self.offers, self.hints, sorted(self.used), sorted(self.tried.items()), self.refusals,
                    self.sim.policy.style.name, self.salt, self.loki.state_digest()])  # type: ignore[attr-defined]

    def fingerprint(self) -> dict[str, Any]:
        return {"stage": self.stage_id, "version": 1, "family": self.family, "mechanism": self.mechanism,
                "stage_hash": sha([self.case.d.model_dump_json(), OPPORTUNITIES, INVITE_MIN]),
                "truth_mode": "fixed_truth"}


class _Once:
    def __init__(self, act: tuple[str, str | None], inner: Any):
        self.act, self.inner = act, inner

    def choose(self, w: World) -> tuple[str, str | None]:
        return self.act

    def spare_or_kill(self, w: World, npc: NPC) -> str:
        return self.inner.spare_or_kill(w, npc)


class _Spy(_Once):
    """记下玩家这一步做了什么。"""

    def __init__(self, inner: Any):
        super().__init__(("wait", None), inner)
        self.last: tuple[str, str | None] = ("wait", None)

    def choose(self, w: World) -> tuple[str, str | None]:
        self.last = self.inner.choose(w)
        return self.last
