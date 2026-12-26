"""Narrative IR v0.4 executable semantic reference (not Loki runtime).
Python standard library only. Treat host-produced Actions as trusted fixtures;
a production adapter must construct them from registered verbs, never LLM JSON.
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict, replace
from enum import Enum
from copy import deepcopy
from hashlib import sha256
import json
from typing import Any

class Invalid(ValueError): pass

class Unknown(Enum):
    VALUE = "unknown"

UNKNOWN = Unknown.VALUE
Value = bool | int | str
Key = tuple[str, tuple[str, ...]]

class WorldKind(str, Enum):
    ACTUAL = "actual"
    HYPOTHESIS = "hypothesis"
    SIMULATION = "simulation"
    EXPERIENCE = "experience"
    REPORTED = "reported"

@dataclass(frozen=True)
class Predicate:
    name: str
    args: tuple[str, ...]
    result: str
    fork_inherit: bool = True  # projection facts referring to local receipts may opt out

@dataclass(frozen=True)
class Claim:
    key: Key
    value: Value
    at: int
    world: str

@dataclass(frozen=True)
class Fact:
    key: Key
    value: Value
    start: int
    end: int | None
    source: str | None

@dataclass(frozen=True)
class Event:
    id: str
    world: str
    tick: int
    kind: str
    actor: str | None = None
    causes: tuple[str, ...] = ()
    witnesses: tuple[str, ...] = ()
    writes: tuple[tuple[Key, Value], ...] = ()
    claim: Claim | None = None

@dataclass(frozen=True)
class Evidence:
    id: str
    owner: str
    scope: str
    acquired_at: int
    source: str
    claim: Claim
    mode: str  # observation or testimony; a testimony does not establish truth

@dataclass(frozen=True)
class Guard:
    key: Key
    expected: Value | Unknown

@dataclass(frozen=True)
class Action:
    id: str
    world: str
    base_revision: int
    kind: str
    actor: str | None
    guards: tuple[Guard, ...] = ()
    writes: tuple[tuple[Key, Value], ...] = ()
    causes: tuple[str, ...] = ()
    witnesses: tuple[str, ...] = ()
    claim: Claim | None = None

class ArcStatus(str, Enum):
    OPEN = "open"
    SUSPENDED = "suspended"
    SATISFIED = "satisfied"
    FAILED = "failed"
    ABANDONED = "abandoned"
    OPEN_ENDED = "open_ended"

@dataclass
class Arc:
    id: str
    owner: str
    goal: str
    status: ArcStatus = ArcStatus.OPEN
    parent: str | None = None
    proof: str | None = None
    repeats: int = 0
    repeat_limit: int = 1
    wait_until: int | None = None
    wait_reason: str | None = None

@dataclass(frozen=True)
class Interpretation:
    event_id: str
    observer: str
    label: str
    evidence: tuple[str, ...]

@dataclass(frozen=True)
class Proposal:
    id: str
    scope: str
    base_revision: int
    rule: str
    binding: tuple[tuple[str, str], ...]
    source_event_ids: tuple[str, ...]
    required: tuple[Guard, ...]
    target_arcs: tuple[str, ...]

@dataclass
class Scope:
    id: str
    kind: WorldKind
    entities: dict[str, str]
    predicates: dict[str, Predicate]
    parent: str | None = None
    base_revision: int | None = None
    base_tick: int | None = None
    tick: int = 0
    revision: int = 0
    facts: dict[Key, Value] = field(default_factory=dict)
    history: list[Fact] = field(default_factory=list)
    events: dict[str, Event] = field(default_factory=dict)
    evidence: dict[str, Evidence] = field(default_factory=dict)
    arcs: dict[str, Arc] = field(default_factory=dict)
    links: set[tuple[str, str, str]] = field(default_factory=set)
    interpretations: list[Interpretation] = field(default_factory=list)
    choices: dict[str, tuple[str, str]] = field(default_factory=dict)

    def _entity(self, entity: str, kind: str | None = None):
        if entity not in self.entities:
            raise Invalid(f"unknown entity {entity}")
        if kind and self.entities[entity] not in kind.split("|"):
            raise Invalid(f"wrong type for {entity}")
    def _key(self, key: Key):
        pred, args = key
        if pred not in self.predicates or len(args) != len(self.predicates[pred].args):
            raise Invalid(f"bad predicate or arity: {key}")
        for arg, expected in zip(args, self.predicates[pred].args):
            self._entity(arg, None if expected == "*" else expected)
    def _value(self, key: Key, value: Value):
        self._key(key)
        result = self.predicates[key[0]].result
        if result.startswith("entity:"):
            if not isinstance(value, str): raise Invalid("entity-valued fact needs ID")
            self._entity(value, result.split(":", 1)[1])
        elif {"bool": bool, "int": int, "str": str}.get(result) is not type(value):
            raise Invalid(f"wrong value type for {key}: {value!r}")
    def seed(self, key: Key, value: Value):
        if self.tick != 0 or self.revision != 0 or self.events:
            raise Invalid("initialization only")
        self._value(key, value)
        if key in self.facts:
            raise Invalid("duplicate initial functional fact")
        self.facts[key] = value
        self.history.append(Fact(key, value, 0, None, None))
    def value(self, key: Key):
        self._key(key)
        return self.facts.get(key, UNKNOWN)
    def value_at(self, key: Key, tick: int):
        self._key(key)
        if tick < 0 or tick > self.tick: raise Invalid("time outside scope")
        records = [x.value for x in self.history if x.key == key and x.start <= tick and
                   (x.end is None or tick < x.end)]
        if len(records) > 1: raise Invalid("overlapping functional fact")
        return records[0] if records else UNKNOWN
    def _set(self, key, value, event):
        if self.facts.get(key, UNKNOWN) == value:
            return
        for i, old in enumerate(self.history):
            if old.key == key and old.end is None:
                self.history[i] = replace(old, end=event.tick)
        self.facts[key] = value
        self.history.append(Fact(key, value, event.tick, None, event.id))
    def digest(self):
        def canon(v):
            if isinstance(v, Enum): return v.value
            if isinstance(v, dict):
                return sorted([(canon(k),canon(x)) for k,x in v.items()],
                              key=lambda x: json.dumps(x[0], sort_keys=True))
            if isinstance(v, set):
                return sorted([canon(x) for x in v], key=lambda x: json.dumps(x, sort_keys=True))
            if isinstance(v, (tuple,list)): return [canon(x) for x in v]
            return v
        return sha256(json.dumps(canon(asdict(self)), separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    def _claim(self, claim: Claim):
        if claim.world != self.id:
            raise Invalid("claim references foreign scope")
        if claim.at < 0 or claim.at > self.tick:
            raise Invalid("claim concerns time not yet represented")
        self._value(claim.key, claim.value)
    def _precheck(self, a: Action):
        if a.world != self.id or a.base_revision != self.revision:
            raise Invalid("stale or wrong-scope action")
        event_id = f"{self.id}:{a.id}"
        if event_id in self.events: raise Invalid("duplicate action ID")
        if a.actor is not None: self._entity(a.actor, "actor")
        for witness in a.witnesses: self._entity(witness, "actor")
        for cause in a.causes:
            if cause not in self.events: raise Invalid("unknown/uncommitted cause")
        for g in a.guards:
            if g.expected is not UNKNOWN: self._value(g.key, g.expected)
            if self.value(g.key) != g.expected: raise Invalid("guard unmet")
        keys = set()
        for key,value in a.writes:
            self._value(key,value)
            if key in keys: raise Invalid("multiple writes to functional key")
            keys.add(key)
        if a.claim:
            self._claim(a.claim)
            if a.kind not in ("say", "report") or a.actor is None:
                raise Invalid("only speech/report actions carry claims")
    def commit(self, actions: list[Action]):
        """Host/trusted simulator boundary, all actions evaluated on same pre-state.
        Actual and simulation scopes can be stepped; other scopes are descriptions.
        Rejected batch has zero side effects. Each accepted batch is one logical tick.
        """
        if self.kind not in (WorldKind.ACTUAL, WorldKind.SIMULATION):
            raise Invalid("read-only narrative scope")
        return self._append_batch(actions)
    def describe(self, actions: list[Action]):
        """Author/import a scoped nonphysical sequence; never a live host action."""
        if self.kind not in (WorldKind.HYPOTHESIS,WorldKind.EXPERIENCE,WorldKind.REPORTED):
            raise Invalid("description cannot edit host or simulator")
        return self._append_batch(actions)
    def _append_batch(self, actions):
        if not actions: raise Invalid("empty batch; use explicit wait action")
        seen_ids, prior_writes, prior_reads = set(), set(), set()
        for a in actions:
            self._precheck(a)
            if a.id in seen_ids: raise Invalid("duplicate batch action ID")
            seen_ids.add(a.id)
            writes = {k for k,_ in a.writes}
            reads = {g.key for g in a.guards}
            if a.claim: reads.add(a.claim.key)
            if writes & (prior_writes | prior_reads) or reads & prior_writes:
                raise Invalid("parallel read/write conflict")
            prior_writes |= writes
            prior_reads |= reads
        # Preview checked, publish as one batch. Sequential dependent actions use next revision.
        result = []
        next_tick = self.tick + 1
        for a in actions:
            e = Event(f"{self.id}:{a.id}", self.id, next_tick, a.kind, a.actor,
                      a.causes, a.witnesses, a.writes, a.claim)
            self.events[e.id] = e
            for key,value in e.writes: self._set(key,value,e)
            result.append(e)
        self.tick = next_tick; self.revision += 1
        return result
    def receive(self, event_id: str, observer: str, evidence_id: str,
                key: Key | None = None):
        self._entity(observer, "actor")
        if evidence_id in self.evidence: raise Invalid("duplicate evidence")
        e = self.events.get(event_id)
        if e is None or observer not in e.witnesses:
            raise Invalid("not an authorized witness")
        if key is None:
            if e.claim is None: raise Invalid("event has no claim")
            claim = e.claim; mode = "testimony"
        else:
            matches = [v for k,v in e.writes if k == key]
            if len(matches)!=1: raise Invalid("not a witnessed fact change")
            claim = Claim(key,matches[0],e.tick,self.id); mode = "observation"
        ev = Evidence(evidence_id, observer, self.id, self.tick, e.id, claim, mode)
        self.evidence[ev.id] = ev
        return ev
    def belief(self, observer: str, key: Key, about_tick: int):
        self._entity(observer, "actor"); self._key(key)
        vals = {x.claim.value for x in self.evidence.values()
                if x.owner == observer and x.claim.key == key and x.claim.at == about_tick
                and x.claim.world == self.id}
        if not vals: return ("unknown", None)
        if len(vals) > 1: return ("disputed", tuple(sorted(vals, key=str)))
        return ("supported", next(iter(vals)))
    def reframe(self, event_id, observer, label, evidence_ids):
        self._entity(observer,"actor")
        if event_id not in self.events: raise Invalid("event not found")
        if not evidence_ids: raise Invalid("interpretation lacks evidence")
        for id_ in evidence_ids:
            if id_ not in self.evidence or self.evidence[id_].owner != observer:
                raise Invalid("invalid/private evidence")
        self.interpretations.append(Interpretation(event_id, observer, label, tuple(evidence_ids)))
    def open_arc(self, id_, owner, goal, parent=None, repeat_limit=1):
        self._entity(owner,"actor|group")
        if id_ in self.arcs or repeat_limit < 0: raise Invalid("arc duplicate/bad bound")
        if parent and (parent not in self.arcs or self.arcs[parent].status != ArcStatus.OPEN):
            raise Invalid("invalid parent")
        self.arcs[id_] = Arc(id_,owner,goal,parent=parent,repeat_limit=repeat_limit)
    def transition_arc(self,id_,status,proof):
        a = self.arcs[id_]
        allowed = {
            ArcStatus.OPEN:{ArcStatus.SUSPENDED,ArcStatus.SATISFIED,ArcStatus.FAILED,ArcStatus.ABANDONED,ArcStatus.OPEN_ENDED},
            ArcStatus.SUSPENDED:{ArcStatus.OPEN,ArcStatus.FAILED,ArcStatus.ABANDONED,ArcStatus.OPEN_ENDED}
        }
        if status not in allowed.get(a.status,set()) or proof not in self.events:
            raise Invalid("invalid lifecycle update or missing proof")
        if status == ArcStatus.SATISFIED and any(
            x.parent == id_ and x.status not in (ArcStatus.SATISFIED,ArcStatus.ABANDONED)
            for x in self.arcs.values()
        ): raise Invalid("child unresolved")
        a.status=status; a.proof=proof
        if status != ArcStatus.SUSPENDED: a.wait_until=None; a.wait_reason=None
        # A failed child suspends the parent rather than manufacturing a success.
        if status == ArcStatus.FAILED and a.parent:
            p = self.arcs[a.parent]
            if p.status == ArcStatus.OPEN: p.status=ArcStatus.SUSPENDED;p.proof=proof
    def repeat(self,id_):
        a=self.arcs[id_]
        if a.status != ArcStatus.OPEN or a.repeats >= a.repeat_limit:
            raise Invalid("repeat limit or inactive arc")
        a.repeats+=1
    def choose(self, choice_id, actor, controller, options, selected):
        self._entity(actor,"actor"); self._entity(controller,"actor")
        if actor != controller or choice_id in self.choices or selected not in options:
            raise Invalid("unauthorized/invalid/repeated choice")
        self.choices[choice_id]=(actor,selected)
    def propose_link(self,id_,left,right,source_event_ids,guards,binding=()):
        if left == right or any(x not in self.arcs or self.arcs[x].status!=ArcStatus.OPEN for x in (left,right)):
            raise Invalid("link endpoints not open")
        if not source_event_ids or any(x not in self.events for x in source_event_ids):
            raise Invalid("link needs real evidence")
        if any(self.value(g.key)!=g.expected for g in guards):
            raise Invalid("link guard not met")
        if (left,right,"potential") in self.links:
            raise Invalid("duplicate link")
        return Proposal(id_, self.id,self.revision,"link",tuple(binding),
                        tuple(source_event_ids),tuple(guards),(left,right))
    def record_plan(self, proposal):
        if proposal.scope!=self.id or proposal.base_revision!=self.revision or proposal.rule!="link":
            raise Invalid("stale/wrong-scope proposal")
        # Validate again; this creates a hypothetical relationship only, never a world action.
        self.propose_link(proposal.id,*proposal.target_arcs,proposal.source_event_ids,
                          proposal.required,proposal.binding)
        self.links.add((*proposal.target_arcs,"potential"))

class Narrative:
    def __init__(self):
        self.scopes: dict[str,Scope] = {}
    def actual(self,id_,entities,predicates):
        if self.scopes: raise Invalid("only one root actual world")
        s=Scope(id_,WorldKind.ACTUAL,dict(entities),{p.name:p for p in predicates})
        self.scopes[id_]=s; return s
    def fork(self,parent_id,id_,kind=WorldKind.SIMULATION):
        if id_ in self.scopes or kind==WorldKind.ACTUAL: raise Invalid("invalid child scope")
        parent=self.scopes[parent_id]
        # Conservative semantics: branch shares established current facts as a seed,
        # no remapping old evidence/history as if it were observed in the new scope.
        child=Scope(id_,kind,deepcopy(parent.entities),deepcopy(parent.predicates),
                    parent.id,parent.revision,parent.tick,tick=0)
        for key,value in parent.facts.items():
            if parent.predicates[key[0]].fork_inherit: child.seed(key,value)
        self.scopes[id_]=child; return child

def key(pred,*args): return (pred,tuple(args))

