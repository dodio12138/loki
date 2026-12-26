"""V0.5 group semantics as a typed-host overlay of V0.4.

All commands construct trusted Actions and commit through Scope.
No external model or untrusted actor IDs are accepted by a public service.
The real host must authenticate the actor and validate goal-progress receipts;
synthetic receipt event kinds here are only reference fixtures.
"""
from __future__ import annotations
from itertools import combinations
from .narrative_core import Scope, Predicate, Action, Guard, Invalid, UNKNOWN, key

GROUP_PREDICATES = (
    Predicate("group.status",("group",),"str"),
    Predicate("group.leader",("group",),"entity:actor"),
    Predicate("group.min_active",("group",),"int"),
    Predicate("group.allow_assignment",("group",),"bool"),
    Predicate("group.invited",("group","actor"),"bool"),
    Predicate("group.member",("group","actor"),"bool"),
    Predicate("group.affiliation",("group","actor"),"str"),
    Predicate("group.joined_at",("group","actor"),"int",fork_inherit=False),
    Predicate("group.goal",("group","goal"),"str"),
    Predicate("group.ack",("group","goal","actor"),"str"),
    Predicate("group.role",("group","goal","actor"),"str"),
    Predicate("group.role_ack",("group","goal","actor"),"bool"),
    Predicate("group.credit",("group","goal","actor"),"str",fork_inherit=False),
    Predicate("group.coordination",("group","goal","actor","actor"),"str",fork_inherit=False),
)

class Groups:
    def __init__(self, scope: Scope):
        self.s=scope
        for p in GROUP_PREDICATES:
            if self.s.predicates.get(p.name)!=p: raise Invalid("group schema missing or mismatched")
    def k(self, name,*args): return key("group."+name,*args)
    def v(self,name,*args): return self.s.value(self.k(name,*args))
    def _group(self,g): self.s._entity(g,"group")
    def _actor(self,a): self.s._entity(a,"actor")
    def _goal(self,g): self.s._entity(g,"goal")
    def _active(self,g,allow_forming=True):
        self._group(g)
        allowed=("forming","active","suspended") if allow_forming else ("active",)
        if self.v("status",g) not in allowed: raise Invalid("group is not operational")
    def _leader(self,g,a):
        self._active(g); self._actor(a)
        if self.v("leader",g)!=a or not self.member(g,a): raise Invalid("not group leader")
    def _goal_open(self,g,q):
        self._active(g); self._goal(q)
        if self.v("goal",g,q)!="open": raise Invalid("group goal not open")
    def member(self,g,a): return self.v("member",g,a) is True
    def members(self,g):
        self._group(g)
        return tuple(sorted(a for a,t in self.s.entities.items() if t=="actor" and self.member(g,a)))
    def goals(self,g):
        return tuple(sorted(q for q,t in self.s.entities.items() if t=="goal" and self.v("goal",g,q) is not UNKNOWN))
    def _accepting(self,g,q,a):
        return self.member(g,a) and self.v("ack",g,q,a)=="accepted"
    def _commit(self,id_,actor,kind,updates,causes=()):
        # Value-based guards guarantee the transition was constructed for this snapshot.
        writes=tuple((self.k(name,*args),v) for name,args,v in updates)
        guards=tuple(Guard(k,self.s.value(k)) for k,_ in writes)
        unique=list(dict.fromkeys(causes))
        a=Action(id_,self.s.id,self.s.revision,"group."+kind,actor,guards,writes,tuple(unique))
        return self.s.commit([a])[0]
    def establish(self,id_,g,founder,min_active=2,allow_assignment=False):
        self._group(g); self._actor(founder)
        if self.v("status",g) is not UNKNOWN or type(min_active) is not int or min_active<1 or type(allow_assignment) is not bool:
            raise Invalid("bad charter or duplicate group")
        return self._commit(id_,founder,"establish",[
            ("status",(g,),"forming"),("leader",(g,),founder),
            ("min_active",(g,),min_active),("allow_assignment",(g,),allow_assignment),
            ("member",(g,founder),True),("affiliation",(g,founder),"voluntary"),
            ("joined_at",(g,founder),self.s.tick+1)])
    def invite(self,id_,g,leader,subject):
        self._leader(g,leader); self._actor(subject)
        if self.member(g,subject) or self.v("invited",g,subject) is True:
            raise Invalid("already member/invited")
        return self._commit(id_,leader,"invite",[("invited",(g,subject),True)])
    def join(self,id_,g,actor):
        self._active(g); self._actor(actor)
        if self.member(g,actor) or self.v("invited",g,actor) is not True:
            raise Invalid("no open invitation")
        return self._commit(id_,actor,"join",[
            ("member",(g,actor),True),("affiliation",(g,actor),"voluntary"),
            ("joined_at",(g,actor),self.s.tick+1),("invited",(g,actor),False)])
    def assign_member(self,id_,g,leader,subject):
        self._leader(g,leader); self._actor(subject)
        if self.v("allow_assignment",g) is not True or self.member(g,subject):
            raise Invalid("no institutional assignment authority")
        # Affiliation by assignment does not assert consent, goal acknowledgement, or obedience.
        return self._commit(id_,leader,"assign_member",[
            ("member",(g,subject),True),("affiliation",(g,subject),"assigned"),
            ("joined_at",(g,subject),self.s.tick+1),("invited",(g,subject),False)])
    def transfer_leadership(self,id_,g,leader,new):
        self._leader(g,leader)
        if not self.member(g,new) or new==leader: raise Invalid("invalid successor")
        return self._commit(id_,leader,"transfer_leadership",[("leader",(g,),new)])
    def _reset_member(self,g,actor):
        u=[("member",(g,actor),False),("invited",(g,actor),False)]
        for q in self.goals(g):
            if self.v("ack",g,q,actor) is not UNKNOWN:
                u.append(("ack",(g,q,actor),"withdrawn"))
            if self.v("role",g,q,actor) is not UNKNOWN:
                u.append(("role",(g,q,actor),"unassigned"))
                u.append(("role_ack",(g,q,actor),False))
            if self.v("credit",g,q,actor) is not UNKNOWN:
                u.append(("credit",(g,q,actor),""))
            for other in self.members(g):
                if other==actor: continue
                a,b=sorted((actor,other))
                if self.v("coordination",g,q,a,b) is not UNKNOWN:
                    u.append(("coordination",(g,q,a,b),""))
        return u
    def leave(self,id_,g,actor):
        self._active(g); self._actor(actor)
        if not self.member(g,actor) or self.v("leader",g)==actor:
            raise Invalid("not a member, or successor required before leader leaves")
        u=self._reset_member(g,actor)
        if self.v("status",g)=="active" and len(self.members(g))-1 < self.v("min_active",g):
            u.append(("status",(g,),"suspended"))
        return self._commit(id_,actor,"leave",u)
    def activate(self,id_,g,leader):
        self._leader(g,leader)
        if self.v("status",g) not in ("forming","suspended") or len(self.members(g))<self.v("min_active",g):
            raise Invalid("minimum active membership unmet or wrong lifecycle")
        return self._commit(id_,leader,"activate",[("status",(g,),"active")])
    def propose_goal(self,id_,g,leader,q):
        self._leader(g,leader); self._goal(q)
        if self.v("goal",g,q) is not UNKNOWN: raise Invalid("goal already defined")
        return self._commit(id_,leader,"adopt_goal",[("goal",(g,q),"open")])
    def acknowledge_goal(self,id_,g,q,actor,accept):
        self._goal_open(g,q); self._actor(actor)
        if not self.member(g,actor) or type(accept) is not bool: raise Invalid("invalid member acknowledgement")
        state="accepted" if accept else "declined"
        if self.v("ack",g,q,actor)==state: raise Invalid("duplicate acknowledgement")
        u=[("ack",(g,q,actor),state)]
        if not accept and self.v("role_ack",g,q,actor) is True:
            u.append(("role_ack",(g,q,actor),False))
        if not accept and self.v("credit",g,q,actor) is not UNKNOWN:
            u.append(("credit",(g,q,actor),""))
        # Old coordination evidence remains historically valid, but cannot count for
        # a new acceptance epoch; remove current projection edges on withdrawal.
        if not accept:
            for other in self.members(g):
                if other==actor: continue
                a,b=sorted((actor,other))
                if self.v("coordination",g,q,a,b) is not UNKNOWN:
                    u.append(("coordination",(g,q,a,b),""))
        return self._commit(id_,actor,"goal_ack",u)
    def role(self,id_,g,q,leader,actor,role):
        self._leader(g,leader); self._goal_open(g,q)
        if not self.member(g,actor) or type(role) is not str or not role.strip() or role=="unassigned":
            raise Invalid("invalid role assignment")
        if self.v("role",g,q,actor)==role: raise Invalid("duplicate role")
        u=[("role",(g,q,actor),role),("role_ack",(g,q,actor),False)]
        # Prior accepted role-specific credit must not be recycled after reassignment.
        if self.v("credit",g,q,actor) is not UNKNOWN: u.append(("credit",(g,q,actor),""))
        for other in self.members(g):
            if other==actor: continue
            a,b=sorted((actor,other))
            if self.v("coordination",g,q,a,b) is not UNKNOWN: u.append(("coordination",(g,q,a,b),""))
        return self._commit(id_,leader,"role_assign",u)
    def accept_role(self,id_,g,q,actor):
        self._goal_open(g,q)
        role=self.v("role",g,q,actor)
        if not self._accepting(g,q,actor) or role in (UNKNOWN,"unassigned") or self.v("role_ack",g,q,actor) is True:
            raise Invalid("no offered role/goal agreement or already accepted")
        return self._commit(id_,actor,"role_ack",[("role_ack",(g,q,actor),True)])
    def _current_record_start(self,k):
        rec=[f.start for f in self.s.history if f.key==k and f.end is None]
        if len(rec)!=1: raise Invalid("missing participation epoch")
        return rec[0]
    def _eligible_credit(self,g,q,event_id):
        e=self.s.events.get(event_id)
        if e is None or e.actor is None or e.kind!=f"goal_progress:{g}:{q}":
            raise Invalid("no matching committed host contribution receipt")
        a=e.actor
        if not self._accepting(g,q,a): raise Invalid("member did not accept collective goal")
        if (self.s.value_at(self.k("member",g,a),e.tick) is not True or
            self.s.value_at(self.k("ack",g,q,a),e.tick)!="accepted" or
            self.s.value_at(self.k("goal",g,q),e.tick)!="open" or
            self.s.value_at(self.k("status",g),e.tick)!="active"):
            raise Invalid("contribution outside authorized group/goal interval")
        if e.tick < max(self._current_record_start(self.k("member",g,a)),self._current_record_start(self.k("ack",g,q,a))):
            raise Invalid("cannot reuse prior membership/acknowledgement epoch")
        return a,e
    def credit(self,id_,g,q,actor,event_id):
        self._active(g,False); self._goal_open(g,q)
        a,e=self._eligible_credit(g,q,event_id)
        if actor!=a: raise Invalid("cannot self-attribute another member's action")
        prev=self.v("credit",g,q,actor)
        if prev not in (UNKNOWN,""): raise Invalid("one credit per active acceptance epoch")
        return self._commit(id_,actor,"credit",[("credit",(g,q,actor),e.id)],(e.id,))
    def joint(self,id_,g,q,leader,event_ids):
        self._leader(g,leader); self._active(g,False); self._goal_open(g,q)
        actors=[]
        for eid in event_ids:
            a,e=self._eligible_credit(g,q,eid)
            if self.v("credit",g,q,a)!=eid or self.v("role_ack",g,q,a) is not True or (
                self.s.value_at(self.k("role_ack",g,q,a),e.tick) is not True
            ) or e.tick<self._current_record_start(self.k("role_ack",g,q,a)):
                raise Invalid("joint action requires credited, accepted-role contributions")
            actors.append(a)
        if len(actors)<2 or len(set(actors))!=len(actors): raise Invalid("need distinct contributing members")
        # Must be a separately committed host receipt linking these observations.
        proof_ids=[e.id for e in self.s.events.values() if e.kind==f"group_joint:{g}:{q}" and
                   set(event_ids).issubset(e.causes)]
        if not proof_ids: raise Invalid("parallel efforts are not automatically a joint action")
        updates=[]
        for a,b in combinations(sorted(actors),2):
            if self.v("coordination",g,q,a,b) not in (UNKNOWN,""):
                raise Invalid("duplicate joint link")
            updates.append(("coordination",(g,q,a,b),proof_ids[-1]))
        return self._commit(id_,leader,"joint",updates,(*event_ids,proof_ids[-1]))
    def finish_goal(self,id_,g,q,leader,evidence_id,abandon=False):
        self._leader(g,leader); self._goal_open(g,q)
        e=self.s.events.get(evidence_id)
        required=f"goal_abandoned:{g}:{q}" if abandon else f"goal_satisfied:{g}:{q}"
        if e is None or e.kind!=required: raise Invalid("no host goal result receipt")
        if self.s.value_at(self.k("goal",g,q),e.tick)!="open":
            raise Invalid("goal receipt predates active goal")
        return self._commit(id_,leader,"goal_end",[("goal",(g,q),"abandoned" if abandon else "satisfied")],(evidence_id,))
    def dissolve(self,id_,g,leader):
        self._leader(g,leader)
        u=[("status",(g,),"dissolved")]
        for a in (x for x,t in self.s.entities.items() if t=="actor"):
            if self.member(g,a): u.extend(self._reset_member(g,a))
            elif self.v("invited",g,a) is True: u.append(("invited",(g,a),False))
        for q in self.goals(g):
            if self.v("goal",g,q)=="open": u.append(("goal",(g,q),"abandoned"))
        # Overlapping coordination edges get reset from both endpoints.
        dedup={(name,args):value for name,args,value in u}
        return self._commit(id_,leader,"dissolve",[(name,args,v) for (name,args),v in dedup.items()])
    def metrics(self,g,q):
        self._group(g);self._goal(q)
        if self.v("goal",g,q) is UNKNOWN: raise Invalid("unknown collective goal")
        cohort=self.members(g);n=len(cohort)
        accepted=tuple(a for a in cohort if self._accepting(g,q,a))
        acknowledged_roles=tuple(a for a in cohort if a in accepted and self.v("role_ack",g,q,a) is True)
        credited=tuple(a for a in accepted if self.v("credit",g,q,a) not in (UNKNOWN,""))
        links=tuple((a,b) for a,b in combinations(cohort,2) if a in credited and b in credited
                    and self.v("coordination",g,q,a,b) not in (UNKNOWN,""))
        ratio=lambda k,d: None if d==0 else k/d
        return {"members":cohort,"accepted":accepted,"roles":acknowledged_roles,"credited":credited,
                "coordination_edges":links,"acceptance_coverage":ratio(len(accepted),n),
                "role_coverage":ratio(len(acknowledged_roles),n),
                "contribution_coverage":ratio(len(credited),n),
                "joint_coparticipation_density":ratio(len(links),n*(n-1)//2)}

