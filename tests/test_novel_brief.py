import json
import sqlite3
import unittest
from worldstage.narrative.novel_brief import build,request,validate_candidate
from worldstage.narrative.novel_scene import attach_plan

class NovelBriefTests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(":memory:")
        self.c.row_factory=sqlite3.Row
        self.addCleanup(self.c.close)
        self.c.executescript("""
        CREATE TABLE people(id TEXT,name TEXT);
        INSERT INTO people VALUES ('a','甲'),('b','乙'),('c','丙'),('d','丁');
        CREATE TABLE character_profiles(person_id TEXT,profile TEXT);
        INSERT INTO character_profiles VALUES ('c','{"core":{"want":"證實真相"}}');
        CREATE TABLE events(event_id INTEGER PRIMARY KEY,timestamp INTEGER,type TEXT,location_id TEXT,parent_event_id INTEGER,importance REAL,truth TEXT);
        CREATE TABLE event_participants(event_id INTEGER,person_id TEXT,role TEXT);
        CREATE TABLE locations(id TEXT,name TEXT); INSERT INTO locations VALUES ('place','客棧');
        CREATE TABLE event_deltas(delta_id INTEGER PRIMARY KEY,event_id INTEGER,entity_type TEXT,entity_id TEXT,field TEXT,old_value TEXT,new_value TEXT,delta_value REAL);
        CREATE TABLE memories(memory_id INTEGER PRIMARY KEY,event_id INTEGER,created_at INTEGER,belief TEXT,source_type TEXT,confidence REAL,source_id TEXT,observer_id TEXT,about_event_id INTEGER);
        """)
        self.ev(1,1,"jade_pledged",{"actor":"a","target":"b","object":"x","seat":"office","due_day":7})
        self.ev(2,9,"succession",{"actor":"d","seat":"office","winner":"d"})
        self.ev(3,10,"jade_settled",{"actor":"a","target":"b","object":"x","contract":1},1)
        self.ev(4,11,"steal",{"actor":"a","victim":"b","object":"x","secret":"SECRET","influences":{"loss_choice":{"loss":3}}})
        self.ev(5,12,"tell",{"actor":"b","target":"c","object":"x","verdict":"FALSE","text":"丁偷了玉","incident":4,"memory_id":2},4)
        self.ev(6,12,"tell",{"actor":"a","target":"c","object":"x","text":"甲偷了玉"},4)
        self.ev(7,13,"confession",{"actor":"d","target":"a","outcome":"declined"})
        self.mem(10,2,9,"丙聽說丁當選","told_by","c",2,"b")
        self.mem(11,5,12,"丁偷了玉","told_by","c",4,"b")
        self.mem(12,6,12,"甲偷了玉","told_by","c",4,"a")
        self.mem(13,4,11,"甲偷了玉","direct_observation","b",4)
        self.mem(14,5,13,"未來才形成","inference","c",5)
        self.mem(15,5,12,"未來來源","direct_observation","c",6)
    def ev(self,i,t,typ,truth,parent=None):
        self.c.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)",(i,t,typ,"place",parent,0.8,json.dumps(truth)))
        for field in ["actor","target","victim"]:
            if field in truth:self.c.execute("INSERT INTO event_participants VALUES(?,?,?)",(i,truth[field],field))
    def mem(self,i,e,t,b,s,p,about,by=None):
        self.c.execute("INSERT INTO memories VALUES(?,?,?,?,?,?,?,?,?)",(i,e,t,b,s,0.7,by,p,about))
    def test_contract_and_election_context_not_cause(self):
        b=build(self.c,5)
        rows={r["event"]:r for r in b["events"]}
        self.assertEqual(rows[1]["role"],"recorded_reference")
        self.assertEqual(rows[2]["role"],"context_candidate_not_cause")
        self.assertIn("same_seat:office",rows[2]["context_reasons"])
        self.assertNotIn(6,rows)
        self.assertNotIn(7,rows)
        self.assertNotIn(2,{x["from"] for x in b["links"]})
        self.assertTrue(any(x["from"]==3 and x["to"]==4 for x in b["links"]))
    def test_same_time_future_and_private_truth_excluded(self):
        b=build(self.c,5,6)
        req=request(self.c,b,"c",5)
        self.assertEqual([m["memory"] for m in req["memories"]],[10,11])
        self.assertEqual(req["memories"][-1]["source"],"told_by")
        self.assertNotIn("FALSE",str(req))
        self.assertNotIn("甲偷了玉",str(req))
        self.assertNotIn("SECRET",str(req))
        self.assertNotIn("truth_author_only",str(req))
    def test_pov_does_not_get_another_persons_memory(self):
        b=build(self.c,5,6)
        with self.assertRaises(ValueError):request(self.c,b,"a",5)
        with self.assertRaises(ValueError):request(self.c,b,"c",7)
    def test_draft_structural_provenance(self):
        req=request(self.c,build(self.c,5,6),"c",5)
        good={"paragraphs":[{"text":"她聽說丁偷玉。","memory_ids":[11],"adaptation":True}],"proposals":[],"gaps":[]}
        self.assertEqual(validate_candidate(req,good)["status"],"structurally_valid_candidate_not_canon")
        bad_profile={**good,"paragraphs":[{**good["paragraphs"][0],"profile_fields":["core.secret"]}]}
        with self.assertRaises(ValueError):validate_candidate(req,bad_profile)
        for mid in [12,13,14,15,True]:
            bad={**good,"paragraphs":[{**good["paragraphs"][0],"memory_ids":[mid]}]}
            with self.assertRaises(ValueError):validate_candidate(req,bad)
    def test_prose_scene_plan_has_earlier_pressure_and_current_turn(self):
        req=request(self.c,build(self.c,5,6),"c",5)
        plan={"dramatic_question":"信誰？","pressure":{"label":"聽見選舉結果","memory_ids":[10]},
              "turn":{"label":"收到證詞","memory_ids":[11]},"hook":"是否查明？"}
        self.assertIn("scene_plan_proposal",attach_plan(req,plan))
        self.assertNotIn("scene_plan_proposal",req)
        for invalid in [{**plan,"pressure":plan["turn"]},{**plan,"turn":plan["pressure"]},
                        {**plan,"turn":{"label":"未來","memory_ids":[12]}}]:
            with self.assertRaises(ValueError):attach_plan(req,invalid)
    def test_non_object_confession_supported(self):
        self.mem(20,7,13,"丁向甲告白被拒","direct_observation","d",7)
        b=build(self.c,7)
        req=request(self.c,b,"d",7)
        self.assertEqual(req["memories"][-1]["event_type"],"confession")
    def test_group_context_is_not_a_cause(self):
        self.ev(8,14,"found_faction",{"actor":"a","members":["a","b","c"],"faction":"new"})
        self.mem(21,8,14,"甲等人成立一派","direct_observation","a",8)
        b=build(self.c,8)
        rows={r["event"]:r for r in b["events"]}
        self.assertEqual(rows[5]["role"],"context_candidate_not_cause")
        self.assertIn("group_principals_overlap",rows[5]["context_reasons"])
        self.assertNotIn(7,rows)
    def test_group_proposal_history_survives_across_chapters(self):
        self.ev(8,14,"founding_deferred",{"actor":"a","invited":["a","b","c"]})
        self.ev(9,15,"found_faction",{"actor":"b","members":["a","b","c"],"faction":"new"})
        b=build(self.c,9)
        rows={r["event"]:r for r in b["events"]}
        self.assertEqual(rows[8]["role"],"context_candidate_not_cause")
        self.assertIn("declared_group_overlap",rows[8]["context_reasons"])

    def test_private_backstory_lane_only_for_own_pov(self):
        self.ev(8,14,"backstory",{"actor":"c","text":"PRIVATE_C"})
        self.mem(21,8,14,"我自己的往事","direct_observation","c",8)
        self.ev(9,15,"backstory",{"actor":"a","text":"PRIVATE_A"})
        self.mem(22,9,15,"甲自己的往事","direct_observation","a",9)
        self.ev(10,16,"confession",{"actor":"c","target":"d","outcome":"declined"})
        self.mem(23,10,16,"丙向丁告白，被拒","direct_observation","c",10)
        req=request(self.c,build(self.c,10,max_context=0),"c",10)
        self.assertEqual([m["memory"] for m in req["memories"]],[21,23])
        self.assertEqual(req["memories"][0]["context_reason"],"own_recorded_backstory_not_arc_cause")
        self.assertNotIn("甲自己的往事",str(req))

    def test_small_budget_reports_cutoff(self):
        b=build(self.c,5,max_linked=1,max_context=0)
        self.assertTrue(b["linked_truncated"])
        self.assertEqual([x["event"] for x in b["events"]],[5])

if __name__=="__main__":unittest.main()
