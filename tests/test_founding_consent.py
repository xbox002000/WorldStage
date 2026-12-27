"""Independent founding decisions and public knowledge boundaries."""
import json
import unittest
from unittest import mock
from tests.test_factions import saga,isolate,tie,meet,pack,rel_set
from worldstage.world.domains import factions as F
from worldstage.world.domains import founding_consent as C
from worldstage.world.events import EventSpec,apply_event
from worldstage.world.mechanics.base import record_pack
from worldstage.contracts.mechanic import NarrativeMechanicPack

class FoundingConsentTests(unittest.TestCase):
    def setUp(self):
        self.c=saga(17)
        self.addCleanup(self.c.close)
        isolate(self.c)
        for a,b in (("lan","rui"),("lan","yun"),("rui","yun")):tie(self.c,a,b)
        meet(self.c,"lan","rui","yun",place="inn")
        record_pack(self.c,NarrativeMechanicPack("founding_lab",[]),0,{"founding_consent":C.MODE})
        self.assertTrue(C.enabled(self.c))
    def choice(self, reject=None, hold=False):
        def answer(conn,p,now,leader,group):
            value="hold" if p==leader and hold else "propose" if p==leader else "decline" if p==reject else "join"
            return {"person":p,"choice":value,"probability":0.5,"draw":0.1,"own_inputs":{"private":0.8}}
        return answer
    def run_found(self, reject=None, hold=False, now=1440):
        with mock.patch.object(F,"influence",side_effect=lambda c,p: 1 if p=="rui" else 0), mock.patch.object(C,"_answer",side_effect=self.choice(reject,hold)):
            rows=pack(self.c)._founding(self.c,now)
        return rows
    def test_three_independent_yes_form(self):
        spec,=self.run_found()
        self.assertEqual(spec.type,"found_faction")
        self.assertEqual(spec.truth["members"],["lan","rui","yun"])
        self.assertEqual(len(spec.truth["responses"]),3)
        eid=apply_event(self.c,spec)
        self.assertEqual(F.members(self.c,spec.truth["faction"]),["lan","rui","yun"])
        mems=self.c.execute("SELECT observer_id,belief FROM memories WHERE event_id=?",(eid,)).fetchall()
        self.assertEqual({r[0] for r in mems},{"lan","rui","yun"})
        self.assertTrue(all("私人" not in r[1] and "0.5" not in r[1] and "private" not in r[1] for r in mems))
    def test_one_no_changes_outcome_and_preserves_independence(self):
        spec,=self.run_found(reject="lan")
        self.assertEqual(spec.type,"founding_deferred")
        self.assertEqual(spec.truth["declined"],["lan"])
        self.assertEqual(spec.truth["accepted"],["rui","yun"])
        self.assertEqual(spec.changes,[])
        eid=apply_event(self.c,spec)
        self.assertTrue(all(F.faction_of(self.c,p) is None for p in ("lan","rui","yun")))
        name=self.c.execute("SELECT name FROM people WHERE id='lan'").fetchone()[0]
        self.assertTrue(all(f"{name}拒絕" in r[0] for r in self.c.execute("SELECT belief FROM memories WHERE event_id=?",(eid,))))
        self.assertEqual(self.run_found(now=2880),[])
        self.assertEqual(len(self.run_found(now=4320)),1)
    def test_leader_may_not_propose_private_only(self):
        spec,=self.run_found(hold=True)
        self.assertEqual(spec.type,"founding_consideration")
        self.assertEqual(spec.truth["outcome"],"not_proposed")
        self.assertEqual(len(spec.truth["responses"]),1)
        self.assertEqual([m.observer_id for m in spec.memories],["rui"])
        self.assertEqual(spec.changes,())
    def test_missing_colocation_never_invites(self):
        meet(self.c,"lan",place="market")
        self.assertEqual(self.run_found(),[])
    def test_own_relationship_sways_probability_reverse_does_not(self):
        grp=["lan","rui","yun"]
        orig=C._answer(self.c,"lan",1440,"rui",grp)
        rel_set(self.c,"rui","lan","trust",-0.9)
        reversed_answer=C._answer(self.c,"lan",1440,"rui",grp)
        self.assertEqual(orig,reversed_answer)
        rel_set(self.c,"lan","rui","trust",-0.9)
        changed=C._answer(self.c,"lan",1440,"rui",grp)
        self.assertLess(changed["probability"],orig["probability"])
        self.assertEqual(changed["draw"],orig["draw"])
    def test_persistent_draw_is_not_a_daily_coin_flip(self):
        grp=["lan","rui","yun"]
        first=C._answer(self.c,"lan",1440,"rui",grp)
        again=C._answer(self.c,"lan",4320,"rui",grp,first)
        self.assertEqual(first,again)
        rel_set(self.c,"lan","rui","trust",-0.9)
        changed=C._answer(self.c,"lan",4320,"rui",grp,first)
        self.assertEqual(changed["draw"],first["draw"])
        self.assertLess(changed["probability"],first["probability"])
    def test_persistent_reask_uses_leader_change_not_other_answers(self):
        record_pack(self.c,NarrativeMechanicPack("founding_lab",[]),0,{"founding_consent":C.PERSISTENT})
        old=self.choice(reject="lan")
        with mock.patch.object(F,"influence",side_effect=lambda c,p: 1 if p=="rui" else 0), mock.patch.object(C,"_answer",side_effect=old):
            spec,=pack(self.c)._founding(self.c,1440)
        apply_event(self.c,spec)
        mut=mock.Mock(side_effect=lambda c,p,now,l,g,*args: old(c,p,now,l,g))
        with mock.patch.object(F,"influence",side_effect=lambda c,p: 1 if p=="rui" else 0), mock.patch.object(C,"_answer",mut):
            self.assertEqual(pack(self.c)._founding(self.c,4320),[])
        self.assertEqual(mut.call_count,1)
        # Only own leader shift crosses the re-ask threshold; even identical
        # participant answers are then recorded, not secretly filtered.
        def shifted(c,p,now,l,g,*args):
            a=old(c,p,now,l,g)
            if p==l:a["probability"]=0.6
            return a
        with mock.patch.object(F,"influence",side_effect=lambda c,p: 1 if p=="rui" else 0), mock.patch.object(C,"_answer",side_effect=shifted):
            again,=pack(self.c)._founding(self.c,4320)
        self.assertEqual(again.truth["changed_choices"],[])
        self.assertEqual(again.type,"founding_deferred")

    def test_default_stays_automatic(self):
        c=saga(17);self.addCleanup(c.close)
        isolate(c)
        for a,b in (("lan","rui"),("lan","yun"),("rui","yun")):tie(c,a,b)
        self.assertFalse(C.enabled(c))
        spec,=pack(c)._founding(c,1440)
        self.assertEqual(spec.type,"found_faction")
        self.assertNotIn("responses",spec.truth)

if __name__=="__main__":unittest.main()
