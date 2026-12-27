import json
import unittest
from unittest import mock
from worldstage.world.db import connect,init_db
from worldstage.world.seed import build_world
from worldstage.world.domains.work import Work,_resolve_answer,_active_offer_event
from worldstage.world.events import Change,EventSpec,apply_event,MemorySpec
from worldstage.world.intent import Intent
from worldstage.narrative.work_arc import episodes

class WorkOfferTraceTests(unittest.TestCase):
    def setUp(self):
        self.c=connect();self.addCleanup(self.c.close);init_db(self.c,55);build_world(self.c,55,"town_life_v1")
    def offer(self,day=1):
        p="kai";ts=day*1440
        apply_event(self.c,EventSpec(ts,"setup","rule",changes=[Change("var","work.looked.kai","value",delta=4)]))
        e=apply_event(self.c,EventSpec(ts,"job_search","decision",location_id="cafe",truth={"actor":p,"object":"office"},memories=[MemorySpec(p,"找工作",1)]))
        row=self.c.execute("select * from events where event_id=?",(e,)).fetchone()
        with mock.patch("worldstage.world.domains.work.make_rng") as rng:
            rng.return_value.random.return_value=0
            spec,=Work()._maybe_offer(self.c,row,p)
        return apply_event(self.c,spec)
    def test_decline_is_a_private_linked_choice(self):
        offer=self.offer()
        a=apply_event(self.c,_resolve_answer(False)(self.c,Intent("kai","decline_offer"),2000,"decision"))
        row=self.c.execute("select parent_event_id,truth from events where event_id=?",(a,)).fetchone()
        self.assertEqual(row[0],offer);self.assertEqual(json.loads(row[1])["offer_event"],offer)
        self.assertEqual([r[0] for r in self.c.execute("select observer_id from memories where event_id=?",(a,))],["kai"])
        story=episodes(self.c)["episodes"][0]
        self.assertEqual(story["evidence_level"],"explicit_offer_link")
        self.assertFalse(story["after"]["available"])
    def test_private_resign_does_not_teleport_news(self):
        offer=self.offer()
        apply_event(self.c,EventSpec(1600,"setup","rule",changes=[Change("person","kai","location_id",value="apartment")]))
        spec=_resolve_answer(True)(self.c,Intent("kai","accept_offer"),2000,"decision")
        self.assertEqual(spec.parent_event_id,offer)
        self.assertEqual([m.observer_id for m in spec.memories],["kai"])
        a=apply_event(self.c,spec)
        self.assertEqual(episodes(self.c)["episodes"][0]["employment_changes"][0]["new"],0)
    def test_workplace_witness_only_knows_resignation_not_offer(self):
        offer=self.offer()
        apply_event(self.c,EventSpec(1600,"setup","rule",changes=[Change("person","kai","location_id",value="office")]))
        with mock.patch("worldstage.world.domains.work.noticers",return_value=["ming"]):
            spec=_resolve_answer(True)(self.c,Intent("kai","accept_offer"),2000,"decision")
        self.assertEqual([m.observer_id for m in spec.memories],["kai","ming"])
        self.assertNotIn("邀請",spec.memories[1].belief)
        self.assertEqual(spec.parent_event_id,offer)
    def test_lapse_has_exact_source_and_owner_memory(self):
        offer=self.offer()
        spec=[x for x in Work().nightly(self.c,4,4*1440+1400) if x.type=="offer_lapsed"][0]
        self.assertEqual(spec.parent_event_id,offer)
        self.assertEqual(spec.truth["offer_event"],offer)
        self.assertEqual([m.observer_id for m in spec.memories],["kai"])
        apply_event(self.c,spec)
        self.assertEqual(episodes(self.c)["episodes"][0]["outcome"],"offer_lapsed")
    def test_cutoff_cannot_know_future_answer(self):
        offer=self.offer();apply_event(self.c,_resolve_answer(False)(self.c,Intent("kai","decline_offer"),2000,"decision"))
        e=episodes(self.c,cutoff=offer)["episodes"][0]
        self.assertIsNone(e["outcome"]);self.assertEqual(e["evidence_level"],"open_at_cutoff")

if __name__=="__main__":unittest.main()
