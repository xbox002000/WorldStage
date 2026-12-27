"""Opt-in experiment: a circle makes a feasible invitation, not an automatic faction.

The circle and candidate leader remain the existing domain's discovery rules.
Leadership willingness and each publicly invited person's answer are separate,
deterministic draws from their own values/relationships. No scripted answer or
unobserved knowledge is written to participants' memories.
"""
from __future__ import annotations
import json
import math
from statistics import mean

from worldstage.world.attention import world_seed
from worldstage.world.events import Change, EventSpec, MemorySpec
from worldstage.world.profiles import profile
from worldstage.world.rng import rng
from worldstage.world.helpers import person

COOLDOWN = 2*1440
MODE = "founding_consent_v1"
PERSISTENT = "founding_consent_v2"
REASK_MIN_OWN_PROBABILITY_SHIFT = 0.04


def mode(conn):
    r=conn.execute("SELECT truth FROM events WHERE type='mechanic' ORDER BY event_id DESC LIMIT 1").fetchone()
    value=json.loads(r[0]).get("founding_consent") if r else None
    return value if value in (MODE,PERSISTENT) else None


def enabled(conn):
    return mode(conn) is not None


def _values(conn,p):
    ch=profile(conn,p)
    return ch.values if ch else {}


def _towards(conn,a,b):
    r=conn.execute("SELECT affection,trust,respect,resentment FROM relationships WHERE actor_id=? AND target_id=?",(a,b)).fetchone()
    if r is None:
        raise ValueError("candidate has no directional relationship")
    return {k:float(r[k]) for k in ("affection","trust","respect","resentment")}


def _answer(conn,p,now,leader,group,prior=None):
    values=_values(conn,p)
    belonging=values.get("belonging",0.5)
    autonomy=values.get("freedom",0.5)
    ambition=values.get("ambition",0.4)
    if p==leader:
        rs=[_towards(conn,p,q) for q in group if q!=p]
        warmth=mean(0.5*r["affection"]+0.5*r["trust"]-0.5*r["resentment"] for r in rs)
        utility=0.45*belonging+0.4*ambition+0.4*warmth-0.45*autonomy-0.25
        factors={"belonging":belonging,"freedom":autonomy,"ambition":ambition,"own_group_warmth":warmth}
    else:
        r=_towards(conn,p,leader)
        utility=0.4*r["affection"]+0.45*r["trust"]+0.25*r["respect"]-0.55*r["resentment"]+0.35*belonging-0.55*autonomy-0.2
        factors={"belonging":belonging,"freedom":autonomy,**r}
    prob=1/(1+math.exp(-4*utility))
    draw=prior["draw"] if prior is not None else rng(world_seed(conn),now,p,MODE+":"+leader+":"+":".join(group)).random()
    return {"person":p,"choice":("propose" if p==leader else "join") if draw<prob else ("hold" if p==leader else "decline"),
            "probability":round(prob,8),"draw":round(draw,8),"utility":round(utility,8),
            "own_inputs":{k:round(v,8) for k,v in factors.items()}}


def _history(conn,leader,eligible,now,version):
    history=[]
    for eid,ts,raw in conn.execute("""SELECT event_id,timestamp,truth FROM events
         WHERE type IN ('founding_consideration','founding_deferred','found_faction') AND timestamp<=? ORDER BY event_id DESC""",(now,)):
        t=json.loads(raw)
        if t.get("consent_version")==version and t.get("actor")==leader and t.get("invited")==eligible:
            history.append((eid,ts,t))
    return history

def _recent(conn,leader,eligible,now,version=MODE):
    # Identical proposal context cools down whether the previous leader held
    # back or members refused. A changed group can legitimately ask again.
    for r in conn.execute("""SELECT truth FROM events
        WHERE type IN ('founding_consideration','founding_deferred','found_faction')
          AND timestamp>? AND timestamp<=? ORDER BY event_id DESC""",(now-COOLDOWN,now)):
        t=json.loads(r[0])
        if t.get("consent_version")==version and t.get("actor")==leader and t.get("invited")==eligible:
            return True
    return False


def founding(conn,now):
    from worldstage.world.domains import factions as F
    version=mode(conn) or MODE
    free=[r[0] for r in conn.execute("SELECT faction_id FROM factions WHERE status='dormant' ORDER BY faction_id")]
    taken=set()
    out=[]
    for circle in F.circles(conn):
        loose=[p for p in circle if F.faction_of(conn,p) is None and p not in taken]
        if len(loose)<F.FOUND_MIN or not free:
            continue
        # Found only with a feasible meeting. Partition by actual place before
        # proposing; the strongest *present* member is the candidate leader.
        by_place={}
        for p in loose:
            loc=person(conn,p)["location_id"]
            if loc is not None:by_place.setdefault(loc,[]).append(p)
        for place,group in sorted(by_place.items()):
            group=sorted(group)
            if len(group)<F.FOUND_MIN or not free:continue
            leader=max(group,key=lambda p:(F.influence(conn,p),p))
            if _recent(conn,leader,group,now,version):continue
            prior={}
            history=_history(conn,leader,group,now,version) if version==PERSISTENT else []
            for eid,ts,old in history:
                for vote in old["responses"]:
                    prior.setdefault(vote["person"],vote)
            def answer(p):
                row=(_answer(conn,p,now,leader,group,prior.get(p)) if version==PERSISTENT and p in prior
                     else _answer(conn,p,now,leader,group))
                if version==PERSISTENT and p in prior:
                    row["prior_probability"]=prior[p]["probability"]
                    row["prior_choice"]=prior[p]["choice"]
                    row["persistent_draw"]=True
                return row
            a=answer(leader)
            # No omniscient writer is allowed to see the other answers and
            # then decide whether an invitation happens. Re-ask is based
            # solely on the leader's own directional state changing.
            if history and a["choice"]==prior[leader]["choice"] and abs(a["probability"]-prior[leader]["probability"])<REASK_MIN_OWN_PROBABILITY_SHIFT:
                continue
            name=lambda p:person(conn,p)["name"]
            common={"actor":leader,"invited":group,"consent_version":version,
                    "trigger":{"circle_size":len(loose),"present_candidates":len(group),"min_founders":F.FOUND_MIN,
                               "candidate_leader_rule":"highest_existing_influence_in_present_group","place":place}}
            if history:
                common["previous_proposal"]=history[0][0]
            if a["choice"]=="hold":
                if history and history[0][2]["outcome"]=="not_proposed":
                    continue
                text=f"{name(leader)}考慮另立一派，決定暫不提出。"
                out.append(EventSpec(timestamp=now,type="founding_consideration",trigger_type="decision",location_id=place,importance=0.35,
                    parent_event_id=history[0][0] if history else None,
                    truth={**common,"outcome":"not_proposed","responses":[a],"text":text},
                    participants=[(leader,"actor")],memories=[MemorySpec(leader,text,1.0)]))
                continue
            votes=[a]+[answer(p) for p in group if p!=leader]
            if history:
                prev={r["person"]:r["choice"] for r in history[0][2]["responses"]}
                changed=[v["person"] for v in votes if v["choice"]!=prev.get(v["person"])]
                # This is a post-decision diagnostic, never a gate. A leader
                # may genuinely ask again and hear the same refusals.
                common["changed_choices"]=changed
            yes=sorted([v["person"] for v in votes if v["choice"] in ("join","propose")])
            declined=sorted([v["person"] for v in votes if v["choice"]=="decline"])
            created=len(yes)>=F.FOUND_MIN
            text=f"{name(leader)}提議另立一派。"
            for p in sorted(p for p in group if p!=leader):
                text+=f"{name(p)}{'答應' if p in yes else '拒絕'}加入。"
            text+=f"{'同意者成立一派' if created else '同意的人數不足，未能成立'}。"
            data={**common,"outcome":"formed" if created else "deferred","responses":votes,
                  "accepted":yes,"declined":declined,"text":text}
            changes=[]
            if created:
                fid=free.pop(0);taken|=set(yes)
                data.update(faction=fid,members=yes)
                changes=[Change("faction",fid,"status",value="active"),Change("faction",fid,"leader_id",value=leader),
                         Change("faction",fid,"name",value=f"{name(leader)}一派")]
                for p in yes:
                    changes += [Change("affiliation",p,"faction_id",value=fid),
                                Change("affiliation",p,"role",value="leader" if p==leader else "member")]
            # All invited people are physically present and hear the declared
            # outcome; scores and private values are not included in memory.
            out.append(EventSpec(timestamp=now,type="found_faction" if created else "founding_deferred",
                trigger_type="decision",location_id=place,importance=0.7,
                parent_event_id=history[0][0] if history else None,
                truth=data,participants=[(p,"actor" if p==leader else "member" if created and p in yes else
                                          "declined" if p in declined else "consenting") for p in group],
                changes=changes,memories=[MemorySpec(p,text,1.0) for p in group]))
    return out
