"""Isolated rule branches. These artificial ballots are never story samples."""
import unittest

from worldstage.narrative.jade import edition
from worldstage.world.attention import var
from worldstage.world.db import connect, init_db
from worldstage.world.domains.factions import Factions, _idx, members
from worldstage.world.events import Change, EventSpec, apply_event
from worldstage.world.intent import Intent, validate
from worldstage.world.mechanics import mechanics_of
from worldstage.world.mechanics.base import record_pack
from worldstage.world.mechanics import jade as j
from worldstage.world.seed import build_world
from worldstage.world.state import WorldError, audit
from worldstage.world.succession import _resolve_council

NOW = 1440 * j.DUE


class JadeTests(unittest.TestCase):
    def setUp(self):
        self.c = c = connect()
        self.addCleanup(c.close)
        init_db(c, 701)
        build_world(c, 701, "jianghu_drama_v1")
        self.assertEqual(mechanics_of(c), [])
        record_pack(c, j.PACK, 0)
        self.m, = mechanics_of(c)
        self.m.on_dawn(c, 0)

    def tearDown(self):
        self.assertEqual(audit(self.c), [])

    def ballot(self, supporter="jun", both=True):
        cands = ["jun", "ming"] if both else ["jun"]
        self.change([Change("seat", j.SEAT, "status", value="vacant"),
                     Change("seat", j.SEAT, "decide_by", delta=j.DUE - 10)] +
                    [Change("var", "cand." + p, "value", delta=1) for p in cands] +
                    [Change("var", "vote." + p, "value", delta=_idx(self.c, supporter))
                     for p in members(self.c, "qingyun") if p not in cands])
        apply_event(self.c, _resolve_council(self.c, self.seat(), cands, members(self.c, "qingyun"), NOW-1, j.DUE-1))

    def seat(self):
        return self.c.execute("SELECT * FROM seats WHERE seat_id=?", (j.SEAT,)).fetchone()

    def vote(self):
        result = Factions()._succession(self.c, self.seat(), j.DUE, NOW)
        eid = apply_event(self.c, result)
        self.m.after_event(self.c, eid)
        self.m.after_event(self.c, eid)
        return result.truth

    def change(self, changes, kind="fixture"):
        return apply_event(self.c, EventSpec(1, kind, "rule", changes=changes))

    def act(self, what, now=NOW):
        j._decide(self.c, now, Intent("jun", what, "ming"), {})

    def test_no_seizure_before_deadline(self):
        self.m.on_dawn(self.c, j.DUE - 1)
        self.assertEqual(j._balance(self.c), 15000)
        self.assertEqual(j._jade(self.c)["status"], "pledged")
        with self.assertRaises(WorldError):
            validate(self.c, Intent("jun", "drop", j.JADE))
        self.assertFalse(var(self.c, "cand.jun"))
        self.assertEqual(j._event(self.c, "jade_choice")[0], None)

    def test_withdrawal_changes_actual_roll_and_vote(self):
        self.ballot()
        self.act("withdraw")
        with self.assertRaises(WorldError):
            self.act("stand")
        v = self.vote()
        self.assertNotIn("jun", v["candidates"])
        self.assertEqual(v["votes"]["jun"], "ming")
        self.assertEqual(j._jade(self.c)["owner_person_id"], "jun")
        self.assertEqual(j._balance(self.c), 0)
        self.assertIsNone(j._event(self.c, "jade_settled")[0])

    def test_stand_can_lose_title_and_jade(self):
        self.ballot("ming")
        self.act("stand")
        self.assertEqual(self.vote()["winner"], "ming")
        self.assertEqual(j._jade(self.c)["rightful_owner_id"], "ming")
        self.assertEqual(j._jade(self.c)["owner_person_id"], "ming")
        self.assertEqual(j._balance(self.c), 0)

    def test_win_only_pays_remaining_balance_once(self):
        self.change([Change("relationship", j.PAIR, "debt_cents", delta=-3000)])
        self.ballot()
        self.act("stand")
        def money():
            return self.c.execute("SELECT money_cents FROM people WHERE id='ming'").fetchone()[0]
        before = money()
        self.assertEqual(self.vote()["winner"], "jun")
        self.assertEqual(money() - before, 12000)
        self.assertEqual(j._jade(self.c)["owner_person_id"], "jun")
        self.assertEqual(j._balance(self.c), 0)

    def test_no_convenient_extension(self):
        self.m.on_dawn(self.c, j.DUE)
        self.assertEqual(j._jade(self.c)["rightful_owner_id"], "ming")
        self.assertIsNone(j._event(self.c, "jade_choice")[0])

    def test_early_payment_releases_jade(self):
        eid = self.change([Change("relationship", j.PAIR, "debt_cents", delta=-15000)], "repay")
        self.m.after_event(self.c, eid)
        self.m.on_dawn(self.c, j.DUE)
        self.assertEqual(j._jade(self.c)["owner_person_id"], "jun")

    def test_one_candidate_cannot_sell_a_vote(self):
        self.ballot(both=False)
        with self.assertRaises(WorldError):
            self.act("withdraw")
        self.m.on_dawn(self.c, j.DUE)
        self.assertIsNone(j._event(self.c, "jade_choice")[0])
        self.assertEqual(self.vote()["winner"], "jun")

    def test_wrong_actor_time_or_action(self):
        self.ballot()
        with self.assertRaises(WorldError):
            self.act("withdraw", NOW - 1)
        with self.assertRaises(WorldError):
            j._decide(self.c, NOW, Intent("ming", "withdraw", "jun"), {})
        with self.assertRaises(WorldError):
            self.act("win")

    def test_no_vote_no_fabricated_ending(self):
        self.assertEqual(edition(self.c, [])[2], [])
