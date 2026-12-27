"""Reader guard tests, using artificial events; never count them as samples."""
import unittest
from unittest.mock import patch
from worldstage.contracts.mechanic import MechanicSpec
from worldstage.narrative.loss_choices import edition
from worldstage.world.db import connect, init_db
from worldstage.world.events import Change, EventSpec, apply_event
from worldstage.world.mechanics.base import record_pack
from worldstage.world.mechanics.jade import PACK, Jade, DUE
from worldstage.world.mechanics.loss_choice import LossChoice
from worldstage.world.seed import build_world

NOW=DUE*1440
class LossStoryTests(unittest.TestCase):
    def setUp(self):
        c=self.c=connect();self.addCleanup(c.close)
        init_db(c,41);build_world(c,41,"jianghu_drama_v1")
        record_pack(c,PACK,0)
        j=Jade(PACK.mechanics[0]);j.on_dawn(c,0);j.on_dawn(c,DUE)
        here=c.execute("SELECT location_id FROM people WHERE id='ming'").fetchone()[0]
        cash=c.execute("SELECT money_cents FROM people WHERE id='jun'").fetchone()[0]
        apply_event(c,EventSpec(NOW,"fixture","rule",changes=[
            Change("person","jun","location_id",value=here),
            Change("person","jun","money_cents",delta=2000-cash)]))
        self.m=LossChoice(MechanicSpec("loss_choice_v1","character"))

    def test_no_decisions_no_story(self):
        self.assertEqual(edition(self.c),[])

    def test_actual_renewed_debt_names_the_consequence(self):
        with patch("worldstage.world.mechanics.loss_choice.choose",return_value=("offer",{"offer":1.0})),patch("worldstage.world.mechanics.loss_choice._sale",return_value=(True,1.0,0.0)):
            eid=self.m.before_decision(self.c,"jun",NOW)
        out=edition(self.c)[0]["paragraphs"]
        self.assertIn("15000",str(out));self.assertIn("又欠",str(out))
        self.assertTrue(any(eid in p["sources"] for p in out))

    def test_refusal_does_not_claim_purchase(self):
        with patch("worldstage.world.mechanics.loss_choice.choose",return_value=("offer",{"offer":1.0})),patch("worldstage.world.mechanics.loss_choice._sale",return_value=(False,0.0,0.9)):
            self.m.before_decision(self.c,"jun",NOW)
        text=str(edition(self.c))
        self.assertIn("拒絕",text);self.assertNotIn("重新屬於",text)

    def test_abandon_is_not_missing_action(self):
        with patch("worldstage.world.mechanics.loss_choice.choose",return_value=("abandon",{"abandon":1.0})):
            self.m.before_decision(self.c,"jun",NOW)
        text=str(edition(self.c));self.assertIn("不再追求",text);self.assertNotIn("沒有放棄",text)
