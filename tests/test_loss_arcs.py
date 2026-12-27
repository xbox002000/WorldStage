"""Synthetic causal guard fixtures. These are not generated story samples."""
import json
import sqlite3
import unittest
from worldstage.narrative.loss_arcs import extract, edition


class LossArcsTest(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.executescript("""
        CREATE TABLE events(event_id INTEGER,timestamp INTEGER,type TEXT,parent_event_id INTEGER,truth TEXT);
        CREATE TABLE event_deltas(delta_id INTEGER PRIMARY KEY,event_id INTEGER,entity_type TEXT,entity_id TEXT,field TEXT,old_value,new_value);
        CREATE TABLE event_participants(event_id INTEGER,person_id TEXT,role TEXT);
        CREATE TABLE people(id TEXT,name TEXT);
        INSERT INTO people VALUES ('a','甲'),('b','乙'),('c','丙');
        CREATE TABLE objects(id TEXT,name TEXT);
        INSERT INTO objects VALUES ('x','玉佩'),('y','劍');
        CREATE TABLE character_profiles(person_id TEXT,profile TEXT);
        """)
        self.event(1, "transfer", {}, changes=[("object","x","rightful_owner_id","a","b")])

    def tearDown(self):
        self.c.close()

    def event(self, n, kind, truth, parent=None, changes=()):
        self.c.execute("INSERT INTO events VALUES (?,?,?,?,?)",(n,n*1440,kind,parent,json.dumps(truth)))
        for change in changes:
            self.c.execute("INSERT INTO event_deltas VALUES (NULL,?,?,?,?,?,?)",(n,*change))

    def attempt(self, actor="a", obj="x", delta=True):
        self.event(2,"steal",dict(actor=actor,victim="b",object=obj),
                   changes=[("object",obj,"owner_person_id","b",actor)] if delta else [])

    def resolve(self, parent=2):
        self.event(3,"accuse",dict(actor="b",target="a",object="x",outcome="caught"),parent,
                   [("object","x","owner_person_id","a","b"),("person","a","emotion","happy","ashamed"),
                    ("relationship","c:a","trust",0.5,0.1)])

    def test_complete(self):
        self.attempt()
        self.resolve()
        a = extract(self.c)[0]
        self.assertEqual(a["attempt"]["id"],2)
        self.assertEqual(a["resolution"]["id"],3)
        self.assertEqual(len(a["consequences"]),2)
        p = edition(self.c,[a])
        self.assertIn("羞愧",str(p))
        self.assertIn("丙",str(p))
        self.assertTrue(all(ref in [1,2,3] for row in p for ref in row["sources"]))

    def test_open_goal_and_observed_holder(self):
        self.attempt()
        self.event(3,"goal_change",dict(actor="b",target="a",object="x",kind="recover",to="formed"),2)
        a = extract(self.c)[0]
        self.assertEqual(a["recover_goal"]["id"],3)
        self.assertEqual(a["final_holder"],"a")
        self.assertIn("仍在甲手裡",str(edition(self.c,[a])))

    def test_witness(self):
        self.attempt()
        self.resolve()
        self.c.execute("INSERT INTO event_participants VALUES (3,'c','witness')")
        a=extract(self.c)[0]
        self.assertIn("在丙面前",str(edition(self.c,[a])))

    def test_third_party(self):
        self.attempt(actor="c")
        self.assertIsNone(extract(self.c)[0]["attempt"])

    def test_other_object(self):
        self.attempt(obj="y")
        self.assertIsNone(extract(self.c)[0]["attempt"])

    def test_claim_without_possession_delta(self):
        self.attempt(delta=False)
        self.assertIsNone(extract(self.c)[0]["attempt"])

    def test_unlinked_resolution(self):
        self.attempt()
        self.resolve(parent=1)
        self.assertIsNone(extract(self.c)[0]["resolution"])

    def test_new_owner_ends_window(self):
        self.event(2,"transfer",{},changes=[("object","x","rightful_owner_id","b","c")])
        self.event(3,"steal",dict(actor="a",victim="b",object="x"),
                   changes=[("object","x","owner_person_id","b","a")])
        self.assertFalse(any(a["attempt"] for a in extract(self.c)))

    def test_no_match_no_story(self):
        self.assertEqual(edition(self.c,extract(self.c)),[])

if __name__ == "__main__":
    unittest.main()
