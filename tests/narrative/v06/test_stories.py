"""Manually encoded micro-fixtures for the 15 stories discussed.
Each tests one structural mechanism, not a full adaptation or a judgement of prose.
Some sophisticated semantics are deliberately outside this reference kernel.
"""
import unittest
from narrative_core import *

def setup():
    n=Narrative()
    s=n.actual("world", {i:"actor" for i in ("a","b","c","reader","player")} |
               {i:"item" for i in ("watch","hair","letter","leaf","horse","object")},
               [Predicate("owner",("item",),"entity:actor"),
                Predicate("alive",("actor",),"bool"),
                Predicate("quality",("item",),"str"),
                Predicate("visible",("item",),"bool"),
                Predicate("priority",("actor",),"str"),
                Predicate("condition",("actor",),"str"),
                Predicate("location",("actor",),"str"),
                Predicate("attribute",("item",),"str")])
    return n,s

def event(s,id_,kind="event",actor="a",writes=(),causes=(),witnesses=(),claim=None,guards=(),description=False):
    a=Action(id_,s.id,s.revision,kind,actor,tuple(guards),tuple(writes),tuple(causes),tuple(witnesses),claim)
    return (s.describe if description else s.commit)([a])[0]

def claim(s,id_,actor,observer,k,v,tick):
    e=event(s,id_,"say",actor,witnesses=(observer,),claim=Claim(k,v,tick,s.id))
    s.receive(e.id,observer,"evidence."+id_)
    return e

class StoryMicroFixtures(unittest.TestCase):
    def test_01_fox_grapes(self):
        _,s=setup(); q=key("quality","object")
        fail=event(s,"failed_attempt")
        claim(s,"sour","a","reader",q,"sour",0)
        self.assertIs(s.value(q),UNKNOWN) # statement does not establish taste or sincere belief
        self.assertEqual(s.belief("reader",q,0),("supported","sour"))
        self.assertIn(fail.id,s.events)
    def test_02_saiweng(self):
        _,s=setup(); owner=key("owner","horse"); health=key("condition","b")
        s.seed(owner,"a");s.seed(health,"healthy")
        departure=event(s,"loss",writes=((owner,"c"),))
        returned=event(s,"return",writes=((owner,"a"),),causes=(departure.id,))
        harmed=event(s,"fall",writes=((health,"hurt"),),causes=(returned.id,))
        spared=event(s,"exempt",causes=(harmed.id,))
        self.assertEqual(s.events[spared.causes[0]].kind,"event")
        self.assertEqual(s.value_at(health,0),"healthy");self.assertEqual(s.value(health),"hurt")
    def test_03_magi(self):
        _,s=setup(); w=key("owner","watch");h=key("owner","hair")
        s.seed(w,"a");s.seed(h,"b")
        s.commit([Action("sale_a",s.id,0,"exchange","a",writes=((w,"c"),)),
                  Action("sale_b",s.id,0,"exchange","b",writes=((h,"c"),))])
        self.assertEqual(s.value(w),"c");self.assertEqual(s.value(h),"c")
        self.assertEqual(s.belief("a",h,1),("unknown",None))
        event(s,"discovery",witnesses=("a","b"))
        self.assertEqual(len(s.events),3) # mutual-knowledge reveal is a recorded event, not inferred love
    def test_04_emperor(self):
        _,s=setup(); k=key("visible","object");s.seed(k,False)
        claim(s,"court","b","reader",k,True,0)
        claim(s,"child","c","reader",k,False,0)
        self.assertIs(s.value(k),False);self.assertEqual(s.belief("reader",k,0)[0],"disputed")
    def test_05_golden_bird(self):
        _,s=setup();s.open_arc("bird","a","recover bird")
        s.open_arc("horse","a","recover horse",parent="bird")
        e=event(s,"failed_trial");s.transition_arc("horse",ArcStatus.FAILED,e.id)
        self.assertEqual(s.arcs["bird"].status,ArcStatus.SUSPENDED)
    def test_06_purloined_letter(self):
        _,s=setup();k=key("owner","letter");s.seed(k,"a")
        claim(s,"earlier","a","b",k,"a",0)
        event(s,"replacement",writes=((k,"c"),))
        self.assertEqual(s.belief("b",k,0),("supported","a"))
        self.assertEqual(s.belief("b",k,s.tick),("unknown",None))
        self.assertEqual(s.value(k),"c")
    def test_07_lady_tiger(self):
        _,s=setup();s.open_arc("door","a","learn outcome")
        e=event(s,"cut");s.transition_arc("door",ArcStatus.OPEN_ENDED,e.id)
        self.assertEqual(s.arcs["door"].status,ArcStatus.OPEN_ENDED)
        self.assertIs(s.value(key("alive","a")),UNKNOWN)
    def test_08_open_window(self):
        _,s=setup();k=key("alive","a");s.seed(k,True)
        claim(s,"invented_story","b","c",k,False,0)
        self.assertEqual(s.belief("c",k,0),("supported",False))
        e=event(s,"return",writes=((key("location","a"),"home"),),witnesses=("c",))
        self.assertIs(s.value(k),True);self.assertIn("c",e.witnesses)
    def test_09_bet(self):
        _,s=setup();k=key("priority","a");s.seed(k,"money")
        s.open_arc("wager","a","collect prize")
        learned=event(s,"learning",writes=((k,"intellectual freedom"),))
        quit_=event(s,"leave_early",causes=(learned.id,))
        s.transition_arc("wager",ArcStatus.ABANDONED,quit_.id)
        self.assertEqual(s.value_at(k,0),"money");self.assertEqual(s.value(k),"intellectual freedom")
    def test_10_last_leaf(self):
        _,s=setup();k=key("attribute","leaf")
        e=event(s,"look",writes=((k,"visible leaf shape"),),witnesses=("b",))
        proof=event(s,"reveal","say",actor="c",witnesses=("b",),claim=Claim(k,"painted leaf",e.tick,s.id))
        s.receive(proof.id,"b","later_testimony")
        digest_history=list(s.history)
        s.reframe(e.id,"b","sacrifice",("later_testimony",))
        self.assertEqual(s.history,digest_history);self.assertEqual(s.interpretations[-1].event_id,e.id)
    def test_11_story_of_an_hour(self):
        _,s=setup();k=key("alive","a");s.seed(k,True)
        claim(s,"report","c","b",k,False,0)
        grow=event(s,"freedom",writes=((key("priority","b"),"autonomy"),))
        e=event(s,"return",writes=((key("location","a"),"home"),),causes=())
        self.assertTrue(s.value(k));self.assertEqual(s.belief("b",k,0),("supported",False))
        self.assertEqual(s.value(key("priority","b")),"autonomy")
        self.assertNotIn(grow.id,e.causes) # no invented physical cause
    def test_12_blind_men(self):
        _,s=setup();k=key("attribute","object")
        claim(s,"local_a","a","reader",k,"wall-like",0)
        claim(s,"local_b","b","reader",k,"rope-like",0)
        self.assertEqual(s.belief("reader",k,0)[0],"disputed")
        self.assertIs(s.value(k),UNKNOWN) # part/whole inference not in prototype
    def test_13_monkeys_paw(self):
        n,s=setup();e1=event(s,"wish")
        e2=event(s,"misfortune") # order alone is not a verified causal link
        h1=n.fork("world","magic",WorldKind.HYPOTHESIS)
        h2=n.fork("world","coincidence",WorldKind.HYPOTHESIS)
        event(h1,"supernatural_hypothesis",description=True)
        event(h2,"ordinary_hypothesis",description=True)
        self.assertEqual(e2.causes,())
        self.assertEqual(h1.parent,h2.parent)
        self.assertEqual(len(s.events),2)
    def test_14_owl_creek(self):
        n,s=setup();k=key("location","a");s.seed(k,"bridge")
        event(s,"begin")
        inner=n.fork("world","experience",WorldKind.EXPERIENCE)
        e=event(inner,"escape",writes=((k,"river"),),description=True)
        event(inner,"home",writes=((k,"home"),),causes=(e.id,),description=True)
        self.assertEqual(inner.tick,2);self.assertEqual(inner.base_tick,1)
        self.assertEqual(s.tick,1);self.assertEqual(s.value(k),"bridge")
    def test_15_butterfly(self):
        n,s=setup();k=key("condition","a")
        dream=n.fork("world","butterfly",WorldKind.EXPERIENCE)
        waking=n.fork("world","person",WorldKind.EXPERIENCE)
        event(dream,"experience",writes=((k,"butterfly"),),description=True)
        event(waking,"experience",writes=((k,"person"),),description=True)
        self.assertIs(s.value(k),UNKNOWN)
        self.assertEqual(dream.value(k),"butterfly");self.assertEqual(waking.value(k),"person")
        self.assertFalse(s.events)
if __name__=="__main__": unittest.main()

