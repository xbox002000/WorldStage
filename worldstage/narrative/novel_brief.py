"""Evidence packet for an author and time-bounded requests for a prose writer.

A linked event is not necessarily a cause. Context candidates are never promoted
to causality. This module opens no provider and does not modify the world.
"""
from __future__ import annotations
import json
from collections import defaultdict, deque
from worldstage.narrative.arcs import load_events

# Semantic event references only; do not mistake memory/claim IDs, money,
# probability or day numbers for event identifiers.
REF_PATHS = (
    ("depends_on",), ("incident",), ("cause_event",), ("contract",), ("offer_event",),
    ("loss_event",), ("loss",), ("choice",), ("eve",),
    ("context","loss"), ("context","contract"), ("context","improved_by"),
    ("context","prior","event"), ("influences","loss_choice","loss"),
    ("influences","loss_choice","prior","event"), ("influences","loss_choice","refused","event"),
    ("influences","situation","to"), ("reclaim","case","theft"),
    ("reclaim","case","report"), ("reclaim","case","goal"),
)
SEMANTIC = (
    "actor","target","victim","object","seat","title","text","outcome","mode",
    "action","selected","claim","asserted_claim","verdict","misremembered",
    "winner","previous","candidates","members","faction","tally","votes","balance","principal",
    "due_day","kind","goal","from","to","why","tone","topic","suspect",
    "owner","owner_noticed","witnessed","secret","endorsed","status",
    "invited","accepted","declined","trigger","consent_version","left_faction","founded","previous_proposal","changed_choices",
    "offer_event","expires_end_day","worker",
)
CONTEXT_TYPES = {
    "backstory","give","lend","repay","jade_pledged","jade_settled","jade_choice",
    "loss_decision","steal","take","find","misplace","notice_missing","accuse",
    "tell","confront","confession","break_up","goal_change","succession_council",
    "succession","seat_put_off","campaign","recruit","defect","found_faction","founding_deferred","founding_consideration","praise",
    "talk","accept","offer","breakthrough","duel","job_search","job_offer","resign","decline_offer","offer_lapsed","overtime",
}
STRONG_CONTEXT = CONTEXT_TYPES - {"talk","tell","campaign","praise"}
STATE_FIELDS = {"debt_cents","owner_person_id","rightful_owner_id","status",
                "trust","respect","affection","resentment","attraction","bond",
                "emotion","reputation","role","holder","value","priority"}

def _path(obj, path):
    for k in path:
        if not isinstance(obj,dict):
            return None
        obj=obj.get(k)
    return obj

def _refs(e, events):
    out=[]
    if e.parent in events and e.parent < e.id:
        out.append((e.parent,"parent_event_id"))
    for path in REF_PATHS:
        val=_path(e.truth,path)
        for n in val if isinstance(val,list) else [val]:
            if type(n) is int and n in events and n<e.id:
                pair=(n,".".join(path))
                if pair not in out:out.append(pair)
    return out

def _principals(e):
    ids={e.truth.get(k) for k in ("actor","target","victim")}
    ids={p for p in ids if isinstance(p,str)}
    return ids or set(e.people[:2])

WORK_TYPES={"job_search","job_offer","resign","decline_offer","offer_lapsed","overtime","praise"}
WORK_GOALS={"leave_job","weigh_offer","stay_on","earn_recognition"}

def _work_actor(e):
    if e.type in WORK_TYPES:
        return e.truth.get("worker") or e.truth.get("actor")
    if e.type=="goal_change" and e.truth.get("kind") in WORK_GOALS:
        return e.truth.get("actor")
    return None

def _group(e):
    return {p for k in ("members","candidates","invited") if isinstance(e.truth.get(k),list)
            for p in e.truth[k] if isinstance(p,str)}

def _keys(e):
    keys={(k,e.truth[k]) for k in ("object","seat","goal","faction") if isinstance(e.truth.get(k),str) and e.truth[k]}
    if isinstance(e.truth.get("left_faction"),str) and e.truth["left_faction"]:
        keys.add(("faction",e.truth["left_faction"]))
    return keys

def _row(e):
    return {"event":e.id,"day":e.day+1,"time":e.ts,"type":e.type,
            "location":e.location_id,"participants":[{"person":p,"role":r} for p,r in e.participants],
            "truth_author_only":{k:e.truth[k] for k in SEMANTIC if k in e.truth}}

def _profile(conn,pid):
    r=conn.execute("SELECT p.name,c.profile FROM people p LEFT JOIN character_profiles c ON c.person_id=p.id WHERE p.id=?",(pid,)).fetchone()
    if r is None:raise ValueError("unknown POV")
    profile=json.loads(r[1]) if r[1] else {}
    return {"id":pid,"name":r[0],"background":profile.get("background",{}),"core":profile.get("core",{}),
            "social":profile.get("social",{}),"values":profile.get("values",{}),
            "age":profile.get("age"),"gender":profile.get("gender"),"costume":profile.get("costume")}

def _memories(conn,pid,event_ids,cutoff):
    t=conn.execute("SELECT timestamp FROM events WHERE event_id=?",(cutoff,)).fetchone()
    if t is None:raise ValueError("unknown cutoff")
    if not event_ids:return []
    ids=sorted(set(event_ids))
    q=f"""SELECT m.memory_id,m.event_id,m.created_at,m.belief,m.source_type,m.confidence,m.source_id,e.type
           FROM memories m JOIN events e USING(event_id)
           WHERE m.observer_id=? AND m.event_id IN ({','.join('?' for _ in ids)})
           AND m.event_id<=? AND m.created_at<=? AND e.timestamp<=?
           AND (m.about_event_id IS NULL OR m.about_event_id<=?)
           ORDER BY m.event_id,m.memory_id"""
    return [{"memory":i,"event":eid,"day":day//1440+1,"belief":belief,
             "source":source,"confidence":conf,"source_person":by,"event_type":typ}
            for i,eid,day,belief,source,conf,by,typ in conn.execute(q,(pid,*ids,cutoff,t[0],t[0],cutoff))]

def build(conn, anchor, through=None, *, max_linked=24, max_context=14):
    events=load_events(conn)
    through=anchor if through is None else through
    if anchor not in events or through not in events or through<anchor:
        raise ValueError("invalid anchor/through")
    if not (1<=max_linked<=100 and 0<=max_context<=100):
        raise ValueError("bounded packet required")
    events={i:e for i,e in events.items() if i<=through and e.ts<=events[through].ts}
    if anchor not in events:raise ValueError("anchor outside time cutoff")
    explicit={anchor}; links=[]; queue=deque([anchor]); truncated=False
    # Follow actual links both directions only within requested range. An
    # unrelated child of a distant ancestor does not automatically enter.
    children=defaultdict(list)
    for e in events.values():
        for p,k in _refs(e,events):children[p].append((e.id,k))
    while queue:
        i=queue.popleft()
        refs=[(p,i,k) for p,k in _refs(events[i],events)]
        if i>=anchor:refs+= [(i,n,k) for n,k in children[i] if n>=anchor]
        for p,n,k in refs:
            other=p if n==i else n
            if other not in explicit:
                if len(explicit)>=max_linked:truncated=True;continue
                explicit.add(other);queue.append(other)
            if {"from":p,"to":n,"field":k,"relation":"recorded_reference"} not in links:
                links.append({"from":p,"to":n,"field":k,"relation":"recorded_reference"})
    # Explicitly linked events set the semantic scope. Context remains a
    # candidate with named matching dimensions, especially prior election
    # events matching a contract's seat even without a recorded edge.
    keys=set().union(*(_keys(events[i]) for i in explicit))
    people=set().union(*(_principals(events[i]) for i in explicit))
    pair=_principals(events[anchor])
    worker=_work_actor(events[anchor])
    # Explicit group membership, not mere witnesses, supplies a broader
    # candidate scope for a multi-party decision such as a new faction.
    group=_group(events[anchor])
    people|=group
    candidates=[]
    for i,e in events.items():
        if i in explicit or e.type not in CONTEXT_TYPES:continue
        shared=keys & _keys(e)
        both=len(pair)>=2 and pair.issubset(_principals(e))
        group_pair=len(group & _principals(e))>=2 or len(pair & _group(e))>=2
        group_overlap=len(group & _group(e))>=2
        same_worker=bool(worker and _work_actor(e)==worker)
        if not shared and not both and not group_pair and not group_overlap and not same_worker:continue
        # For chronology, direct same-entity high-impact context wins.
        reasons=[f"same_{k}:{v}" for k,v in sorted(shared)]
        if both:reasons.append("same_principals")
        if group_pair:reasons.append("group_principals_overlap")
        if group_overlap:reasons.append("declared_group_overlap")
        if same_worker:reasons.append("same_worker_history_candidate")
        score=(10*len(shared)+4*int(both)+2*int(group_pair)+8*int(group_overlap)+18*int(same_worker)+3*int(e.type in STRONG_CONTEXT),
               e.importance, -abs(e.ts-events[anchor].ts), -i)
        candidates.append((score,i,reasons))
    chosen=sorted(candidates,reverse=True)[:max_context]
    rows=[]
    for i in sorted(explicit|{i for _,i,_ in chosen}):
        r=_row(events[i])
        r["role"]="anchor" if i==anchor else "recorded_reference" if i in explicit else "context_candidate_not_cause"
        r["context_reasons"]=next((why for _,j,why in chosen if j==i),[])
        r["state_deltas"]=[{"entity_type":a,"entity":b,"field":f,"old":old,"new":new}
          for a,b,f,old,new in conn.execute("SELECT entity_type,entity_id,field,old_value,new_value FROM event_deltas WHERE event_id=? ORDER BY delta_id",(i,))
          if f in STATE_FIELDS and old!=new]
        rows.append(r)
    cast=sorted({p for r in rows for p in [x["person"] for x in r["participants"]] if p in people or p in pair})
    return {"version":"novel_brief_v1","scope":"author_only","anchor":anchor,"through":through,
            "linked_truncated":truncated,"context_candidates_available":len(candidates),
            "cast":[_profile(conn,p) for p in cast],"events":rows,"links":links,
            "warning":"Recorded references are not necessarily causes; context candidates only suggest questions. No invented motives, rules or events are canon. Separate author proposals."}

def request(conn,brief,pov,cutoff):
    if not 1<=cutoff<=brief["through"]:raise ValueError("scene outside brief time")
    profile=_profile(conn,pov)
    ids={r["event"] for r in brief["events"]}
    # A POV scene must anchor in the permitted evidence packet. It cannot
    # silently project global facts or events from another observer.
    if cutoff not in ids:raise ValueError("scene event outside evidence packet")
    # A person's own recorded backstory may not share the current arc's
    # object or principals. Keep a small, explicitly marked personal lane;
    # no other person's history is inferred or exposed.
    private_history={r[0] for r in conn.execute("""SELECT DISTINCT e.event_id FROM events e
        JOIN memories m ON m.event_id=e.event_id
        WHERE e.type='backstory' AND json_extract(e.truth,'$.actor')=?
          AND m.observer_id=? AND m.source_type='direct_observation' AND m.about_event_id=e.event_id
          AND e.event_id<=? ORDER BY e.event_id DESC LIMIT 3""",(pov,pov,cutoff))}
    mem=_memories(conn,pov,ids|private_history,cutoff)
    for m in mem:
        if m["event"] in private_history and m["event"] not in ids:
            m["context_reason"]="own_recorded_backstory_not_arc_cause"
    if not any(m["event"]==cutoff for m in mem):
        raise ValueError("POV has no acquired memory at scene event")
    # Proper names of source persons are permissible identity labels, not
    # their internal thoughts; never include other actors' profiles or truth.
    location=None
    if any(m["event"]==cutoff and m["source"]=="direct_observation" for m in mem):
        # The scene location is available only to an actual participant, not
        # inferred from a story they heard.
        row=conn.execute("SELECT l.name FROM events e JOIN locations l ON l.id=e.location_id JOIN event_participants p ON p.event_id=e.event_id WHERE e.event_id=? AND p.person_id=?",(cutoff,pov)).fetchone()
        location=row[0] if row else None
    return {"version":"novel_scene_request_v1","authority":"candidate_only","pov":profile,
            "scene_location":location,"cutoff":cutoff,"memories":mem,
            "instructions":[
                "寫繁體中文小說場景，不寫分鏡、事件清單、心理學解說。限本人物觀點及此刻知情。",
                "把場景寫成一個具體慾望受阻後的行動／選擇，讓情緒透過可見動作、停頓和對話表達。開頭承接壓力，結尾留下一個具體狀態變化或未完成的選擇。",
                "可以用靜態人物原設定構思，但不得把它當成已發生的秘密動機；親歷、轉述與推測保持區別。不要以作者的全知視角確認別人的猜測。不要假造新世界事件。",
                "可改寫已記錄行為的對白及非實質場景描寫；新增原因、承諾、證據、規則、動作後果，必須放 proposals，不插入正文。素材不足就標出 gap，不用憑空造戲。",
                "按自然段輸出 paragraphs，每段附支持該段的 memory ID（至少一個），並以 profile_fields 標記引用的自身人物背景欄位（例如 core.wound，沒有則空陣列），可標 adaptation=true。輸出 proposals（獨立假設）與 gaps（不足）。",
            ],
            "response_schema":{"paragraphs":[{"text":"小說段落","memory_ids":[1],"profile_fields":["core.want"],"adaptation":True}],
                               "proposals":["尚未批准的情節或理由"],"gaps":["現有記錄缺少的資訊"]}}

def validate_candidate(req,draft):
    """Structural provenance only, not semantic entailment or prose quality."""
    if not isinstance(draft,dict):raise ValueError("candidate must be object")
    if set(draft)!={"paragraphs","proposals","gaps"}:raise ValueError("unexpected candidate fields")
    allowed={x["memory"] for x in req["memories"]}
    paras=draft["paragraphs"]
    if not isinstance(paras,list) or not paras:raise ValueError("empty candidate")
    for p in paras:
        if not isinstance(p,dict) or not {"text","memory_ids","adaptation"}.issubset(p) or set(p)-{"text","memory_ids","adaptation","profile_fields"}:
            raise ValueError("invalid paragraph fields")
        if not isinstance(p["text"],str) or not p["text"].strip():raise ValueError("empty paragraph")
        if type(p["adaptation"]) is not bool:raise ValueError("adaptation must be boolean")
        fields=p.get("profile_fields",[])
        if not isinstance(fields,list) or any(not isinstance(f,str) or not f or _path(req["pov"],f.split(".")) is None for f in fields):
            raise ValueError("paragraph cites unavailable profile field")
        mids=p["memory_ids"]
        if not isinstance(mids,list) or not mids or any(type(i) is not int or i not in allowed for i in mids):
            raise ValueError("paragraph cites unavailable source")
    for k in ("proposals","gaps"):
        if not isinstance(draft[k],list) or any(not isinstance(x,str) or not x.strip() for x in draft[k]):
            raise ValueError(f"invalid {k}")
    return {"paragraphs":len(paras),"characters":sum(len(p["text"]) for p in paras),
            "proposals":len(draft["proposals"]),"gaps":len(draft["gaps"]),
            "status":"structurally_valid_candidate_not_canon"}
