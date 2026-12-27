"""Offline optional-mechanic evaluation. Same world generation seed and
duration; baseline/experimental mechanics pinned in the pack event."""
import argparse
import json
from contextlib import closing
from pathlib import Path
from worldstage.agent.volition import VolitionDecider
from worldstage.contracts.mechanic import MechanicSpec, NarrativeMechanicPack
from worldstage.producer.spine import SpineDirector
from worldstage.world.db import connect, init_db
from worldstage.world.mechanics.base import record_pack
from worldstage.world.mechanics.jade import PACK
from worldstage.world.seed import build_world
from worldstage.world.simulation import Simulation
from worldstage.world.state import audit


def run(path, seed, enabled, days, gift=None, founding_consent=False):
    path.mkdir(parents=True,exist_ok=False)
    with closing(connect(str(path/"world.db"))) as conn:
        init_db(conn,seed)
        if gift:
            from worldstage.world.mechanics.gifts import build_gift_world
            build_gift_world(conn, seed)
        else:
            build_world(conn,seed,"jianghu_drama_v1")
        pack=NarrativeMechanicPack("jade_loss_v1", [*PACK.mechanics,MechanicSpec("loss_choice_v1","character")]) if enabled else PACK
        if gift:
            choice = MechanicSpec("loss_choice_v1", "character", params={"gift": gift})
            pack = NarrativeMechanicPack("jade_gift_v1", [*PACK.mechanics, choice])
        joint = gift in ("joint", "masked", "reclaim")
        if joint:
            choice = MechanicSpec("joint_loss_v1", "character", params={"mode": gift})
            pack = NarrativeMechanicPack("jade_joint_v1", [*PACK.mechanics, choice])
        if gift=="reclaim":
            pack = NarrativeMechanicPack("jade_reclaim_v1", [*PACK.mechanics,
                MechanicSpec("reclaim_v1","character"),
                MechanicSpec("joint_loss_v1","character",params={"mode":"joint"})])
        record_pack(conn,pack,0,{"founding_consent":founding_consent if isinstance(founding_consent,str) else "founding_consent_v1"} if founding_consent else None)
        d=VolitionDecider(seed)
        sim = Simulation(conn,d,d,set(),feed="synthetic_v1",producer=SpineDirector("greedy",seed))
        sim.run(days)
        if joint:
            (path/"turns.json").write_text(json.dumps(sim.mechanics[-1].turns, ensure_ascii=False, indent=2)+"\n")
        if gift=="reclaim":
            (path/"encounters.json").write_text(json.dumps(sim.mechanics[-2].encounters,ensure_ascii=False,indent=2)+"\n")
        errors=audit(conn)
        if errors: raise ValueError(errors)
        data=[]
        for r in conn.execute("SELECT event_id,timestamp,type,parent_event_id,truth FROM events WHERE type IN ('loss_decision','jade_settled','jade_choice','steal','accuse') OR json_extract(truth,'$.reclaim') IS NOT NULL ORDER BY event_id"):
            data.append({**dict(r),"truth":json.loads(r["truth"]),"deltas":[dict(x) for x in conn.execute("SELECT * FROM event_deltas WHERE event_id=?",(r["event_id"],))]})
        if gift:
            for r in conn.execute("SELECT event_id,timestamp,type,parent_event_id,truth FROM events "
                                  "WHERE type='backstory' AND json_extract(truth,'$.kind')='gift' ORDER BY event_id DESC"):
                data.insert(0, {**dict(r), "truth": json.loads(r["truth"]),
                    "memories": [dict(x) for x in conn.execute("SELECT * FROM memories WHERE event_id=? ORDER BY memory_id", (r[0],))],
                    "deltas": [dict(x) for x in conn.execute("SELECT * FROM event_deltas WHERE event_id=? ORDER BY delta_id", (r[0],))]})
        (path/"events.json").write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")
        print(seed,path.name,"decisions",sum(x["type"]=="loss_decision" for x in data),flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed",type=int,required=True);ap.add_argument("--out",type=Path,required=True);ap.add_argument("--days",type=int,default=12)
    ap.add_argument("--gift-history", action="store_true", help="paired R8 and signed appraisal with identical gift history")
    ap.add_argument("--joint-loss", action="store_true", help="R9 plus paired masked and joint decisions")
    ap.add_argument("--reclaim",action="store_true",help="R11 joint and opt-in witnessed recovery")
    a=ap.parse_args()
    if a.reclaim:
        for mode in ("joint","reclaim"):
            run(a.out/mode,a.seed,True,a.days,mode)
        return
    if a.joint_loss:
        for mode in ("use", "masked", "joint"):
            run(a.out / mode, a.seed, True, a.days, mode)
        return
    if a.gift_history:
        for mode in ("observe", "use"):
            run(a.out / mode, a.seed, True, a.days, mode)
        return
    for enabled in (False,True): run(a.out/("loss" if enabled else "baseline"),a.seed,enabled,a.days)
if __name__=="__main__": main()
