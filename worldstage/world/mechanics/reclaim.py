"""One encounter at the moment of discovery. No world changes outside Simulation._apply."""
import json
from dataclasses import replace

from worldstage.agent.reply import TEMPERATURE, _together
from worldstage.world.attention import present, world_seed
from worldstage.world.goals import find
from worldstage.world.intent import Intent, validate
from worldstage.world.mechanics.base import Mechanic
from worldstage.world.mechanics.gifts import known_gifts
from worldstage.world.mechanics.joint_loss import pick, sources
from worldstage.world.profiles import profile
from worldstage.world.rng import rng
from worldstage.world.state import WorldError


def memory(conn, who, event, now):
    row = conn.execute("""SELECT memory_id FROM memories WHERE observer_id=? AND event_id=?
        AND about_event_id=? AND created_at=? AND source_type='direct_observation' AND confidence>=0.8
        ORDER BY memory_id LIMIT 1""", (who, event, event, now)).fetchone()
    return row[0] if row else None


def opening(conn, eid, now):
    row = conn.execute("SELECT truth,location_id FROM events WHERE event_id=? AND type='steal' AND timestamp=?",
                       (eid,now)).fetchone()
    if not row:
        return
    t = json.loads(row[0])
    if not t.get("owner_noticed"):
        return
    a, b, obj = t["victim"], t["actor"], t["object"]
    if not _together(conn,a,b) or not conn.execute("""
        SELECT 1 FROM objects o JOIN people p ON p.id=o.owner_person_id WHERE o.id=? AND o.status='normal'
        AND o.rightful_owner_id=? AND o.owner_person_id=? AND p.location_id=?""", (obj,a,b,row[1])).fetchone():
        return
    g = find(conn,a,"recover",b,obj)
    if not g or g["status"] not in ("active","formed"):
        return
    goal = conn.execute("""SELECT event_id FROM events WHERE type='goal_change' AND parent_event_id=?
        AND json_extract(truth,'$.goal')=? AND json_extract(truth,'$.to')='formed'
        AND json_extract(truth,'$.kind')='recover' AND json_extract(truth,'$.object')=?
        AND json_extract(truth,'$.target')=?""", (eid,f"{a}:{g['slot']}",obj,b)).fetchone()
    mid = memory(conn,a,eid,now)
    if not goal or not mid or not memory(conn,a,goal[0],now):
        return
    charge = Intent(a,"accuse",b,memory_id=mid,reason="reclaim:public")
    try:
        validate(conn,charge)
    except WorldError:
        return
    return dict(owner=a,holder=b,object=obj,theft=eid,goal=goal[0],priority=g["priority"],
                eyewitness=mid,public=bool(present(conn,row[1],a,b)))


def perspective(conn, me, other, case, now):
    p = profile(conn,me)
    values = p.values if p else {}
    trust, affection, fear = conn.execute("""SELECT trust,affection,fear FROM relationships
        WHERE actor_id=? AND target_id=?""",(me,other)).fetchone()
    gift = next((dict(event=i,memory=m,recipient=t["target"]) for i,m,t in
                 known_gifts(conn,me,case["theft"],now) if t["object"]==case["object"]
                 and {t["actor"],t["target"]}=={me,other}),None)
    _, word = sources(conn,me,dict(object=case["object"],owner=other,loss=case["theft"]),now)
    return dict(trust=trust,affection=affection,fear=max(0,fear),gift=gift,word=word,
                fairness=values.get("fairness",.5),security=values.get("security",.5),
                loyalty=values.get("loyalty",.5))


def scores(stage, case, p, masked=False):
    # Independent perspectives. Mask only personal ties, never evidence or feasibility.
    bond = 0 if masked else (p["trust"]+p["affection"])/2
    word = p["loyalty"] if p["word"] and not masked else 0
    gift = p["gift"] if not masked else None
    fear = 0 if masked else p["fear"]
    fair = p["fairness"]
    if stage=="request":
        priority = case["priority"]
        options = dict(demand=priority, negotiate=.4+bond+.4*word, wait=.2+fear)
        if case["public"]:
            options["public"] = fair-bond-.5*word
        return options
    keep = p["security"] + (fair*bond if gift and gift["recipient"]==case["holder"] else 0)
    return dict(give=fair+bond+.5*word, refuse=keep-bond-.4*word,
                bargain=.4+.5*bond+.25*(case["request"]=="negotiate"), silent=.2+fear)


def annotate(spec, record):
    """The two principals hear the request. Incidental listeners only know the ordinary action."""
    text = record["text"]
    heard = [replace(m,belief=text) if m.observer_id in (record["owner"],record["holder"])
             and m.source_type=="direct_observation" else m for m in spec.memories]
    return replace(spec,parent_event_id=record["parent"],memories=heard,
                   truth={**spec.truth,"object":record["object"],"reclaim":record,"text":text})


class Reclaim(Mechanic):
    def __init__(self,spec):
        super().__init__(spec)
        self.encounters = []

    def turn(self,sim,case,stage,parent,now):
        c = sim.conn
        a,b,obj = case["owner"],case["holder"],case["object"]
        me,other = (a,b) if stage=="request" else (b,a)
        heard = memory(c,me,parent,now)
        if not heard or not _together(c,me,other):
            return
        if stage=="reply":
            if not memory(c,me,case["theft"],case.get("theft_time",now)):
                return
            validate(c,Intent(b,"give",obj))
        p = perspective(c,me,other,case,now)
        full,masked = scores(stage,case,p),scores(stage,case,p,True)
        draw = rng(world_seed(c),now,f"{me}:{parent}","reply").random()
        def choose(table):
            return list(table)[pick(table.values(),draw,TEMPERATURE)[0]]
        choice = choose(full)
        record = dict(**case,stage=stage,actor=me,parent=parent,heard=heard,now=now,
                      pre=c.execute("SELECT MAX(event_id) FROM events").fetchone()[0],
                      perspective=p,full=full,masked=masked,draw=draw,choice=choice,other=choose(masked))
        self.encounters.append(record)
        if choice in ("wait","silent"):
            return
        names = dict(c.execute("SELECT id,name FROM people UNION ALL SELECT id,name FROM objects"))
        verb = dict(demand="當面索還",negotiate="提出商談歸還",public="當眾指控對方偷走並索還",
                    give="交還",refuse="拒絕交還",bargain="要求先談歸還條件，暫不交還")
        record["text"] = f"{names[me]}向{names[other]}{verb[choice]}{names[obj]}。"
        if choice=="public":
            it = Intent(a,"accuse",b,memory_id=heard)
        elif choice=="give":
            it = Intent(b,"give",obj)
        else:
            tone = "cold" if choice in ("demand","refuse") else "neutral"
            it = Intent(me,"talk",other,tone)
        event = sim._apply(replace(it,reason="reclaim:"+choice),now,"decision",reclaim=record)
        if event is None:
            raise WorldError("reclaim action lost its legal precondition")
        return event,choice

    def reported(self,c,it,now):
        """Only after the owner chose a legal accusation. Evidence gates the reply,
        never the owner's decision. Do not substitute a guess or second-hand rumor."""
        a,b = it.actor,it.target
        row = c.execute("""
            SELECT m.event_id,m.source_id,m.about_event_id,q.object,w.memory_id,s.timestamp
            FROM memories m JOIN claims q USING(claim_id)
            JOIN events e ON e.event_id=m.event_id AND e.type='tell'
            JOIN events s ON s.event_id=m.about_event_id AND s.type='steal'
            JOIN memories w ON w.event_id=s.event_id AND w.observer_id=m.source_id
              AND w.about_event_id=s.event_id AND w.source_type='direct_observation'
              AND w.claim_id=m.claim_id AND w.confidence>=0.8 AND w.created_at=s.timestamp
            JOIN objects o ON o.id=q.object AND o.status='normal'
            WHERE m.memory_id=? AND m.observer_id=? AND m.source_type='told_by'
              AND m.created_at=e.timestamp AND e.timestamp<=? AND s.event_id<e.event_id
              AND q.act='steal' AND q.subject=? AND q.polarity='affirm'
              AND json_extract(s.truth,'$.actor')=q.subject AND json_extract(s.truth,'$.object')=q.object
              AND json_extract(s.truth,'$.victim')=m.observer_id AND json_extract(s.truth,'$.owner_noticed')=0
              AND json_extract(e.truth,'$.actor')=m.source_id AND json_extract(e.truth,'$.target')=m.observer_id
              AND json_extract(e.truth,'$.source_claim')=m.claim_id AND json_extract(e.truth,'$.mode')='truth'
              AND json_extract(e.truth,'$.misremembered')=0 AND json_extract(e.truth,'$.trust_flipped')=0
              AND m.source_id NOT IN (q.subject,m.observer_id)
              AND o.owner_person_id=q.subject AND o.rightful_owner_id=m.observer_id
              AND NOT EXISTS (SELECT 1 FROM event_deltas d WHERE d.entity_type='object' AND d.entity_id=o.id
                  AND d.field IN ('owner_person_id','rightful_owner_id') AND d.event_id>s.event_id)
            """,(it.memory_id,a,now,b)).fetchone()
        if not row or not _together(c,a,b):
            return
        told,witness,theft,obj,proof,ts = row
        g = find(c,a,"recover",obj=obj)
        if not g or g["status"] not in ("formed","active") or not memory(c,b,theft,ts):
            return
        goal = c.execute("""SELECT e.event_id FROM events e JOIN events n ON n.event_id=e.parent_event_id
            JOIN memories m ON m.event_id=e.event_id AND m.about_event_id=e.event_id
            WHERE e.type='goal_change' AND json_extract(e.truth,'$.goal')=?
              AND json_extract(e.truth,'$.to')='formed' AND json_extract(e.truth,'$.kind')='recover'
              AND json_extract(e.truth,'$.object')=? AND n.type='notice_missing'
              AND json_extract(n.truth,'$.loss_event')=? AND m.observer_id=? AND m.confidence>=0.8
              AND m.source_type='direct_observation' AND m.created_at<=?""",
            (f"{a}:{g['slot']}",obj,theft,a,now)).fetchone()
        if not goal:
            return
        case = dict(owner=a,holder=b,object=obj,theft=theft,theft_time=ts,goal=goal[0],
                    priority=g["priority"],eyewitness=proof,witness=witness,report=told)
        names = dict(c.execute("SELECT id,name FROM people UNION ALL SELECT id,name FROM objects"))
        return dict(stage="request",choice="report",case=case,actor=a,owner=a,holder=b,
                    object=obj,parent=told,heard=it.memory_id,now=now,
                    text=f"{names[a]}據轉述指控{names[b]}偷走{names[obj]}，要求歸還。")

    def on_theft(self,sim,eid,now):
        case = opening(sim.conn,eid,now)
        if case:
            request = self.turn(sim,case,"request",eid,now)
            if request:
                event,choice = request
                self.turn(sim,dict(**case,request=choice),"reply",event,now)
