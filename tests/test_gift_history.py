"""Diagnostic fixtures, never reader samples."""
import json
import unittest

from worldstage.contracts.mechanic import MechanicSpec
from worldstage.narrative.loss_choices import edition
from worldstage.world.db import connect, init_db
from worldstage.world.events import Change, EventSpec, MemorySpec, apply_event
from worldstage.world.mechanics.gifts import build_gift_world, known_gifts, meaning
from worldstage.world.mechanics.jade import Jade, PACK, DUE
from worldstage.world.mechanics.loss_choice import LossChoice, choose
from worldstage.world.seed import build_world
from worldstage.world.state import audit

NOW = DUE * 1440


class Gifts(unittest.TestCase):
    def setUp(self):
        self.c = self.world(True)

    def world(self, gifts):
        c = connect()
        self.addCleanup(c.close)
        init_db(c, 41)
        if gifts:
            build_gift_world(c, 41)
        else:
            build_world(c, 41, "jianghu_drama_v1")
        return c

    def test_both_titles_restored_without_changing_regular_content(self):
        plain = self.world(False)
        objects = lambda c: [tuple(r) for r in c.execute("SELECT * FROM objects ORDER BY id")]
        self.assertEqual(objects(self.c), objects(plain))
        self.assertEqual([], list(known_gifts(plain, "jun", 10, 0)))
        self.assertEqual([], audit(self.c))
        self.assertEqual(meaning(self.c, "ming", "wallet_ming", 10, 0)["donor"], "jun")
        self.assertEqual(meaning(self.c, "jun", "watch_jun", 10, 0)["donor"], "ming")
        self.assertIsNone(meaning(self.c, "jun", "wallet_ming", 10, 0))
        self.assertEqual([], list(known_gifts(self.c, "hao", 10, 0)))

    def test_no_access_before_gift_or_after_loss_cutoff(self):
        self.assertIsNone(meaning(self.c, "jun", "watch_jun", 10, -1))
        self.assertIsNone(meaning(self.c, "jun", "watch_jun", 2, NOW))

    def test_hearsay_wrong_reference_no_memory_and_no_transfer(self):
        for kind in ("told_by", "wrong", "absent", "no title", "no possession", "uncertain"):
            with self.subTest(kind=kind):
                c = self.world(False)
                changes = [Change("object", "wallet_ming", key, value="jun")
                           for key, excluded in [("owner_person_id", "no possession"), ("rightful_owner_id", "no title")]
                           if kind != excluded]
                memory = MemorySpec("jun", "gift", 0.3 if kind == "uncertain" else 1.0,
                                    source_type="told_by" if kind == "told_by" else "direct_observation",
                                    source_id="hao" if kind == "told_by" else None,
                                    about_self=kind != "wrong", about_event_id=1)
                apply_event(c, EventSpec(0, "backstory", "rule", participants=[("ming","donor"),("jun","recipient")],
                    truth=dict(kind="gift", actor="ming", target="jun", object="wallet_ming", text="gift"),
                    changes=changes, memories=[] if kind=="absent" else [memory]))
                self.assertIsNone(meaning(c, "jun", "wallet_ming", 10, 1))

    def test_absent_or_masked_gift_restores_exact_distribution(self):
        c = dict(salience=.76, pressure=.4, security=.8, family=.8, planned=False, price=15000,
                 credit=12000, down=3000, available=5000, value=15000)
        for price in (15000, None):
            c["price"] = price
            for adjustment in (-.4, .4):
                d = dict(c, gift={"adjustment": adjustment}, use_gift=True)
                self.assertEqual(choose(c,.4), choose(d,.4,mask_gift=True))
                self.assertEqual(choose(c,.4), choose(dict(d,gift=None),.4))
                a, b = choose(c,.4)[1], choose(d,.4)[1]
                self.assertEqual(a.keys(), b.keys())
                action = "offer" if price else "seek"
                self.assertEqual(b[action] > a[action], adjustment > 0)

    def test_only_own_feelings_count(self):
        def read():
            return meaning(self.c, "jun", "watch_jun", 10, NOW)
        before = read()
        apply_event(self.c, EventSpec(1, "fixture", "rule", changes=[
            Change("relationship","ming:jun","affection",delta=.1)]))
        self.assertEqual(before, read())
        apply_event(self.c, EventSpec(2, "fixture", "rule", changes=[
            Change("relationship","jun:ming","affection",delta=.1)]))
        self.assertAlmostEqual(read()["adjustment"] - before["adjustment"], before["fairness"]*.05)

    def test_decision_and_opening_have_sources(self):
        j = Jade(PACK.mechanics[0])
        j.on_dawn(self.c,0)
        j.on_dawn(self.c,DUE)
        m = LossChoice(MechanicSpec("loss_choice_v1", "character", params={"gift":"use"}))
        eid = m.before_decision(self.c,"jun",NOW)
        t = json.loads(self.c.execute("SELECT truth FROM events WHERE event_id=?",(eid,)).fetchone()[0])
        self.assertEqual(t["context"]["gift"]["event"], 2)
        self.assertEqual(choose(t["context"],t["draw"],mask_gift=True)[0],t["without_gift"]["selected"])
        op = edition(self.c)[0]["opening"]
        self.assertEqual([r["sources"] for r in op[:2]], [[2],[3]])
        self.assertTrue(all(x["sources"] for x in op))
        self.assertNotIn("拒絕了",str(op))
        self.assertNotIn("答應了",str(op))
        self.assertEqual(audit(self.c), [])
