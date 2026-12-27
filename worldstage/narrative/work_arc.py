"""Read actual job offer lifecycles, distinguishing a choice from its economic result.

No new job, salary, or emotional reason is inferred from an accepted invitation.
Legacy answers without explicit links remain marked unverified.
"""
from __future__ import annotations
import json

OUTCOMES={"resign","decline_offer","offer_lapsed"}

def _timeline(conn, cutoff):
    q="SELECT event_id,timestamp,type,parent_event_id,truth FROM events"
    params=()
    if cutoff is not None:q+=" WHERE event_id<=?";params=(cutoff,)
    return [{"event":i,"time":ts,"day":ts//1440+1,"type":t,"parent":parent,"truth":json.loads(raw)}
            for i,ts,t,parent,raw in conn.execute(q+" ORDER BY event_id",params)]

def _cash(conn,worker,rows,start,end,finished_day):
    # start/end are zero-based inclusive full calendar days. Do not read
    # partial/future days as zero earnings.
    if start<0 or end>finished_day:return {"available":False}
    relevant=[e for e in rows if start<=e["time"]//1440<=end and e["type"]=="work" and e["truth"].get("actor")==worker]
    total=0
    for e in relevant:
        total+=sum(r[0] or 0 for r in conn.execute(
            "SELECT delta_value FROM event_deltas WHERE event_id=? AND entity_type='person' AND entity_id=? AND field='money_cents'",
            (e["event"],worker)))
    ids=[e["event"] for e in rows if start<=e["time"]//1440<=end]
    money=[]
    # Use the bounded world event list; incomplete days never become
    # a zero-income or zero-spending claim.
    if ids:
        money=[{"event":i,"type":t,"old":old,"new":new,"delta":delta}
               for i,t,old,new,delta in conn.execute(
            """SELECT e.event_id,e.type,d.old_value,d.new_value,d.delta_value
               FROM event_deltas d JOIN events e USING(event_id)
               WHERE d.entity_type='person' AND d.entity_id=? AND d.field='money_cents'
               AND e.event_id>=? AND e.event_id<=? ORDER BY e.event_id,d.delta_id""",(worker,ids[0],ids[-1]))]
    return {"available":True,"days":[start+1,end+1],"work_events":[e["event"] for e in relevant],
            "recorded_work_income_cents":total,"recorded_net_cash_delta_cents":sum(r["delta"] or 0 for r in money),
            "first_recorded_balance":money[0]["old"] if money else None,
            "last_recorded_balance":money[-1]["new"] if money else None,
            "money_evidence":money}

def episodes(conn,cutoff=None,window=3):
    if type(window) is not int or not 1<=window<=30:raise ValueError("window must be 1–30 days")
    rows=_timeline(conn,cutoff)
    last_complete=max((e["time"]//1440 for e in rows if e["type"]=="day_end"),default=-1)
    byid={e["event"]:e for e in rows}
    out=[]
    for offer in [e for e in rows if e["type"]=="job_offer"]:
        o=offer["truth"];actor=o["actor"];i=offer["event"]
        later=[e for e in rows if e["event"]>i and e["truth"].get("actor")==actor]
        next_offer=next((e["event"] for e in later if e["type"]=="job_offer"),10**18)
        outcomes=[e for e in later if e["event"]<next_offer and e["type"] in OUTCOMES]
        exact=[e for e in outcomes if e["truth"].get("offer_event")==i and e["parent"]==i]
        if len(exact)>1:raise ValueError("duplicate explicit job offer outcome")
        result=exact[0] if exact else outcomes[0] if outcomes else None
        # Legacy event order is only a candidate match, never an explicit link.
        level="explicit_offer_link" if exact else "legacy_sequence_candidate_not_verified" if result else "open_at_cutoff"
        prev=max((e["event"] for e in rows if e["event"]<i and e["type"] in OUTCOMES and e["truth"].get("actor")==actor),default=0)
        searches=[e["event"] for e in rows if prev<e["event"]<i and e["type"]=="job_search" and e["truth"].get("actor")==actor]
        entry={"worker":actor,"offer":i,"offer_day":offer["day"],"expires_end_day":o.get("expires_end_day"),
               "search_events":searches,"outcome":result["type"] if result else None,"outcome_event":result["event"] if result else None,
               "evidence_level":level}
        if result:
            j=result["event"];day=result["time"]//1440
            entry["outcome_day"]=day+1
            entry["decision_memories"]=[{"observer":p,"belief":b,"source":s} for p,b,s in conn.execute(
                "SELECT observer_id,belief,source_type FROM memories WHERE event_id=? ORDER BY memory_id",(j,))]
            entry["employment_changes"]=[{"entity":ent,"old":old,"new":new} for ent,old,new in conn.execute(
                "SELECT entity_id,old_value,new_value FROM event_deltas WHERE event_id=? AND entity_type='var' AND entity_id=?",
                (j,f"work.employed.{actor}"))]
            entry["before"]=_cash(conn,actor,rows,day-window,day-1,last_complete)
            entry["after"]=_cash(conn,actor,rows,day+1,day+window,last_complete)
        out.append(entry)
    return {"cutoff":cutoff,"last_complete_day":last_complete+1,"episodes":out,
            "interpretation":"Only recorded old work actions and money deltas; no claim about the offer salary or employment elsewhere."}
