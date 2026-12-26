import unittest
from narrative_core import Narrative,Predicate,Action,ArcStatus,WorldKind,Invalid,UNKNOWN,key
from group_core import Groups,GROUP_PREDICATES

class GroupTests(unittest.TestCase):
    def setUp(self):
        self.n=Narrative()
        self.s=self.n.actual("world",{"a":"actor","b":"actor","c":"actor","d":"actor",
          "team":"group","guild":"group","rescue":"goal","protect":"goal","item":"item"},
          [Predicate("owner",("item",),"entity:actor|group"),*GROUP_PREDICATES])
        self.g=Groups(self.s); self.s.seed(key("owner","item"),"a")
    def unchanged(self,f,s=None):
        s=s or self.s; d=s.digest()
        with self.assertRaises(Invalid): f()
        self.assertEqual(d,s.digest())
    def host(self,id_,kind,actor="a",causes=(),scope=None,writes=()):
        s=scope or self.s
        return s.commit([Action(id_,s.id,s.revision,kind,actor,writes=tuple(writes),causes=tuple(causes))])[0]
    def team(self):
        self.g.establish("create","team","a")
        self.g.invite("invite_b","team","a","b");self.g.join("join_b","team","b")
        self.g.activate("active","team","a");self.g.propose_goal("goal","team","a","rescue")
    def willing_pair(self):
        self.team()
        for a in ("a","b"):
            self.g.acknowledge_goal("ack_"+a,"team","rescue",a,True)
            self.g.role("role_"+a,"team","rescue","a",a,"lead" if a=="a" else "support")
            self.g.accept_role("role_ack_"+a,"team","rescue",a)
    def credit_pair(self):
        self.willing_pair()
        ea=self.host("progress_a","goal_progress:team:rescue","a")
        eb=self.host("progress_b","goal_progress:team:rescue","b")
        self.g.credit("credit_a","team","rescue","a",ea.id)
        self.g.credit("credit_b","team","rescue","b",eb.id)
        return ea,eb
    def test_group_is_first_class_and_can_own_item_arc(self):
        self.g.establish("create","team","a")
        self.host("grant_item","give",writes=((key("owner","item"),"team"),))
        self.s.open_arc("collective","team","rescue people")
        self.assertEqual(self.s.arcs["collective"].owner,"team")
        self.assertEqual(self.s.value(key("owner","item")),"team")
        self.unchanged(lambda:self.host("fake_actor","give","team"))
    def test_invitation_requires_authority_and_acceptance(self):
        self.g.establish("create","team","a")
        self.unchanged(lambda:self.g.invite("fake","team","b","c"))
        self.unchanged(lambda:self.g.join("fake_join","team","b"))
        self.g.invite("invite_b","team","a","b")
        self.assertFalse(self.g.member("team","b"));self.g.join("join_b","team","b")
        self.assertTrue(self.g.member("team","b"))
    def test_minimum_members_and_suspend(self):
        self.g.establish("create","team","a")
        self.unchanged(lambda:self.g.activate("activate","team","a"))
        self.g.invite("invite","team","a","b");self.g.join("join","team","b")
        self.g.activate("active","team","a");self.g.leave("leave","team","b")
        self.assertEqual(self.g.v("status","team"),"suspended")
    def test_leadership_transfer_not_automatic(self):
        self.team()
        self.unchanged(lambda:self.g.leave("leave_leader","team","a"))
        self.unchanged(lambda:self.g.transfer_leadership("steal","team","b","b"))
        self.g.transfer_leadership("transfer","team","a","b")
        self.g.leave("leave","team","a")
        self.assertEqual(self.g.v("leader","team"),"b")
        self.assertFalse(self.g.member("team","a"))
    def test_membership_not_goal_consent(self):
        self.team();m=self.g.metrics("team","rescue")
        self.assertEqual(m["acceptance_coverage"],0)
        self.g.acknowledge_goal("a_yes","team","rescue","a",True)
        self.g.acknowledge_goal("b_no","team","rescue","b",False)
        self.assertEqual(self.g.metrics("team","rescue")["acceptance_coverage"],0.5)
        self.assertEqual(self.g.v("goal","team","rescue"),"open")
    def test_assigned_affiliation_not_consent(self):
        self.g.establish("create","guild","a",allow_assignment=True)
        self.g.assign_member("assign","guild","a","b")
        self.g.activate("active","guild","a")
        self.g.propose_goal("goal","guild","a","protect")
        self.assertEqual(self.g.v("affiliation","guild","b"),"assigned")
        self.assertEqual(self.g.metrics("guild","protect")["acceptance_coverage"],0)
    def test_voluntary_charter_rejects_imposed_membership(self):
        self.g.establish("create","team","a")
        self.unchanged(lambda:self.g.assign_member("assign","team","a","b"))
    def test_role_assignment_not_role_acceptance(self):
        self.team()
        self.g.role("role","team","rescue","a","b","support")
        self.assertEqual(self.g.metrics("team","rescue")["role_coverage"],0)
        self.unchanged(lambda:self.g.accept_role("accept","team","rescue","b"))
        self.g.acknowledge_goal("ack","team","rescue","b",True)
        self.g.accept_role("accept","team","rescue","b")
        self.assertEqual(self.g.metrics("team","rescue")["role_coverage"],0.5)
    def test_multi_membership_independent(self):
        self.team()
        self.g.establish("guild","guild","b",1)
        self.g.activate("guild_active","guild","b")
        self.g.propose_goal("guild_goal","guild","b","protect")
        self.g.acknowledge_goal("guild_ack","guild","protect","b",True)
        self.assertEqual(self.g.metrics("guild","protect")["acceptance_coverage"],1)
        self.assertEqual(self.g.metrics("team","rescue")["acceptance_coverage"],0)
    def test_goals_independent(self):
        self.team();self.g.propose_goal("second","team","a","protect")
        self.g.acknowledge_goal("ack","team","rescue","a",True)
        self.assertEqual(self.g.metrics("team","rescue")["acceptance_coverage"],0.5)
        self.assertEqual(self.g.metrics("team","protect")["acceptance_coverage"],0)
    def test_contribution_requires_actual_receipt_and_correct_actor(self):
        self.willing_pair()
        e=self.host("e","goal_progress:team:rescue","a")
        self.unchanged(lambda:self.g.credit("fake","team","rescue","b",e.id))
        self.unchanged(lambda:self.g.credit("no","team","rescue","a","missing"))
        irrelevant=self.host("other","other","a")
        self.unchanged(lambda:self.g.credit("othercredit","team","rescue","a",irrelevant.id))
        self.g.credit("credit","team","rescue","a",e.id)
        self.assertEqual(self.g.metrics("team","rescue")["contribution_coverage"],0.5)
        self.unchanged(lambda:self.g.credit("dup","team","rescue","a",e.id))
    def test_declining_does_not_credit_but_action_possible(self):
        self.team()
        self.g.acknowledge_goal("no","team","rescue","b",False)
        e=self.host("e","goal_progress:team:rescue","b")
        self.unchanged(lambda:self.g.credit("bcredit","team","rescue","b",e.id))
        self.assertIn(e.id,self.s.events)
        self.assertEqual(self.g.metrics("team","rescue")["contribution_coverage"],0)
    def test_parallel_contributions_not_joint_coordination(self):
        a,b=self.credit_pair()
        m=self.g.metrics("team","rescue")
        self.assertEqual(m["contribution_coverage"],1);self.assertEqual(m["joint_coparticipation_density"],0)
        self.unchanged(lambda:self.g.joint("joint","team","rescue","a",(a.id,b.id)))
        self.host("proof","group_joint:team:rescue",causes=(a.id,b.id))
        self.g.joint("joint","team","rescue","a",(a.id,b.id))
        self.assertEqual(self.g.metrics("team","rescue")["joint_coparticipation_density"],1)
        self.unchanged(lambda:self.g.joint("again","team","rescue","a",(a.id,b.id)))
    def test_leave_rejoin_does_not_recycle_consent_or_credit(self):
        a,b=self.credit_pair()
        old_tick=self.s.tick
        self.g.leave("leave","team","b")
        self.assertEqual(self.s.value_at(self.g.k("member","team","b"),old_tick),True)
        self.g.invite("reinvite","team","a","b");self.g.join("rejoin","team","b")
        self.g.activate("reactivate","team","a")
        self.g.acknowledge_goal("reack","team","rescue","b",True)
        self.unchanged(lambda:self.g.credit("old","team","rescue","b",b.id))
        new=self.host("fresh","goal_progress:team:rescue","b")
        self.g.credit("new","team","rescue","b",new.id)
        self.assertEqual(self.g.metrics("team","rescue")["contribution_coverage"],1)
    def test_withdrawal_revokes_active_coverage_not_past_events(self):
        a,b=self.credit_pair()
        self.host("proof","group_joint:team:rescue",causes=(a.id,b.id))
        self.g.joint("joint","team","rescue","a",(a.id,b.id))
        self.g.acknowledge_goal("withdraw","team","rescue","b",False)
        m=self.g.metrics("team","rescue")
        self.assertEqual(m["contribution_coverage"],0.5);self.assertEqual(m["joint_coparticipation_density"],0)
        self.assertIn(b.id,self.s.events)
    def test_goal_completion_separate_from_group_completion(self):
        self.team()
        e=self.host("wrong","event")
        self.unchanged(lambda:self.g.finish_goal("bad","team","rescue","a",e.id))
        actual=self.host("success","goal_satisfied:team:rescue")
        self.g.finish_goal("finish","team","rescue","a",actual.id)
        self.assertEqual(self.g.v("status","team"),"active")
        self.assertEqual(self.g.v("goal","team","rescue"),"satisfied")
    def test_dissolution_retains_history_and_no_resurrection(self):
        self.team();old_tick=self.s.tick
        self.g.dissolve("dissolve","team","a")
        self.assertEqual(self.g.v("status","team"),"dissolved")
        self.assertEqual(self.g.v("goal","team","rescue"),"abandoned")
        self.assertEqual(self.s.value_at(self.g.k("member","team","b"),old_tick),True)
        self.assertIsNone(self.g.metrics("team","rescue")["acceptance_coverage"])
        self.unchanged(lambda:self.g.activate("activate","team","a"))
    def test_group_branch_isolation(self):
        self.team();before=self.s.digest()
        child=self.n.fork("world","sim",WorldKind.SIMULATION);gc=Groups(child)
        gc.acknowledge_goal("ack","team","rescue","b",True)
        self.assertEqual(before,self.s.digest())
        self.assertEqual(gc.metrics("team","rescue")["acceptance_coverage"],0.5)
    def test_fork_does_not_inherit_unresolvable_credit_receipts(self):
        ea,eb=self.credit_pair()
        self.host("proof","group_joint:team:rescue",causes=(ea.id,eb.id))
        self.g.joint("joint","team","rescue","a",(ea.id,eb.id))
        before=self.s.digest()
        sim=self.n.fork("world","branch",WorldKind.SIMULATION);g=Groups(sim)
        self.assertEqual(g.metrics("team","rescue")["acceptance_coverage"],1)
        self.assertEqual(g.metrics("team","rescue")["contribution_coverage"],0)
        self.assertEqual(g.metrics("team","rescue")["joint_coparticipation_density"],0)
        fresh=self.host("branch_progress","goal_progress:team:rescue","a",scope=sim)
        g.credit("branch_credit","team","rescue","a",fresh.id)
        self.assertEqual(g.metrics("team","rescue")["contribution_coverage"],0.5)
        self.assertEqual(before,self.s.digest())
    def test_micro_ensemble_six_member_no_forced_unanimity(self):
        n=Narrative(); members=tuple(f"m{i}" for i in range(6))
        s=n.actual("ensemble",{**{m:"actor" for m in members},"group":"group","world_goal":"goal"},
            GROUP_PREDICATES);g=Groups(s)
        g.establish("create","group","m0")
        for m in members[1:]:
            g.invite("invite_"+m,"group","m0",m);g.join("join_"+m,"group",m)
        g.activate("active","group","m0")
        g.propose_goal("goal","group","m0","world_goal")
        for m in members[:-1]:g.acknowledge_goal("ack_"+m,"group","world_goal",m,True)
        m0=g.metrics("group","world_goal")
        self.assertEqual(len(m0["members"]),6);self.assertAlmostEqual(m0["acceptance_coverage"],5/6)
        self.assertEqual(m0["contribution_coverage"],0)
        g.acknowledge_goal("rejoin_goal","group","world_goal",members[-1],True)
        receipts=[]
        for m in members:
            g.role("role_"+m,"group","world_goal","m0",m,"role_"+m)
            g.accept_role("accept_"+m,"group","world_goal",m)
            e=self.host("progress_"+m,"goal_progress:group:world_goal",m,scope=s)
            g.credit("credit_"+m,"group","world_goal",m,e.id);receipts.append(e.id)
        self.assertEqual(g.metrics("group","world_goal")["contribution_coverage"],1)
        self.assertEqual(g.metrics("group","world_goal")["joint_coparticipation_density"],0)
        self.host("joint_receipt","group_joint:group:world_goal","m0",tuple(receipts),scope=s)
        g.joint("joint","group","world_goal","m0",tuple(receipts))
        self.assertEqual(g.metrics("group","world_goal")["joint_coparticipation_density"],1)
if __name__=="__main__":unittest.main()

