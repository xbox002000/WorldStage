"""Synthetic fixtures test permissions and dispatch, not reader outcomes."""
import unittest
from unittest.mock import patch

from worldstage.agent.volition import VolitionDecider
from worldstage.contracts.mechanic import MechanicSpec
from worldstage.world.db import connect, init_db
from worldstage.world.domains.factions import _idx
from worldstage.world.events import Change, EventSpec, MemorySpec, apply_event
from worldstage.world.intent import Intent
from worldstage.world.mechanics.gifts import build_gift_world
from worldstage.world.mechanics.jade import Jade, PACK, DUE
from worldstage.world.mechanics.joint_loss import JointLoss, menu, pick
from worldstage.world.mechanics.loss_choice import context
from worldstage.world.simulation import Simulation
from worldstage.world.state import audit

NOW = 1440 * DUE
OBJ = "watch_jun"


class Joint(unittest.TestCase):
    def setUp(self):
        self.c = c = connect()
        self.addCleanup(c.close)
        init_db(c, 41)
        build_gift_world(c, 41)
        j = Jade(PACK.mechanics[0])
        j.on_dawn(c,0)
        j.on_dawn(c,DUE)
        self.m = JointLoss(MechanicSpec("joint_loss_v1","character",params={"mode":"joint"}))
        self.d = VolitionDecider(41)
        self.actions = [(0.2,None),(0.4,Intent("jun","steal",OBJ)),(0.5,Intent("jun","steal","wallet_ming"))]

    def tearDown(self):
        self.assertEqual(audit(self.c), [])

    def options(self, when=NOW):
        self.ctx = context(self.c,"jun",when,joint=True)
        rows = menu(self.c,"jun",when,self.ctx,self.actions)
        return {("idle" if not it else it.target if it.action=="steal" else it.action):(a,b) for it,a,b in rows}

    def previous(self, outcome, remembered=True):
        c = context(self.c,"jun",NOW,joint=True)
        return apply_event(self.c,EventSpec(NOW,"loss_decision","decision",
            truth=dict(actor="jun",target="ming",object=OBJ,loss=c["loss"],context=c,outcome=outcome),
            memories=[MemorySpec("jun",outcome,1.0)] if remembered else []))

    def test_menu_keeps_daily_and_only_adjusts_same_item(self):
        opts = self.options()
        self.assertEqual(opts["idle"],(.2,.2))
        self.assertEqual(opts["wallet_ming"],(.5,.5))
        self.assertNotEqual(*opts[OBJ])
        self.assertTrue({"defer","offer","abandon"} <= opts.keys())
        self.assertIsNone(context(self.c,"hao",NOW,joint=True))

    def test_giving_up_is_not_a_timer(self):
        eid = self.previous("abandon")
        opts = self.options(NOW+5000)
        self.assertEqual(set(opts),{"idle","wallet_ming"})
        self.assertEqual(self.ctx["prior"]["event"],eid)
        self.assertIsNone(self.ctx["improved_by"])

    def test_reopen_only_affordable_route_with_dated_evidence(self):
        self.previous("abandon")
        eid = apply_event(self.c,EventSpec(NOW+5,"work","rule",changes=[Change("person","jun","money_cents",delta=4000)]))
        opts = self.options(NOW+1600)
        self.assertIn("offer",opts)
        self.assertNotIn(OBJ,opts)
        self.assertEqual(self.ctx["improved_by"],eid)

    def test_rejection_no_identical_bid(self):
        eid = self.previous("refused")
        self.assertNotIn("offer",self.options(NOW+3000))
        self.assertEqual(self.ctx["refused"]["event"],eid)

    def test_unknown_refusal_has_no_effect(self):
        self.previous("refused",False)
        self.assertIn("offer", self.options(NOW+1))
        self.assertIsNone(self.ctx["refused"])

    def test_separation_and_planning(self):
        apply_event(self.c,EventSpec(NOW,"move","rule",changes=[Change("person","ming","location_id",value="inn")]))
        opts = self.options()
        self.assertIn("seek",opts)
        self.assertNotIn("offer",opts)
        self.assertNotIn(OBJ,opts)

    def test_only_live_remembered_word(self):
        normal = self.options()[OBJ]
        vote = _idx(self.c,"ming")
        apply_event(self.c,EventSpec(NOW,"campaign","rule",truth=dict(actor="ming",target="jun",endorsed=True),
            memories=[MemorySpec("jun","應允",1.0)],changes=[Change("var","vote.jun","value",delta=vote)]))
        self.assertLess(self.options()[OBJ][0],normal[0])
        apply_event(self.c,EventSpec(NOW,"fixture","rule",changes=[Change("var","vote.jun","value",delta=-vote)]))
        self.assertEqual(self.options()[OBJ],normal)

    def test_actual_steal_uses_kernel_changes_possession_only(self):
        sim = Simulation(self.c,self.d,self.d,set(),mechanics=[self.m])
        with patch.object(self.d,"scored",return_value=[(0,None),(10,Intent("jun","steal",OBJ))]):
            sim._decide("jun",NOW)
        row = self.c.execute("SELECT owner_person_id,rightful_owner_id FROM objects WHERE id=?",(OBJ,)).fetchone()
        self.assertEqual(tuple(row),("jun","ming"))
        self.assertIsNotNone(self.c.execute("SELECT 1 FROM events WHERE type='steal' AND json_extract(truth,'$.influences.loss_choice.loss') IS NOT NULL").fetchone())

    def test_no_obligation_to_act(self):
        with patch.object(self.d,"scored",return_value=[(20,None)]):
            self.assertEqual(self.m.contest(self.c,"jun",NOW,self.d),(None,None))
        self.assertEqual(pick([1,1],.1,.35)[0],0)

    def test_witness_does_not_guess_again_or_recover_from_unrelated_accusation(self):
        from worldstage.world.items import missing_items
        sim = Simulation(self.c,self.d,self.d,set(),mechanics=[self.m])
        with patch("worldstage.world.rules.OWNER_NOTICES_THEFT", 2.0):
            sim._apply(Intent("jun","steal",OBJ),NOW,"decision")
        self.assertNotIn(OBJ,[x["id"] for x in missing_items(self.c,"ming")])
        for obj in (None,OBJ):
            eid=apply_event(self.c,EventSpec(NOW,"accuse","rule",
                truth=dict(actor="ming",target="tao",object=obj,outcome="caught")))
            sim._after(eid)
            self.assertTrue(self.c.execute("SELECT 1 FROM goals WHERE person_id='ming' AND object=? AND kind='recover' AND status='active'",(OBJ,)).fetchone())
