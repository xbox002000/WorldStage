"""Rule and guard fixtures; these forced choices are not story outcomes."""
import json
import unittest
from unittest.mock import patch
from worldstage.contracts.mechanic import MechanicSpec
from worldstage.world.db import connect, init_db
from worldstage.world.events import EventSpec, Change, apply_event
from worldstage.world.mechanics.base import record_pack
from worldstage.world.mechanics.jade import PACK, Jade, DUE
from worldstage.world.mechanics.loss_choice import LossChoice, choose, context
from worldstage.world.seed import build_world
from worldstage.world.state import audit

NOW=DUE*1440
class LossChoiceTests(unittest.TestCase):
    def setUp(self):
        self.c=c=connect()
        self.addCleanup(c.close)
        init_db(c,41);build_world(c,41,"jianghu_drama_v1")
        record_pack(c,PACK,0)
        self.j=Jade(PACK.mechanics[0]);self.j.on_dawn(c,0)
        self.m=LossChoice(MechanicSpec("loss_choice_v1","character"))

    def settle(self):
        self.j.on_dawn(self.c,DUE)
        return context(self.c,"jun",NOW)

    def test_unknown_and_no_loss(self):
        self.assertIsNone(context(self.c,"jun",NOW-1))
        self.settle()
        self.assertIsNone(context(self.c,"ming",NOW))
        self.assertIsNone(context(self.c,"hao",NOW))

    def test_known_source_and_ablation(self):
        d=self.settle()
        self.assertIsNotNone(d["memory"]);self.assertIsNotNone(d["contract"])
        _,p=choose(d,0.5);_,q=choose(d,0.5,True)
        self.assertEqual(p.keys(),q.keys());self.assertGreater(p["offer" if "offer" in p else "seek"],q["offer" if "offer" in q else "seek"])
        self.assertGreater(q["abandon"],p["abandon"])

    def separate(self):
        c=self.c
        here=c.execute("SELECT location_id FROM people WHERE id='ming'").fetchone()[0]
        other=c.execute("SELECT id FROM locations WHERE id<>? LIMIT 1",(here,)).fetchone()[0]
        apply_event(c,EventSpec(NOW,"fixture","rule",changes=[Change("person","jun","location_id",value=other)]))

    def test_no_offer_without_present_owner(self):
        self.settle();self.separate();d=context(self.c,"jun",NOW)
        self.assertIsNone(d["price"])
        self.assertNotIn("offer",choose(d,0.5)[1])

    def test_abandon_is_not_repeated(self):
        self.settle()
        with patch("worldstage.world.mechanics.loss_choice.choose",return_value=("abandon",{"abandon":1.0})):
            eid=self.m.before_decision(self.c,"jun",NOW)
        self.assertTrue(eid);self.assertIsNone(context(self.c,"jun",NOW+1440))
        self.assertEqual(audit(self.c),[])

    def test_same_day_not_repeated(self):
        self.settle();self.separate()
        with patch("worldstage.world.mechanics.loss_choice.choose",return_value=("seek",{"seek":1.0})):
            self.m.before_decision(self.c,"jun",NOW)
        self.assertIsNone(context(self.c,"jun",NOW+20))
        # A declared desire is not repeated when the owner is absent.
        self.assertIsNone(context(self.c,"jun",NOW+1440))

    def afford(self):
        self.settle()
        c=self.c
        here=c.execute("SELECT location_id FROM people WHERE id='ming'").fetchone()[0]
        apply_event(c,EventSpec(NOW,"fixture","rule",changes=[
          Change("person","jun","location_id",value=here),
          Change("person","jun","money_cents",delta=20000)]))
        return context(c,"jun",NOW)

    def test_purchase_changes_cash_and_ownership_only_with_consent(self):
        d=self.afford();self.assertIsNotNone(d["price"])
        def balances():
            return dict(self.c.execute("SELECT id,money_cents FROM people WHERE id IN ('jun','ming')"))
        before=balances()
        with patch("worldstage.world.mechanics.loss_choice.choose",return_value=("offer",{"offer":1.0})),patch("worldstage.world.mechanics.loss_choice._sale",return_value=(True,1.0,0.0)):
            self.m.before_decision(self.c,"jun",NOW)
        after=balances()
        self.assertEqual(before["jun"]-after["jun"],d["down"])
        self.assertEqual(after["ming"]-before["ming"],d["down"])
        self.assertEqual(self.c.execute("SELECT owner_person_id,rightful_owner_id FROM objects WHERE id='watch_jun'").fetchone()[:],("jun","jun"))
        self.assertEqual(audit(self.c),[])

    def test_credit_purchase_has_real_debt_and_no_reverse_loss(self):
        self.settle()
        c=self.c
        here=c.execute("SELECT location_id FROM people WHERE id='ming'").fetchone()[0]
        cash=c.execute("SELECT money_cents FROM people WHERE id='jun'").fetchone()[0]
        apply_event(c,EventSpec(NOW,"fixture","rule",changes=[
          Change("person","jun","location_id",value=here),Change("person","jun","money_cents",delta=2000-cash)]))
        d=context(c,"jun",NOW);self.assertEqual(d["credit"],d["value"])
        with patch("worldstage.world.mechanics.loss_choice.choose",return_value=("offer",{"offer":1.0})),patch("worldstage.world.mechanics.loss_choice._sale",return_value=(True,1.0,0.0)):
            self.m.before_decision(c,"jun",NOW)
        self.assertEqual(c.execute("SELECT debt_cents FROM relationships WHERE actor_id='jun' AND target_id='ming'").fetchone()[0],d["value"])
        self.assertIsNone(context(c,"ming",NOW+1440))  # voluntary sale is not coerced loss
        self.assertEqual(audit(c),[])

    def test_credit_is_a_competing_cost_not_free_recovery(self):
        d=self.afford()
        full={**d,"down":d["price"],"credit":0,"available":d["price"]+2000}
        credit={**d,"down":0,"credit":d["price"],"available":2000}
        _,p=choose(full,0.5);_,q=choose(credit,0.5)
        self.assertGreater(p["offer"],q["offer"])
        self.assertGreater(q["abandon"],p["abandon"])

    def test_refusal_cooldown_and_materially_improved_offer(self):
        d=self.afford()
        with patch("worldstage.world.mechanics.loss_choice.choose",return_value=("offer",{"offer":1.0})),patch("worldstage.world.mechanics.loss_choice._sale",return_value=(False,0.0,0.9)):
            self.m.before_decision(self.c,"jun",NOW)
        self.assertIsNone(context(self.c,"jun",NOW+1440))
        self.assertIsNotNone(context(self.c,"jun",NOW+2880))

    def test_refusal_does_not_transfer_money_or_item(self):
        d=self.afford()
        with patch("worldstage.world.mechanics.loss_choice.choose",return_value=("offer",{"offer":1.0})),patch("worldstage.world.mechanics.loss_choice._sale",return_value=(False,0.0,0.9)):
            eid=self.m.before_decision(self.c,"jun",NOW)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM event_deltas WHERE event_id=?",(eid,)).fetchone()[0],0)
        self.assertEqual(self.c.execute("SELECT rightful_owner_id FROM objects WHERE id='watch_jun'").fetchone()[0],"ming")
        self.assertEqual(audit(self.c),[])
