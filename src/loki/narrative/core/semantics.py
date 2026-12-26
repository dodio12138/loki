"""V0.6: small, reusable decision + continuity contracts.
Domain relations (kinship/obligation/resources) remain typed ordinary facts.
This test host is trusted; actors and receipt effects are not an external auth API.
"""
from __future__ import annotations
from collections import Counter
from dataclasses import dataclass
from .narrative_core import Action, ArcStatus, Guard, Invalid, UNKNOWN, Predicate, WorldKind, key
from .group_core import Groups

DECISION_PREDICATES=(
    Predicate("policy.owner",("policy",),"entity:actor|group"),
    Predicate("policy.mode",("policy",),"str"),
    Predicate("policy.version",("policy",),"int"),
    Predicate("decision.policy",("decision",),"entity:policy"),
    Predicate("decision.version",("decision",),"int"),
    Predicate("decision.mode",("decision",),"str"),
    Predicate("decision.status",("decision",),"str"),
    Predicate("decision.intent",("decision",),"str"),
    Predicate("decision.subject",("decision",),"entity:actor"),
    Predicate("decision.eligible",("decision","actor"),"bool"),
    Predicate("decision.allowed",("decision","option"),"bool"),
    Predicate("decision.vote",("decision","actor"),"entity:option"),
    Predicate("decision.result",("decision",),"entity:option"),
)
DISCLOSURE_PREDICATES=(
    Predicate("discourse.source",("disclosure",),"str",fork_inherit=False),
    Predicate("discourse.audience",("disclosure","actor"),"bool",fork_inherit=False),
)
CLOCK_PREDICATES=(Predicate("clock.epoch",(),"int"),)

class Decisions:
    modes={"sole","majority","unanimous"}
    def __init__(self,scope):
        self.s=scope
        self.groups=Groups(scope)
        if any(scope.predicates.get(p.name)!=p for p in DECISION_PREDICATES):
            raise Invalid("decision schema missing")
    def v(self,name,*args): return self.s.value(key(name,*args))
    def _owner_authority(self,owner,actor):
        self.s._entity(actor,"actor");self.s._entity(owner,"actor|group")
        if self.s.entities[owner]=="group": self.groups._leader(owner,actor)
        elif actor!=owner: raise Invalid("policy authority mismatch")
    def _policy(self,p,actor):
        self.s._entity(p,"policy")
        owner=self.v("policy.owner",p)
        if owner is UNKNOWN: raise Invalid("policy not established")
        self._owner_authority(owner,actor)
        return owner
    def _decision(self,d,actor=None):
        self.s._entity(d,"decision");p=self.v("decision.policy",d)
        if p is UNKNOWN: raise Invalid("decision not open")
        if actor is not None: self._policy(p,actor)
        return p
    def _commit(self,id_,actor,kind,updates,causes=()):
        writes=tuple((key(name,*args),value) for name,args,value in updates)
        guards=tuple(Guard(k,self.s.value(k)) for k,_ in writes)
        return self.s.commit([Action(id_,self.s.id,self.s.revision,"contract."+kind,
                                     actor,guards,writes,tuple(causes))])[0]
    def establish(self,id_,p,owner,actor,mode):
        self.s._entity(p,"policy");self._owner_authority(owner,actor)
        if mode not in self.modes or self.v("policy.owner",p) is not UNKNOWN:
            raise Invalid("invalid/duplicate policy")
        return self._commit(id_,actor,"policy_establish",[
            ("policy.owner",(p,),owner),("policy.mode",(p,),mode),("policy.version",(p,),1)])
    def revise(self,id_,p,actor,mode):
        self._policy(p,actor)
        if mode not in self.modes or self.v("policy.mode",p)==mode:
            raise Invalid("invalid/duplicate policy revision")
        return self._commit(id_,actor,"policy_revise",[
            ("policy.mode",(p,),mode),("policy.version",(p,),self.v("policy.version",p)+1)])
    def eligible(self,d):
        self._decision(d)
        return tuple(sorted(a for a,t in self.s.entities.items() if t=="actor" and self.v("decision.eligible",d,a) is True))
    def _check_electorate(self,d):
        p=self._decision(d)
        owner=self.v("policy.owner",p)
        if self.s.entities[owner]=="group":
            opened=next(f.start for f in self.s.history if f.key==key("decision.policy",d))
            if any(not self.groups.member(owner,a) or
                   self.groups._current_record_start(self.groups.k("member",owner,a))>opened
                   for a in self.eligible(d)):
                raise Invalid("electorate epoch changed; cancel and open a new decision")
    def options(self,d):
        self._decision(d)
        return tuple(sorted(a for a,t in self.s.entities.items() if t=="option" and self.v("decision.allowed",d,a) is True))
    def open(self,id_,p,d,actor,eligible,options,intent="",subject=None):
        owner=self._policy(p,actor);self.s._entity(d,"decision")
        if self.v("decision.policy",d) is not UNKNOWN: raise Invalid("decision ID already used")
        voters=tuple(eligible);opts=tuple(options);mode=self.v("policy.mode",p)
        if not voters or len(set(voters))!=len(voters) or not opts or len(set(opts))!=len(opts):
            raise Invalid("nonempty distinct options and voters required")
        if mode=="sole" and len(voters)!=1: raise Invalid("sole rule needs exactly one controller")
        for a in voters:
            self.s._entity(a,"actor")
            if self.s.entities[owner]=="group" and not self.groups.member(owner,a):
                raise Invalid("voter not eligible group member")
        for o in opts:self.s._entity(o,"option")
        u=[("decision.policy",(d,),p),("decision.version",(d,),self.v("policy.version",p)),
           ("decision.mode",(d,),mode),("decision.status",(d,),"open"),
           ("decision.intent",(d,),intent)]
        if subject is not None:
            self.s._entity(subject,"actor");u.append(("decision.subject",(d,),subject))
        u.extend(("decision.eligible",(d,a),True) for a in voters)
        u.extend(("decision.allowed",(d,o),True) for o in opts)
        return self._commit(id_,actor,"decision_open",u)
    def restrict(self,id_,d,actor,option):
        self._decision(d,actor)
        if self.v("decision.status",d)!="open" or option not in self.options(d) or len(self.options(d))<=1:
            raise Invalid("invalid restriction")
        if any(self.v("decision.vote",d,a) is not UNKNOWN for a in self.eligible(d)):
            raise Invalid("option set frozen after first ballot")
        return self._commit(id_,actor,"option_restrict",[("decision.allowed",(d,option),False)])
    def vote(self,id_,d,actor,option):
        self._decision(d);self.s._entity(actor,"actor");self._check_electorate(d)
        if self.v("decision.status",d)!="open" or actor not in self.eligible(d) or option not in self.options(d):
            raise Invalid("not eligible/open/allowed")
        if self.v("decision.vote",d,actor)==option: raise Invalid("unchanged vote")
        # A new ballot updates the current vote and immutable history records its revision.
        return self._commit(id_,actor,"vote",[("decision.vote",(d,actor),option)])
    def resolve(self,id_,d,actor):
        self._decision(d,actor);self._check_electorate(d)
        if self.v("decision.status",d)!="open":raise Invalid("decision not pending")
        voters=self.eligible(d);counts=Counter(self.v("decision.vote",d,a) for a in voters)
        counts.pop(UNKNOWN,None)
        threshold={"sole":1,"majority":len(voters)//2+1,"unanimous":len(voters)}[self.v("decision.mode",d)]
        wins=[o for o,num in counts.items() if num>=threshold]
        if len(wins)!=1:raise Invalid("decision threshold not reached")
        return self._commit(id_,actor,"decision_resolve",[
            ("decision.status",(d,),"resolved"),("decision.result",(d,),wins[0])])
    def cancel(self,id_,d,actor):
        self._decision(d,actor)
        if self.v("decision.status",d)!="open":raise Invalid("only pending decisions can cancel")
        return self._commit(id_,actor,"decision_cancel",[("decision.status",(d,),"cancelled")])
    def expel(self,id_,d,leader,g,subject,affirmative="yes"):
        p=self._decision(d,leader);self.groups._leader(g,leader)
        if self.v("policy.owner",p)!=g or self.v("decision.intent",d)!="expel" or (
          self.v("decision.subject",d)!=subject or self.v("decision.status",d)!="resolved" or
          self.v("decision.result",d)!=affirmative or not self.groups.member(g,subject) or
          subject==leader):
            raise Invalid("no valid, bound, resolved expulsion decision")
        opened=next((f.start for f in self.s.history if f.key==key("decision.policy",d)),None)
        joined=self.groups._current_record_start(self.groups.k("member",g,subject))
        if opened is None or joined>opened:raise Invalid("expulsion result is for an older membership epoch")
        result_key=key("decision.result",d)
        source=next((f.source for f in reversed(self.s.history) if f.key==result_key and f.end is None),None)
        if source is None or source not in self.s.events:raise Invalid("missing decision receipt")
        u=self.groups._reset_member(g,subject)
        if self.groups.v("status",g)=="active" and len(self.groups.members(g))-1<self.groups.v("min_active",g):
            u.append(("status",(g,),"suspended"))
        # Consume decision and remove member together as a single host transaction.
        updates=[("group."+n,k,v) for n,k,v in u]+[("decision.status",(d,),"applied")]
        return self._commit(id_,leader,"expel",updates,(source,))

def narrate(narrative,outer_id,inner_id,inner_event,id_,disclosure,speaker,audience):
    """A valid utterance about a scoped sequence is an actual event, not promotion of its content."""
    s=narrative.scopes[outer_id];inner=narrative.scopes.get(inner_id)
    s._entity(disclosure,"disclosure");s._entity(speaker,"actor")
    if inner is None or inner.kind not in (WorldKind.REPORTED,WorldKind.EXPERIENCE,WorldKind.HYPOTHESIS):
        raise Invalid("no describable source scope")
    if inner_event not in inner.events:raise Invalid("missing scoped event")
    ancestor=inner.parent
    while ancestor is not None and ancestor!=outer_id:ancestor=narrative.scopes[ancestor].parent
    if ancestor!=outer_id:raise Invalid("foreign narrative source")
    if s.value(key("discourse.source",disclosure)) is not UNKNOWN:raise Invalid("duplicate disclosure")
    audience=tuple(audience)
    if len(set(audience))!=len(audience):raise Invalid("duplicate audience")
    for a in audience:s._entity(a,"actor")
    writes=((key("discourse.source",disclosure),inner_event),)+tuple(
        (key("discourse.audience",disclosure,a),True) for a in audience)
    return s.commit([Action(id_,s.id,s.revision,"discourse.tell",speaker,
                          writes=writes,witnesses=audience)])[0]

@dataclass(frozen=True)
class ResetContract:
    scope_id:str
    controller:str
    anchor_tick:int
    physical_keys:tuple
    # Reference policy is explicit: preserve accumulated evidence, roles & authority;
    # no generic projection of imaginary facts to actual scope.

def reset_clock(s,contract:ResetContract,id_,actor):
    if actor!=contract.controller or s.id!=contract.scope_id:
        raise Invalid("reset authority or scope mismatch")
    s._entity(actor,"actor")
    epoch_key=key("clock.epoch");epoch=s.value(epoch_key)
    if type(epoch) is not int or not contract.physical_keys or len(set(contract.physical_keys))!=len(contract.physical_keys):
        raise Invalid("reset requires initialized epoch and explicit keys")
    writes=[]
    for k in contract.physical_keys:
        if k[0].startswith(("group.","policy.","decision.","discourse.","clock.")):
            raise Invalid("protected institutional/discourse state outside reset mask")
        value=s.value_at(k,contract.anchor_tick)
        if value is UNKNOWN:raise Invalid("reference cannot reset unspecified initial fact")
        writes.append((k,value))
    writes.append((epoch_key,epoch+1))
    return s.commit([Action(id_,s.id,s.revision,"continuity.reset",actor,
                          guards=(Guard(epoch_key,epoch),),writes=tuple(writes))])[0]

def mark_wait(s,arc_id,actor,proof_event,until,reason):
    """A bounded, evidenced, intentional suspension of an existing arc, not a new story module."""
    a=s.arcs.get(arc_id);e=s.events.get(proof_event)
    if a is None or a.owner!=actor or e is None or e.actor!=actor or e.kind!=f"intentional_wait:{arc_id}" or (
        type(until) is not int or until<=s.tick or not isinstance(reason,str) or not reason.strip()
    ):raise Invalid("missing authorized wait, event or finite future boundary")
    s.transition_arc(arc_id,ArcStatus.SUSPENDED,proof_event)
    a.wait_until=until;a.wait_reason=reason

def wait_state(s,arc_id):
    a=s.arcs[arc_id]
    if a.status!=ArcStatus.SUSPENDED:return "not_waiting"
    if a.wait_until is None:return "blocked"
    return "intentional" if s.tick<a.wait_until else "review_due"

