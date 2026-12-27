"""Historical, read-only character projection.

Crucially a memory about event E is not E's truth. We expose only the
observer's recorded belief, acquisition time and source, never E.truth.
A directed editor may query the omniscient ledger separately but may not put
it into a character's view. Same-minute ordering is by committed event ID.
"""
from __future__ import annotations
import json
import sqlite3

SOURCE_LABEL = {
    "direct_observation":"親歷／親知",
    "told_by":"聽聞",
    "inference":"推測",
    "external_rumor":"傳聞",
    "spoken_by_self":"自己說過",
}
CORE_TYPES = {"backstory","jade_pledged","jade_settled","jade_choice","loss_decision",
              "steal","take","find","misplace","notice_missing","tell","accuse",
              "confront","goal_change","give","talk"}


def available(conn, observer, end_event=None, item=None):
    """Projection of memories acquired up to the specified event, inclusive.
    item filters a thread by visible memory text/claim, not secret facts.
    For personal decisions, a directly recorded own action can name its item.
    """
    person=conn.execute("SELECT name FROM people WHERE id=?",(observer,)).fetchone()
    if not person:
        raise ValueError("unknown viewpoint")
    item_name=None
    if item:
        row=conn.execute("SELECT name FROM objects WHERE id=?",(item,)).fetchone()
        if row is None: raise ValueError("unknown focus object")
        item_name=row[0]
    cutoff=conn.execute("SELECT timestamp,event_id FROM events ORDER BY event_id DESC LIMIT 1").fetchone() if end_event is None else conn.execute("SELECT timestamp,event_id FROM events WHERE event_id=?",(end_event,)).fetchone()
    if cutoff is None:
        if end_event is not None: raise ValueError("unknown cutoff event")
        return []
    at, eid=cutoff
    query="""SELECT m.memory_id,m.event_id,m.created_at,m.belief,m.source_type,m.confidence,m.source_id,
       m.claim_id,c.subject,c.act,c.object,c.polarity,e.type,e.timestamp,e.parent_event_id,e.truth,
       m.about_event_id
       FROM memories m JOIN events e USING(event_id) LEFT JOIN claims c USING(claim_id)
       WHERE m.observer_id=? AND m.event_id<=? AND m.created_at<=?
       ORDER BY m.event_id,m.memory_id"""
    out=[]; relevant=set(); goals=set()
    for mid,i,when,belief,source,conf,by,claim_id,subject,act,obj,polarity,typ,ts,parent,raw,about in conn.execute(query,(observer,eid,at)):
        if typ not in CORE_TYPES: continue
        # Safe self action representation: only a directly recorded actual
        # utterance by this observer, not other speakers or hidden verdicts.
        t=json.loads(raw)
        direct=source=="direct_observation" and about==i
        own=direct and t.get("actor")==observer
        spoken=own and typ=="tell" and isinstance(t.get("text"),str)
        text=t["text"] if spoken else belief
        source_out="spoken_by_self" if spoken else source
        speech_target=None
        if spoken and t.get("target"):
            target=conn.execute("SELECT name FROM people WHERE id=?",(t["target"],)).fetchone()
            if target and target[0] in belief:
                speech_target=t["target"]
        own_focus=own and t.get("object")==item
        # An explicit self goal whose cause the observer knew is relevant.
        # Never use a third party's private goal or a hidden parent.
        own_link=own and typ=="goal_change" and parent in relevant
        situation=(t.get("influences") or {}).get("situation") or {}
        # An actor's own explicitly recorded reply to an already relevant
        # event, or action from their own earlier relevant goal.
        own_reply=own and (situation.get("to") in relevant or
                           (isinstance(t.get("reason"),str) and t["reason"].startswith("goal:")
                            and t["reason"][5:] in goals))
        # A speaker/recipient can know a directly experienced deal even if
        # its memory omits the object label. Require explicit participant
        # role AND same-event direct memory; no global inference.
        deal=(direct and typ in ("loss_decision","jade_choice") and t.get("object")==item
              and observer in (t.get("actor"),t.get("target")))
        if item and not (obj==item or item_name in text or own_focus or own_link or own_reply or deal):
            continue
        relevant.add(i)
        if own and typ=="goal_change" and t.get("goal"):
            goals.add(t["goal"])
        if deal and item_name not in text:
            text=f"{item_name}：{text}"
        # A tell's own speech is a statement, not certification of truth.
        # Its generic "told some things" memory isn't a typed object claim.
        claim=({"subject":subject,"act":act,"object":obj,"polarity":polarity} if claim_id is not None and not spoken else None)
        out.append({"observer":observer,"event":i,"memory":mid,"time":when,"type":typ,
                    "source":source_out,"confidence":conf,"belief":text,
                    "claim":claim,"source_person":by,
                    # private provenance only, never used as an assertion or
                    # shown in a character's literary projection
                    "about_event":about,"own":own,"speech_target":speech_target})
    return out


def heading(conn, observer):
    row=conn.execute("SELECT p.name,c.profile FROM people p LEFT JOIN character_profiles c ON c.person_id=p.id WHERE p.id=?",(observer,)).fetchone()
    if row is None: raise ValueError("unknown viewpoint")
    p=json.loads(row[1]) if row[1] else {}
    return {"id":observer,"name":row[0],"want":p.get("core",{}).get("want"),
            "wound":p.get("core",{}).get("wound"),"source":f"profile:{observer}"}


def display(entry, name):
    # Literal belief wording is preserved. No substitution inside quoted
    # speech; no objective verdict, hidden owner identity or later outcome.
    text=entry["belief"]
    source=SOURCE_LABEL.get(entry["source"],"記憶")
    return f"第{entry['time']//1440+1}天｜{source}：{text}"


def validate(conn, observer, entries, end_event=None, item=None):
    """Exact membership, including text and source, not just event-number checking."""
    permitted={e["memory"]:e for e in available(conn,observer,end_event,item)}
    return [e["memory"] for e in entries if permitted.get(e["memory"])!=e]
