import unittest
from tests.test_reclaim import fixture
from worldstage.narrative.encounter import select


class EncounterTests(unittest.TestCase):
    def test_other_object_and_site(self):
        c,_,_=fixture(self,[0,0])
        r=select(c)
        ep=r["episodes"][0]
        for key in ("cut","sequence"):
            words="".join(s["text"] for s in ep[key])
            self.assertIn("日記",words)
            self.assertIn("悅來客棧",words)
            self.assertNotIn("玉佩",words)
            self.assertEqual(45,ep[key][-1]["end"])
            self.assertEqual({j for s in ep[key] for j in s["sources"]},set(map(int,r["evidence"])))

    def test_no_speech_invented_for_wait_or_silence(self):
        for draws in ([2],[0,3]):
            c,_,_=fixture(self,draws)
            self.assertIn("rejected",select(c))

    def test_public_rebuff_is_not_a_return(self):
        c,_,_=fixture(self,[3,1])
        r=select(c)
        self.assertIn("索還受挫",r["episodes"][0]["cut"][-1]["text"])

    def test_missing_evidence_rejects(self):
        for table,predicate in [
            ("event_deltas","entity_type='object' AND new_value='ning'"),
            ("memories","observer_id='mei' AND event_id IN (SELECT event_id FROM events WHERE type='talk')"),
            ("events","type='goal_change' AND json_extract(truth,'$.to')='completed'")]:
            c,_,_=fixture(self,[0,0])
            c.execute(f"CREATE TEMP VIEW {table} AS SELECT * FROM main.{table} WHERE NOT ({predicate})")
            self.assertIn("rejected",select(c))
