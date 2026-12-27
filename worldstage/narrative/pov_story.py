"""Sourced individual story cards and an audience-aware cross-cut.

The audience may learn different evidence in a different order, but the
character projection is immutable and time limited. A switch never grants
one character another's knowledge. No new world fact or dialogue is authored.
"""
from __future__ import annotations
from collections import defaultdict
import json
import re
from worldstage.narrative.perspective import available,heading,validate

WEIGHT={"backstory":2,"jade_pledged":1,"jade_settled":5,"jade_choice":4,
        "loss_decision":5,"steal":6,"take":4,"find":4,"misplace":3,
        "notice_missing":5,"tell":5,"accuse":7,"confront":6,
        "goal_change":5,"give":5,"talk":3}

def line(conn,r,name):
    text=r["belief"].rstrip("。")
    src=r["source"]
    if src=="told_by":
        row=conn.execute("SELECT name FROM people WHERE id=?",(r["source_person"],)).fetchone()
        who=row[0] if row else "有人"
        return f"{who}告訴我：「{text}。」"
    if src=="inference":
        return f"我推測：{text}。"
    if src=="external_rumor":
        return f"我聽到傳聞：「{text}。」"
    if src=="spoken_by_self":
        target=conn.execute("SELECT name FROM people WHERE id=?",(r.get("speech_target"),)).fetchone()
        return f"我告訴{target[0]}：「{text}。」" if target else f"我說：「{text}。」"
    # Direct memory of an accusation is proof of hearing the accusation,
    # NOT proof of the embedded allegation. Render with explicit attribution.
    if r["type"]=="accuse":
        m=re.fullmatch(r"(.+?)指控了(.+?)：(.+)",text)
        if m:
            accuser,target,allegation=m.groups()
            if accuser==name:
                return f"我指控{target}：{allegation}。"
            if target==name:
                return f"{accuser}指控我，說{allegation.replace(name,'我')}。"
            return f"我聽見{accuser}指控{target}：{allegation}。"
    if r["type"]=="steal" and src=="direct_observation" and not r["own"]:
        return "我親眼看見："+text+"。"
    if r["type"]=="loss_decision" and "提出買回的價格，但對方拒絕" in text and r["own"]:
        return "我提出買回的價格，卻被拒絕了。"
    if r["type"]=="goal_change" and text.startswith("我的目標：") and text.endswith("（開始）"):
        return "我立下目標："+text[len("我的目標："):-len("（開始）")]+"。"
    # First-person conversion only of own names in the actor's actual
    # memories; the label remains an editorial representation, not quotes.
    return text.replace(name,"我")+"。" if r["own"] else text+"。"

def group(entries):
    by=defaultdict(list)
    for r in entries: by[r["event"]].append(r)
    return dict(by)

def scene(conn,pid,rows):
    h=heading(conn,pid)
    return {"pov":pid,"name":h["name"],"event":rows[0]["event"],"time":rows[0]["time"],
            "lines":[{"text":line(conn,r,h["name"]),"source":r["source"],"memory":r["memory"],
                      "event":r["event"]} for r in rows],
            "evidence":rows}

def personal(conn,pid,item,end_event=None,limit=8):
    h=heading(conn,pid); entries=available(conn,pid,end_event,item)
    grouped=group(entries)
    if not grouped:return {"character":h,"scenes":[]}
    if limit<2: raise ValueError("limit must be >= 2")
    keys=list(grouped)
    # Keep a real beginning and last selected consequence; then select salient
    # moments by visible type, source diversity and personal action.
    def score(eid):
        rows=grouped[eid]
        # A contradiction in personal knowledge is often more dramatic than
        # another routine action. Protect the first incoming concrete claim
        # and the first suspicion against being squeezed out by goals.
        return (max(WEIGHT.get(r["type"],0) for r in rows)
                +int(any(r["own"] for r in rows))
                +3*int(any(r["source"] in ("told_by","inference") and r["claim"]
                           and r["claim"]["object"]==item for r in rows)))
    ranking=sorted(keys,key=lambda eid:(-score(eid),eid))
    chosen={keys[0],keys[-1]}
    incoming=next((k for k in keys if any(r["source"]=="told_by" and r["claim"] and r["claim"]["object"]==item for r in grouped[k])),None)
    if incoming is not None and len(chosen)<limit:chosen.add(incoming)
    # Prefer the first relevant loss and failed negotiation for a former
    # owner's arc. No silent inference about personal meaning.
    for typ in ("jade_settled","loss_decision"):
        k=next((k for k in keys if any(r["type"]==typ for r in grouped[k])),None)
        if k is not None and len(chosen)<limit:chosen.add(k)
    for k in ranking:
        if len(chosen)>=limit:break
        chosen.add(k)
    return {"character":h,"scenes":[scene(conn,pid,grouped[k]) for k in sorted(chosen)]}

def _signature(r):
    # Audience knows a statement, a firsthand account or an inference;
    # never upgrades hearsay to canon. Repeated thefts are distinct incidents.
    c=r["claim"]
    claim=tuple(c[k] for k in ("subject","act","object","polarity")) if c else r["belief"]
    incident=(r["about_event"] if r["about_event"] is not None else r["event"])
    return (incident, r["source"],claim)

def annotate(scenes):
    heard=set();last_time=None;last_pov=None
    for s in scenes:
        sigs={_signature(r) for r in s["evidence"]}
        new=sigs-heard
        # A view switch with only repeated evidence is not a dramatic reveal.
        s["audience"]={"novel":len(new),"repeated":len(sigs&heard),
                        "switch":last_pov is not None and last_pov!=s["pov"],
                        "flashback":last_time is not None and (s["time"],s["event"])<last_time}
        heard|=sigs
        last_time=(s["time"],s["event"]);last_pov=s["pov"]
    return scenes

def explicit(conn,item,sequence,end_event=None):
    """A requested switch is eligible only if the character acquired the
    source at that event. Reject rather than fill missing knowledge."""
    scenes=[]
    for pid,i in sequence:
        rows=group(available(conn,pid,end_event,item)).get(i)
        if not rows: raise ValueError(f"{pid} has no eligible memory at event {i}")
        scenes.append(scene(conn,pid,rows))
    return annotate(scenes)

def auto(conn,item,pids,end_event=None):
    """Select an accusation + independently observed earlier theft.
    Author-level selection can query world event identities. Scene lines
    still come exclusively from the selected character's recorded memory.
    """
    by={pid:group(available(conn,pid,end_event,item)) for pid in pids}
    candidates=[]
    for pid,groups in by.items():
        for i,rows in groups.items():
            if not any(r["type"]=="accuse" and r["own"] for r in rows):continue
            # Choose a previous eyewitness whose own projection has a direct
            # theft observation; prioritize the accused (if present), not a
            # hardcoded character. No leakage into the accuser's scene.
            raw=conn.execute("SELECT truth FROM events WHERE event_id=?",(i,)).fetchone()
            t=json.loads(raw[0])
            if t.get("object")!=item:continue
            for other,g2 in by.items():
                if other==pid:continue
                for j,rr in g2.items():
                    if j>=i or not any(r["type"]=="steal" and r["source"]=="direct_observation"
                                       and r["claim"] and r["claim"]["object"]==item for r in rr):continue
                    # Only select a theft before this accusation without an
                    # intervening possession return, and never conflate
                    # distinct incidents of the same object.
                    changed=conn.execute("""SELECT 1 FROM event_deltas WHERE entity_type='object'
                         AND entity_id=? AND field='owner_person_id' AND event_id>? AND event_id<?
                         AND old_value IS NOT new_value LIMIT 1""",(item,j,i)).fetchone()
                    if changed:continue
                    if t.get("target")==other:rank=0
                    elif any(r["own"] for r in rr):rank=2
                    else:rank=1
                    candidates.append((rank,i,-j,pid,other))
    if not candidates:return {"scenes":[],"diagnostic":"缺少同一持有期間、可由兩個視角呈現的指控與親歷失竊"}
    _,pivot,negative,accuser,witness=min(candidates)
    theft=-negative
    seq=[(accuser,pivot),(witness,theft)]
    # Use recorded utterances / personal reactions from the witness after
    # theft and before/at accusation. No false claim gets promoted.
    groups=by[witness]
    for i,rr in sorted(groups.items()):
        if theft<i<pivot and any(r["source"]=="spoken_by_self" and r["type"]=="tell" for r in rr):
            seq.append((witness,i));break
    # Optional third perspective: the former owner's *own* prior recorded
    # loss or repurchase decision. This is context, not proof of a motive.
    raw=conn.execute("SELECT truth FROM events WHERE event_id=?",(theft,)).fetchone()
    actor=json.loads(raw[0]).get("actor")
    if actor in by and actor not in (accuser,witness):
        own=by[actor]
        setup=[i for i,rr in own.items() if i<theft and any(r["own"] and r["type"] in ("jade_settled","loss_decision") for r in rr)]
        if setup: seq.append((actor,max(setup)))
    if pivot in groups: seq.append((witness,pivot))
    # An actual new action/goal, not a fabricated reaction.
    for i,rr in sorted(groups.items()):
        if i>pivot and any(r["own"] and r["type"] in ("goal_change","talk","confront") for r in rr):
            seq.append((witness,i));break
    scenes=explicit(conn,item,seq,end_event)
    return {"scenes":scenes,"diagnostic":None,"pivot":pivot,
            "switches":sum(s["audience"]["switch"] for s in scenes),
            "novel_switches":sum(s["audience"]["switch"] and s["audience"]["novel"]>0 for s in scenes)}

def markdown(story):
    out=[]
    for s in story["scenes"]:
        prefix="回到" if s.get("audience",{}).get("flashback") else ""
        out.append(f"### {prefix}第{s['time']//1440+1}天｜{s['name']} 視角")
        out.extend(l["text"] for l in s["lines"])
    return "\n\n".join(out)+"\n"
