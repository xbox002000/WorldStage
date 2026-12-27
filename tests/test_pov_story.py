"""Use synthetic cases and real source-schema membership checks."""
import unittest,json
from tests import test_perspective
from worldstage.narrative.pov_story import personal,explicit,markdown

class PovStoryTests(unittest.TestCase):
    def setUp(self):
        # Use the same schema, with the profile table for headings.
        self.fixture=test_perspective.PerspectiveTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.c=self.fixture.c
        self.c.execute("CREATE TABLE character_profiles(person_id TEXT,profile TEXT)")
    def test_explicit_unknown_is_rejected(self):
        with self.assertRaises(ValueError):explicit(self.c,"x",[("b",1)])
    def test_flashback_and_source_mode(self):
        scenes=explicit(self.c,"x",[("b",2),("a",1)])
        self.assertTrue(scenes[1]["audience"]["switch"])
        self.assertTrue(scenes[1]["audience"]["flashback"])
        # Equal timestamps, earlier event: flashback is a real chronological
        # reversal even within the same simulated minute.
        self.assertIn("丙偷了玉佩",markdown({"scenes":scenes}))
        self.assertNotIn("甲偷了玉佩",scenes[0]["lines"][0]["text"])
    def test_personal_keeps_inference_separate(self):
        st=personal(self.c,"b","x",3,2)
        text=markdown(st)
        self.assertIn("我推測",text)
        self.assertIn("告訴我",text)
    def test_auto_cut_refuses_possession_discontinuity(self):
        from worldstage.narrative.pov_story import auto
        c=self.c
        c.execute("CREATE TABLE event_deltas(event_id INTEGER,entity_type TEXT,entity_id TEXT,field TEXT,old_value,new_value)")
        c.execute("INSERT INTO events VALUES(?,?,?,?,?)",(4,102,"accuse",3,json.dumps({"actor":"b","target":"a","object":"x"})))
        c.execute("INSERT INTO memories VALUES(5,4,102,'乙指控了甲：甲偷了玉佩','direct_observation',1,NULL,NULL,'b',4)")
        self.assertTrue(auto(c,"x",["a","b"],4)["scenes"])
        c.execute("INSERT INTO event_deltas VALUES(2,'object','x','owner_person_id','a','b')")
        self.assertFalse(auto(c,"x",["a","b"],4)["scenes"])

    def test_repeat_not_new_evidence(self):
        scenes=explicit(self.c,"x",[("a",1),("a",1)])
        self.assertEqual(scenes[1]["audience"]["novel"],0)
