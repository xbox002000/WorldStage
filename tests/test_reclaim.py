"""Synthetic selections test each legal branch, not its observed frequency."""
import unittest
from unittest.mock import patch

from worldstage.agent.volition import VolitionDecider
from worldstage.contracts.mechanic import MechanicSpec
from worldstage.world.db import connect, init_db
from worldstage.world.events import Change, EventSpec, apply_event
from worldstage.world.goals import find
from worldstage.world.intent import Intent
from worldstage.world.mechanics.gifts import build_gift_world
from worldstage.world.mechanics.reclaim import Reclaim, opening, scores
from worldstage.world.simulation import Simulation
from worldstage.world.state import audit


def fixture(test, choices, noticed=True, obj="diary_ning", thief="mei"):
    c=connect()
    test.addCleanup(c.close)
    init_db(c,41)
    build_gift_world(c,41)
    m=Reclaim(MechanicSpec("reclaim_v1","character"))
    decider=VolitionDecider(41)
    sim=Simulation(c,decider,decider,set(),mechanics=[m])
    indices=[index for i in choices for index in (i,i)]
    with patch("worldstage.world.rules.OWNER_NOTICES_THEFT",2 if noticed else 0), \
            patch("worldstage.world.mechanics.reclaim.pick",side_effect=[(i,[]) for i in indices]):
        eid=sim._apply(Intent(thief,"steal",obj),1,"decision")
    test.assertIsNotNone(eid)
    test.assertEqual(audit(c),[])
    return c,m,eid


class ReclaimTests(unittest.TestCase):
    def test_public_does_not_force_restitution_or_confession(self):
        c,m,i=fixture(self,[3,1])
        self.assertEqual([r["choice"] for r in m.encounters],["public","refuse"])
        charge=m.encounters[1]["parent"]
        self.assertFalse(c.execute("SELECT 1 FROM memories WHERE event_id=? AND source_type='told_by'",(charge,)).fetchone())
        self.assertFalse(c.execute("SELECT 1 FROM event_deltas WHERE event_id=? AND entity_type='object'",(charge,)).fetchone())
        self.assertEqual(c.execute("SELECT owner_person_id FROM objects WHERE id='diary_ning'").fetchone()[0],"mei")
        self.assertEqual(find(c,"ning","recover","mei","diary_ning")["setbacks"],1)

    def test_no_witness_no_opening(self):
        c,m,i=fixture(self,[],False)
        self.assertFalse(m.encounters)
        self.assertIsNone(opening(c,i,1))

    def test_wait_requires_no_response(self):
        c,m,i=fixture(self,[2])
        self.assertEqual([r["choice"] for r in m.encounters],["wait"])
        self.assertFalse(c.execute("SELECT 1 FROM events WHERE json_extract(truth,'$.reclaim') IS NOT NULL").fetchone())
        apply_event(c,EventSpec(1,"move","rule",changes=[Change("person","mei","location_id",value="market")]))
        self.assertIsNone(opening(c,i,1))

    def test_silence_is_not_a_spoken_answer(self):
        c,m,i=fixture(self,[0,3])
        self.assertEqual([r["choice"] for r in m.encounters],["demand","silent"])
        self.assertEqual(c.execute("SELECT count(*) FROM events WHERE json_extract(truth,'$.reclaim') IS NOT NULL").fetchone()[0],1)

    def test_negotiating_does_not_transfer_title(self):
        c,m,i=fixture(self,[1,2])
        self.assertEqual([r["choice"] for r in m.encounters],["negotiate","bargain"])
        self.assertEqual(tuple(c.execute("SELECT owner_person_id,rightful_owner_id FROM objects WHERE id='diary_ning'").fetchone()),("mei","ning"))
        self.assertEqual(find(c,"ning","recover","mei","diary_ning")["setbacks"],1)

    def test_return_uses_existing_give_and_completes_goal(self):
        c,m,i=fixture(self,[0,0])
        self.assertIsNone(find(c,"ning","recover","mei","diary_ning"))
        self.assertIsNone(opening(c,i,1))
        self.assertEqual(tuple(c.execute("SELECT owner_person_id,rightful_owner_id FROM objects WHERE id='diary_ning'").fetchone()),("ning","ning"))
        reply=m.encounters[1]
        self.assertEqual(c.execute("SELECT type FROM events WHERE parent_event_id=?",(reply["parent"],)).fetchone()[0],"give")

    def test_own_word_and_ties_are_local(self):
        c,m,i=fixture(self,[0,1],obj="wallet_ming",thief="jun")
        r=m.encounters[1]
        p=r["perspective"]
        self.assertEqual(p["gift"]["recipient"],"ming")
        self.assertIsNone(p["word"])
        promised=dict(p,word={"event":1})
        self.assertGreater(scores("reply",r,promised)["give"],scores("reply",r,p)["give"])
        self.assertEqual(scores("reply",r,promised,True),scores("reply",r,p,True))

    def test_real_witness_report_no_automatic_denial(self):
        import tempfile
        from pathlib import Path
        from scripts.loss_trials import run
        from worldstage.world.mechanics.reclaim import memory
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"reclaim"
            run(path,4104,True,10,"reclaim")
            c=connect(str(path/"world.db"))
            try:
                row=c.execute("""SELECT event_id,parent_event_id,timestamp FROM events
                    WHERE type='accuse' AND json_extract(truth,'$.reclaim.choice')='report'""").fetchone()
                self.assertIsNotNone(row)
                i,p,ts=row
                self.assertTrue(memory(c,"jun",i,ts))
                self.assertEqual(c.execute("SELECT type FROM events WHERE event_id=?",(p,)).fetchone()[0],"tell")
                self.assertFalse(c.execute("SELECT 1 FROM memories WHERE event_id=? AND source_type='told_by'",(i,)).fetchone())
                self.assertFalse(c.execute("SELECT 1 FROM events WHERE json_extract(truth,'$.influences.situation.to')=?",(i,)).fetchone())
                self.assertFalse(c.execute("SELECT 1 FROM events WHERE json_extract(truth,'$.reclaim.stage')='reply'").fetchone())
            finally:
                c.close()
