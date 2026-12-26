import copy
import unittest
from narrative_core import (Narrative, Predicate, WorldKind, Action, Claim, Guard,
                            ArcStatus, UNKNOWN, Invalid, key)

class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.n=Narrative()
        self.s=self.n.actual("actual",{"p":"actor","pip":"actor","a":"actor","b":"actor",
              "reader":"actor","letter":"item","leaf":"item"},
              [Predicate("owns",("item",),"entity:actor"),
               Predicate("knows",("actor",),"bool"),
               Predicate("alive",("actor",),"bool"),
               Predicate("cost",("actor",),"int"),
               Predicate("belief_hint",("actor",),"str"),
               Predicate("painted",("item",),"bool")])
        self.owns=key("owns","letter")
        self.knows=key("knows","pip")
        self.alive=key("alive","a")
        self.s.seed(self.owns,"a"); self.s.seed(self.alive,True)
    def act(self,id_,kind="event",actor="p",guards=(),writes=(),causes=(),witnesses=(),claim=None,scope=None):
        s=scope or self.s
        return Action(id_,s.id,s.revision,kind,actor,guards,writes,causes,witnesses,claim)
    def commit(self,*args,scope=None,**kw):
        s=scope or self.s; return s.commit([self.act(*args,scope=s,**kw)])[0]
    def unchanged(self, fn,scope=None):
        s=scope or self.s; before=s.digest()
        with self.assertRaises(Invalid): fn()
        self.assertEqual(before,s.digest())
    # A. type/entity/event references
    def test_unknown_entity_rejected(self):
        self.unchanged(lambda:self.commit("bad",actor="ghost"))
    def test_type_and_arity(self):
        self.unchanged(lambda:self.commit("bad",writes=((key("owns","p"),"a"),)))
        self.unchanged(lambda:self.commit("bad2",writes=((self.alive,"yes"),)))
        self.unchanged(lambda:self.commit("bad3",writes=((key("owns"),"a"),)))
    def test_no_future_cause(self):
        self.unchanged(lambda:self.commit("bad",causes=("actual:future",)))
    def test_causal_reference_and_history(self):
        e=self.commit("help")
        a=self.commit("give",writes=((self.owns,"pip"),),causes=(e.id,))
        self.assertEqual(a.causes,(e.id,))
        self.assertEqual(self.s.value_at(self.owns,0),"a")
        self.assertEqual(self.s.value_at(self.owns,1),"a")
        self.assertEqual(self.s.value_at(self.owns,2),"pip")
    # B. contradictory facts and unknown
    def test_duplicate_initial_fact(self):
        self.unchanged(lambda:self.s.seed(self.owns,"b"))
    def test_unknown_not_false(self):
        self.assertIs(self.s.value(self.knows),UNKNOWN)
        self.unchanged(lambda:self.commit("bad",guards=(Guard(self.knows,False),)))
        self.commit("discover",guards=(Guard(self.knows,UNKNOWN),),writes=((self.knows,True),))
        self.assertIs(self.s.value(self.knows),True)
    def test_double_write_rejected(self):
        self.unchanged(lambda:self.commit("bad",writes=((self.owns,"a"),(self.owns,"b"))))
    def test_stale_action_rejected(self):
        a=self.act("later")
        self.commit("now")
        self.unchanged(lambda:self.s.commit([a]))
    # C. knowledge vs claims and witnesses
    def test_lie_cannot_modify_world(self):
        e=self.commit("lie","say",actor="b",witnesses=("p",),claim=Claim(self.alive,False,0,"actual"))
        self.s.receive(e.id,"p","e1")
        self.assertEqual(self.s.belief("p",self.alive,0),("supported",False))
        self.assertIs(self.s.value(self.alive),True)
        self.assertEqual(self.s.belief("pip",self.alive,0),("unknown",None))
        self.unchanged(lambda:self.s.receive(e.id,"pip","steal"))
    def test_disputed_testimony(self):
        a=self.commit("a_says","say",actor="a",witnesses=("p",),claim=Claim(self.alive,True,0,"actual"))
        b=self.commit("b_says","say",actor="b",witnesses=("p",),claim=Claim(self.alive,False,0,"actual"))
        self.s.receive(a.id,"p","one");self.s.receive(b.id,"p","two")
        self.assertEqual(self.s.belief("p",self.alive,0)[0],"disputed")
    def test_observation_and_no_unrelated_fact_leak(self):
        e=self.commit("paint",writes=((key("painted","leaf"),True),),witnesses=("reader",))
        self.s.receive(e.id,"reader","seen",key("painted","leaf"))
        self.assertEqual(self.s.belief("reader",key("painted","leaf"),e.tick),("supported",True))
        self.unchanged(lambda:self.s.receive(e.id,"reader","bad",self.owns))
    # D. NEST lifecycle
    def test_failed_child_suspends_parent(self):
        self.s.open_arc("main","p","depart")
        self.s.open_arc("child","p","find letter",parent="main")
        e=self.commit("miss")
        self.s.transition_arc("child",ArcStatus.FAILED,e.id)
        self.assertEqual(self.s.arcs["main"].status,ArcStatus.SUSPENDED)
        self.unchanged(lambda:self.s.transition_arc("main",ArcStatus.SATISFIED,e.id))
    def test_success_child_required(self):
        self.s.open_arc("main","p","return")
        self.s.open_arc("child","p","retrieve",parent="main")
        e=self.commit("wait")
        self.unchanged(lambda:self.s.transition_arc("main",ArcStatus.SATISFIED,e.id))
        child=self.commit("retrieve")
        self.s.transition_arc("child",ArcStatus.SATISFIED,child.id)
        main=self.commit("return")
        self.s.transition_arc("main",ArcStatus.SATISFIED,main.id)
        self.assertEqual(self.s.arcs["main"].status,ArcStatus.SATISFIED)
    def test_open_ended_not_failure(self):
        self.s.open_arc("question","p","which door")
        e=self.commit("cut")
        self.s.transition_arc("question",ArcStatus.OPEN_ENDED,e.id)
        self.assertEqual(self.s.arcs["question"].status,ArcStatus.OPEN_ENDED)
    # E. PAR conflict and transaction
    def test_parallel_conflict_no_partial_commit(self):
        a=self.act("give_a",writes=((self.owns,"pip"),))
        b=self.act("give_b",writes=((self.owns,"b"),))
        self.unchanged(lambda:self.s.commit([a,b]))
    def test_parallel_read_write_conflict(self):
        a=self.act("use",guards=(Guard(self.owns,"a"),))
        b=self.act("move",writes=((self.owns,"pip"),))
        self.unchanged(lambda:self.s.commit([a,b]))
    def test_parallel_disjoint(self):
        a=self.act("give",writes=((self.owns,"pip"),))
        b=self.act("learn",writes=((self.knows,True),))
        r=self.s.commit([a,b])
        self.assertEqual(r[0].tick,r[1].tick)
        self.assertEqual(self.s.value(self.owns),"pip")
    # F. bounded repetition, choices
    def test_repeat_bound_and_player_authority(self):
        self.s.open_arc("trial","p","learn",repeat_limit=2)
        self.s.repeat("trial");self.s.repeat("trial")
        self.unchanged(lambda:self.s.repeat("trial"))
        self.unchanged(lambda:self.s.choose("c","pip","p",("yes","no"),"yes"))
        self.s.choose("c","p","p",("yes","no"),"no")
        self.assertEqual(self.s.choices["c"],("p","no"))
        self.unchanged(lambda:self.s.choose("c","p","p",("yes","no"),"yes"))
    # G. world scopes
    def test_branch_isolation(self):
        before=self.s.digest(); sim=self.n.fork("actual","sim")
        self.commit("steal",writes=((self.owns,"b"),),scope=sim)
        self.assertEqual(before,self.s.digest())
        self.assertEqual(sim.value(self.owns),"b")
        self.unchanged(lambda:self.s.commit([self.act("wrong",scope=sim)]))
    def test_hypothesis_read_only(self):
        h=self.n.fork("actual","hyp",WorldKind.HYPOTHESIS)
        self.unchanged(lambda:h.commit([self.act("rewrite",scope=h,writes=((self.owns,"b"),))]),h)
        self.unchanged(lambda:self.n.fork("actual","actual2",WorldKind.ACTUAL))
    def test_same_initial_snapshot_determinism(self):
        a=self.n.fork("actual","a1");b=copy.deepcopy(a)
        op=self.act("transfer",writes=((self.owns,"pip"),),scope=a)
        a.commit([op]);b.commit([op]);self.assertEqual(a.digest(),b.digest())
    # H. LINK/REFRAME no physical mutation, stale proposal
    def test_link_plan_is_not_world_event(self):
        self.s.open_arc("relation","pip","repay")
        self.s.open_arc("departure","p","find letter")
        e=self.commit("help",writes=((self.knows,True),))
        events=copy.deepcopy(self.s.events);facts=copy.deepcopy(self.s.facts)
        prop=self.s.propose_link("p1","relation","departure",(e.id,),(Guard(self.knows,True),))
        self.assertEqual(events,self.s.events);self.assertEqual(facts,self.s.facts)
        self.s.record_plan(prop)
        self.assertIn(("relation","departure","potential"),self.s.links)
        self.assertEqual(events,self.s.events);self.assertEqual(facts,self.s.facts)
        self.unchanged(lambda:self.s.record_plan(prop))
    def test_link_stale_guard(self):
        self.s.open_arc("r","pip","help");self.s.open_arc("d","p","depart")
        e=self.commit("help",writes=((self.knows,True),))
        p=self.s.propose_link("p","r","d",(e.id,),(Guard(self.knows,True),))
        self.commit("forgot",writes=((self.knows,False),))
        self.unchanged(lambda:self.s.record_plan(p))
    def test_reframe_preserves_fact_history(self):
        first=self.commit("leaf_seen",witnesses=("reader",))
        later=self.commit("explain","say",actor="a",witnesses=("reader",),claim=Claim(key("painted","leaf"),True,0,"actual"))
        self.s.receive(later.id,"reader","why")
        facts=copy.deepcopy(self.s.history);events=copy.deepcopy(self.s.events)
        self.s.reframe(first.id,"reader","planted hope",("why",))
        self.assertEqual(self.s.history,facts);self.assertEqual(self.s.events,events)
        self.unchanged(lambda:self.s.reframe(first.id,"p","stolen interpretation",("why",)))
if __name__=="__main__": unittest.main()

