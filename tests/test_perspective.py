"""Synthetic information-boundary tests, not narrative-quality examples."""
import json,sqlite3,unittest
from worldstage.narrative.perspective import available,validate

class PerspectiveTests(unittest.TestCase):
    def setUp(self):
        c=self.c=sqlite3.connect(":memory:");self.addCleanup(c.close)
        c.executescript("""
        CREATE TABLE people(id TEXT,name TEXT); INSERT INTO people VALUES('a','甲'),('b','乙'),('c','丙');
        CREATE TABLE objects(id TEXT,name TEXT); INSERT INTO objects VALUES('x','玉佩'),('y','錢袋');
        CREATE TABLE events(event_id INTEGER PRIMARY KEY,timestamp INTEGER,type TEXT,parent_event_id INTEGER,truth TEXT);
        CREATE TABLE claims(claim_id INTEGER,subject TEXT,act TEXT,object TEXT,polarity TEXT);
        INSERT INTO claims VALUES(1,'a','steal','x','affirm'),(2,'c','steal','x','affirm');
        CREATE TABLE memories(memory_id INTEGER PRIMARY KEY,event_id INTEGER,created_at INTEGER,belief TEXT,source_type TEXT,confidence REAL,source_id TEXT,claim_id INTEGER,observer_id TEXT,about_event_id INTEGER);
        """)
        self.event(1,100,"steal",{"actor":"a","object":"x","secret":"NEVER LEAK"})
        self.mem(1,1,100,"甲偷了玉佩","direct_observation","a",1,1)
        self.event(2,100,"tell",{"actor":"a","target":"b","text":"丙偷了玉佩","verdict":"FALSE"},1)
        self.mem(2,2,100,"甲告訴乙一些事","direct_observation","a",None,2)
        self.mem(3,2,100,"丙偷了玉佩","told_by","b",2,1,"a")
        self.event(3,101,"notice_missing",{"actor":"b","object":"x"},1)
        self.mem(4,3,101,"我猜甲拿走玉佩","inference","b",1,1)

    def event(self,e,t,k,v,p=None):
        self.c.execute("INSERT INTO events VALUES(?,?,?,?,?)",(e,t,k,p,json.dumps(v)))
    def mem(self,m,e,t,b,s,p,cl,about,by=None):
        self.c.execute("INSERT INTO memories VALUES(?,?,?,?,?,?,?,?,?,?)",(m,e,t,b,s,1.0,by,cl,p,about))
    def test_same_minute_later_event_not_known(self):
        self.assertEqual(available(self.c,"b",1,"x"),[])
    def test_wrong_claim_stays_report_not_canon(self):
        r=available(self.c,"b",2,"x")[0]
        self.assertEqual(r["belief"],"丙偷了玉佩")
        self.assertEqual(r["source"],"told_by")
        self.assertNotIn("FALSE",str(r))
        self.assertNotIn("甲偷了",str(r))
        self.assertNotIn("NEVER LEAK",str(r))
    def test_only_own_actual_utterance(self):
        a=available(self.c,"a",2,"x")
        self.assertEqual(a[-1]["source"],"spoken_by_self")
        self.assertEqual(a[-1]["belief"],"丙偷了玉佩")
        self.assertEqual(available(self.c,"c",2,"x"),[])
    def test_validate_detects_content_and_pov_change(self):
        r=available(self.c,"b",2,"x")[0]
        self.assertEqual(validate(self.c,"b",[r],2,"x"),[])
        self.assertTrue(validate(self.c,"a",[r],2,"x"))
        self.assertTrue(validate(self.c,"b",[{**r,"belief":"甲偷了玉佩"}],2,"x"))
    def test_inference_is_separate(self):
        r=available(self.c,"b",3,"x")
        self.assertEqual([x["source"] for x in r],["told_by","inference"])
    def test_unrelated_item(self):
        self.assertEqual(available(self.c,"b",3,"y"),[])
