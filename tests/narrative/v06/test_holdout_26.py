"""Frozen 13-title x 2-mechanism matrix. Original abstract fixtures, not adaptations.
The one unsupported mechanism is skipped and remains in the denominator.
"""
import unittest
from narrative_core import *
from group_core import GROUP_PREDICATES,Groups
from semantics import *

class HoldoutTests(unittest.TestCase):
    def setUp(self):
        self.n=Narrative()
        e={**{x:"actor" for x in ("a","b","c","player","narrator","reader","elder","child")},
           "group":"group","g":"goal","p":"policy","d1":"decision","d2":"decision",
           "yes":"option","no":"option","left":"option","right":"option","rec":"disclosure","item":"item"}
        p=[Predicate("state",("actor",),"str"),Predicate("alive",("actor",),"bool"),
           Predicate("funds",("actor",),"int"),Predicate("time",("actor",),"int"),
           Predicate("name",("actor",),"str"),Predicate("priority",("actor",),"str"),
           Predicate("parent",("actor","actor"),"bool"),
           Predicate("duty",("actor","actor"),"str"),Predicate("owner",("item",),"entity:actor|group"),
           *GROUP_PREDICATES,*DECISION_PREDICATES,*DISCLOSURE_PREDICATES,*CLOCK_PREDICATES]
        self.s=self.n.actual("actual",e,p);self.g=Groups(self.s);self.d=Decisions(self.s)
    def ev(self,id_,kind="event",actor="a",writes=(),guards=(),causes=(),witnesses=(),claim=None,scope=None,description=False):
        s=scope or self.s;a=Action(id_,s.id,s.revision,kind,actor,tuple(guards),tuple(writes),tuple(causes),tuple(witnesses),claim)
        return (s.describe if description else s.commit)([a])[0]
    def unchanged(self,f,s=None):
        s=s or self.s; before=s.digest()
        with self.assertRaises(Invalid):f()
        self.assertEqual(s.digest(),before)
    def team(self,actors=("a","b","c")):
        self.g.establish("group_create","group","a")
        for a in actors[1:]:
            self.g.invite("invite_"+a,"group","a",a);self.g.join("join_"+a,"group",a)
        self.g.activate("group_active","group","a")
        self.g.propose_goal("group_goal","group","a","g")
    def group_policy(self,mode="unanimous"):
        self.d.establish("policy","p","group","a",mode)
    def speak(self,id_,actor,observer,k,value,about=0):
        e=self.ev(id_,"say",actor,witnesses=(observer,),claim=Claim(k,value,about,self.s.id))
        self.s.receive(e.id,observer,"e_"+id_)
        return e
    # Seven Samurai: coalition; collective versus individual outcome.
    def test_01_coalition(self):
        self.team()
        self.assertEqual(self.g.members("group"),("a","b","c"))
        self.assertEqual(self.g.metrics("group","g")["acceptance_coverage"],0)
        for a in ("a","b"):self.g.acknowledge_goal("ack_"+a,"group","g",a,True)
        self.assertAlmostEqual(self.g.metrics("group","g")["acceptance_coverage"],2/3)
    def test_02_individual_cost_distinct(self):
        self.team();self.s.open_arc("personal","b","return");self.s.open_arc("collective","group","rescue")
        e=self.ev("cost","loss","b");self.s.transition_arc("personal",ArcStatus.FAILED,e.id)
        res=self.ev("done","goal_satisfied:group:g");self.g.finish_goal("complete","group","g","a",res.id)
        self.s.transition_arc("collective",ArcStatus.SATISFIED,res.id)
        self.assertEqual(self.s.arcs["personal"].status,ArcStatus.FAILED)
        self.assertEqual(self.g.v("goal","group","g"),"satisfied")
    # Twelve Angry Men: dissent; unanimous decision threshold.
    def test_03_dissent(self):
        self.team();self.g.acknowledge_goal("a_yes","group","g","a",True)
        self.g.acknowledge_goal("b_no","group","g","b",False)
        self.assertTrue(self.g.member("group","b"))
        self.assertEqual(self.g.v("ack","group","g","b"),"declined")
    def test_04_unanimity(self):
        self.team();self.group_policy()
        self.d.open("open","p","d1","a",("a","b","c"),("yes","no"))
        for a,o in [("a","yes"),("b","yes"),("c","no")]:self.d.vote("vote_"+a,"d1",a,o)
        self.unchanged(lambda:self.d.resolve("premature","d1","a"))
        self.d.vote("reconsider","d1","c","yes");self.d.resolve("resolve","d1","a")
        self.assertEqual(self.d.v("decision.result","d1"),"yes")
        self.d.open("next","p","d2","a",("a","b","c"),("yes","no"))
        self.g.leave("leave_c","group","c")
        self.g.invite("reinvite_c","group","a","c");self.g.join("rejoin_c","group","c")
        self.unchanged(lambda:self.d.vote("stale_epoch","d2","c","yes"))
        self.d.cancel("cancel","d2","a")
    # Animal Farm: leadership; policy migration without rewriting prior rule.
    def test_05_authority_transfer(self):
        self.team();self.g.transfer_leadership("transfer","group","a","b")
        self.unchanged(lambda:self.g.invite("wrong","group","a","player"))
        # Use existing known actor; old leader is still a member but no longer governs.
        self.g.invite("valid","group","b","player")
        self.assertEqual(self.g.v("leader","group"),"b")
    def test_06_institutional_policy_version(self):
        self.team();self.group_policy()
        self.d.open("open","p","d1","a",("a","b","c"),("yes","no"))
        self.unchanged(lambda:self.d.revise("unauthorized","p","b","majority"))
        self.d.revise("revision","p","a","majority")
        self.d.open("new","p","d2","a",("a","b","c"),("yes","no"))
        self.assertEqual(self.d.v("decision.mode","d1"),"unanimous")
        self.assertEqual(self.d.v("decision.mode","d2"),"majority")
        for d in ("d1","d2"):
            self.d.vote("va_"+d,d,"a","yes");self.d.vote("vb_"+d,d,"b","yes")
        self.unchanged(lambda:self.d.resolve("old","d1","a"))
        self.d.resolve("new_result","d2","a")
    # Journey to the West: divergent beliefs; forced expulsion.
    def test_07_role_beliefs(self):
        k=key("state","c");self.s.seed(k,"disguised")
        self.speak("claim_a","a","b",k,"ordinary")
        self.speak("claim_b","b","a",k,"disguised")
        self.assertEqual(self.s.belief("b",k,0),("supported","ordinary"))
        self.assertEqual(self.s.belief("a",k,0),("supported","disguised"))
        self.assertEqual(self.s.value(k),"disguised")
    def test_08_expulsion_not_consent(self):
        self.team();self.group_policy("sole")
        self.d.open("open","p","d1","a",("a",),("yes","no"),intent="expel",subject="b")
        self.unchanged(lambda:self.d.expel("premature","d1","a","group","b"))
        self.d.vote("vote","d1","a","yes");self.d.resolve("result","d1","a")
        self.unchanged(lambda:self.d.expel("wrong","d1","a","group","c"))
        tick=self.s.tick;self.d.expel("apply","d1","a","group","b")
        self.assertFalse(self.g.member("group","b"))
        self.assertTrue(self.s.value_at(self.g.k("member","group","b"),tick))
        self.assertEqual(self.d.v("decision.status","d1"),"applied")
    # In a Grove: testimony alternatives; distinct incompatible narrated worlds.
    def test_09_disputed_testimony(self):
        k=key("state","c")
        self.speak("a_says","a","reader",k,"one")
        self.speak("b_says","b","reader",k,"other")
        self.assertEqual(self.s.belief("reader",k,0)[0],"disputed")
        self.assertIs(self.s.value(k),UNKNOWN)
    def test_10_alternative_worlds(self):
        k=key("state","c")
        x=self.n.fork("actual","report_a",WorldKind.REPORTED)
        y=self.n.fork("actual","report_b",WorldKind.REPORTED)
        self.ev("account","claim",writes=((k,"one"),),scope=x,description=True)
        self.ev("account","claim",writes=((k,"other"),),scope=y,description=True)
        self.assertEqual(x.value(k),"one");self.assertEqual(y.value(k),"other")
        self.assertIs(self.s.value(k),UNKNOWN)
    # Arabian Nights: nested tale; storytelling as a causal actual action.
    def test_11_nested_report(self):
        level1=self.n.fork("actual","tale",WorldKind.REPORTED)
        level2=self.n.fork("tale","inner",WorldKind.REPORTED)
        e=self.ev("story","event",scope=level2,description=True)
        self.assertEqual(level2.parent,"tale");self.assertFalse(self.s.events)
        narrate(self.n,"actual","inner",e.id,"tell","rec","a",("b",))
        self.assertEqual(self.s.value(key("discourse.source","rec")),e.id)
    def test_12_telling_causes_new_choice(self):
        k=key("state","c")
        inner=self.n.fork("actual","tale",WorldKind.REPORTED)
        e=self.ev("fiction","claim",writes=((k,"imagined"),),scope=inner,description=True)
        told=narrate(self.n,"actual","tale",e.id,"tell","rec","a",("b",))
        reaction=self.ev("wait","listener_choice","b",causes=(told.id,))
        self.assertEqual(reaction.causes,(told.id,))
        self.assertIs(self.s.value(k),UNKNOWN)
        self.unchanged(lambda:self.ev("bad","claim",causes=(e.id,)))
    # Metamorphosis: stable identity, changing duty.
    def test_13_identity_body_change(self):
        k=key("state","a");self.s.seed(k,"human")
        self.ev("changed","event",writes=((k,"other form"),))
        self.assertEqual(self.s.value_at(k,0),"human")
        self.assertEqual(self.s.value(k),"other form")
        self.assertIn("a",self.s.entities)
    def test_14_duty_transition(self):
        k=key("duty","a","b");self.s.seed(k,"provide care")
        e=self.ev("changed","relationship",writes=((k,"care withdrawn"),))
        self.assertEqual(self.s.value_at(k,0),"provide care")
        self.assertEqual(self.s.value(k),"care withdrawn")
        self.assertEqual(self.s.history[-1].source,e.id)
    # One Hundred Years of Solitude: stable cross-generation IDs; recursive motif generalization.
    def test_15_generation_identity(self):
        a=key("name","elder");b=key("name","child");parent=key("parent","elder","child")
        self.s.seed(a,"shared name");self.s.seed(b,"shared name");self.s.seed(parent,True)
        self.ev("transfer","event",writes=((key("owner","item"),"child"),))
        self.assertEqual(self.s.value(a),self.s.value(b))
        self.assertTrue(self.s.value(parent));self.assertEqual(self.s.value(key("owner","item")),"child")
    @unittest.skip("Generic recursive cross-generational motif matching/unification is intentionally not implemented")
    def test_16_recursive_longrange_motif(self): pass
    # Old Man and the Sea: material failure and nonmaterial value remain separate.
    def test_17_material_goal_failure(self):
        self.s.open_arc("catch","a","return with resource")
        e=self.ev("loss");self.s.transition_arc("catch",ArcStatus.FAILED,e.id)
        self.assertEqual(self.s.arcs["catch"].status,ArcStatus.FAILED)
    def test_18_nonmaterial_goal(self):
        self.s.open_arc("material","a","resource");self.s.open_arc("meaning","a","show resilience")
        fail=self.ev("loss");self.s.transition_arc("material",ArcStatus.FAILED,fail.id)
        end=self.ev("demonstrated");self.s.transition_arc("meaning",ArcStatus.SATISFIED,end.id)
        self.assertEqual(self.s.arcs["material"].status,ArcStatus.FAILED)
        self.assertEqual(self.s.arcs["meaning"].status,ArcStatus.SATISFIED)
    # Waiting for Godot: bounded repetition/open-endedness; deliberate waiting.
    def test_19_deliberate_open_ending(self):
        self.s.open_arc("wait","a","arrival",repeat_limit=2)
        self.s.repeat("wait");self.s.repeat("wait")
        self.unchanged(lambda:self.s.repeat("wait"))
        e=self.ev("ending");self.s.transition_arc("wait",ArcStatus.OPEN_ENDED,e.id)
        self.assertEqual(self.s.arcs["wait"].status,ArcStatus.OPEN_ENDED)
    def test_20_intentional_stasis(self):
        self.s.open_arc("arc","a","wait")
        e=self.ev("wait","intentional_wait:arc")
        mark_wait(self.s,"arc","a",e.id,self.s.tick+2,"await reply; do not force an event")
        self.assertEqual(wait_state(self.s,"arc"),"intentional")
        self.ev("time1");self.ev("time2")
        self.assertEqual(wait_state(self.s,"arc"),"review_due")
        self.assertEqual(self.s.arcs["arc"].status,ArcStatus.SUSPENDED)
    # 80 Days: route alternatives and finite resources.
    def test_21_route_choice(self):
        self.s.choose("route","player","player",("land","sea"),"sea")
        self.assertEqual(self.s.choices["route"],("player","sea"))
        self.unchanged(lambda:self.s.choose("route","player","player",("land","sea"),"land"))
    def test_22_resource_guard(self):
        money=key("funds","player");time=key("time","player")
        self.s.seed(money,3);self.s.seed(time,5)
        self.unchanged(lambda:self.ev("expensive","route","player",guards=(Guard(money,6),),writes=((money,0),)))
        self.ev("affordable","route","player",guards=(Guard(money,3),Guard(time,5)),writes=((money,1),(time,2)))
        self.assertEqual(self.s.value(money),1);self.assertEqual(self.s.value(time),2)
    # Outer Wilds: loop and selective persistence of player evidence.
    def init_reset(self):
        k=key("state","player")
        self.s.seed(k,"start");self.s.seed(key("clock.epoch"),0)
        return k
    def test_23_reset_is_event_not_history_rewrite(self):
        k=self.init_reset();self.ev("travel","event","player",writes=((k,"away"),))
        c=ResetContract("actual","player",0,(k,))
        self.unchanged(lambda:reset_clock(self.s,c,"no","a"))
        reset_clock(self.s,c,"reset","player")
        self.assertEqual(self.s.value(k),"start");self.assertEqual(self.s.value_at(k,1),"away")
        self.assertEqual(self.s.value(key("clock.epoch")),1)
    def test_24_observer_memory_survives_reset(self):
        k=self.init_reset()
        e=self.ev("observe","event","player",writes=((k,"away"),),witnesses=("player",))
        self.s.receive(e.id,"player","memory",k)
        reset_clock(self.s,ResetContract("actual","player",0,(k,)),"reset","player")
        self.assertEqual(self.s.belief("player",k,1),("supported","away"))
        self.assertEqual(self.s.belief("a",k,1),("unknown",None))
        self.assertEqual(self.s.value(k),"start")
    # Stanley Parable: choice locus; narrator restriction does not forge player vote.
    def test_25_player_controller(self):
        self.d.establish("policy","p","narrator","narrator","sole")
        self.d.open("open","p","d1","narrator",("player",),("left","right"))
        self.unchanged(lambda:self.d.vote("forge","d1","narrator","left"))
        self.d.vote("player_vote","d1","player","right");self.d.resolve("result","d1","narrator")
        self.assertEqual(self.d.v("decision.result","d1"),"right")
    def test_26_narrator_authority(self):
        self.d.establish("policy","p","narrator","narrator","sole")
        self.d.open("open","p","d1","narrator",("player",),("left","right","yes"))
        self.unchanged(lambda:self.d.restrict("forge","d1","a","right"))
        self.d.restrict("restrict","d1","narrator","right")
        self.unchanged(lambda:self.d.vote("unavailable","d1","player","right"))
        self.d.vote("vote","d1","player","left")
        self.unchanged(lambda:self.d.restrict("late","d1","narrator","left"))
        self.d.resolve("result","d1","narrator")
        self.assertEqual(self.d.v("decision.result","d1"),"left")
if __name__=="__main__":unittest.main()

