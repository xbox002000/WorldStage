"""One Volition turn. Loss choices compete with, never precede, ordinary intents."""
import json
import math
from dataclasses import replace

from worldstage.agent.trace import build
from worldstage.agent.volition import VolitionDecider, seizure
from worldstage.world.attention import var, world_seed
from worldstage.world.domains.factions import _idx
from worldstage.world.intent import Intent, validate
from worldstage.world.mechanics.gifts import meaning
from worldstage.world.mechanics.loss_choice import LossChoice, context, scores_for
from worldstage.world.profiles import profile
from worldstage.world.rng import rng
from worldstage.world.state import WorldError


def sources(conn, actor, c, now):
    """Only direct memories of one's own choices, and one's own still-live word."""
    prior = conn.execute("""
        SELECT e.event_id,e.timestamp,e.truth,m.memory_id FROM events e
        JOIN memories m ON m.event_id=e.event_id AND m.about_event_id=e.event_id
        WHERE e.type='loss_decision' AND m.observer_id=? AND m.source_type='direct_observation'
          AND m.created_at<=? AND m.confidence>=0.8 AND json_extract(e.truth,'$.actor')=?
          AND json_extract(e.truth,'$.object')=? AND json_extract(e.truth,'$.loss')=?
        ORDER BY e.event_id DESC""", (actor,now,actor,c["object"],c["loss"])).fetchall()
    records = []
    for eid, ts, raw, mid in prior:
        t = json.loads(raw)
        records.append(dict(event=eid, memory=mid, time=ts, outcome=t["outcome"],
                            available=t["context"]["available"], down=t["context"]["down"]))
    word = None
    if var(conn, "vote."+actor) == _idx(conn,c["owner"]):
        row = conn.execute("""
            SELECT e.event_id,m.memory_id FROM events e JOIN memories m USING(event_id)
            WHERE e.type='campaign' AND json_extract(e.truth,'$.endorsed')=1
              AND json_extract(e.truth,'$.target')=? AND json_extract(e.truth,'$.actor')=?
              AND m.observer_id=? AND m.about_event_id=e.event_id
              AND m.source_type='direct_observation' AND m.created_at<=? AND m.confidence>=0.8
            ORDER BY e.event_id DESC LIMIT 1""", (actor,c["owner"],actor,now)).fetchone()
        if row:
            word = dict(event=row[0],memory=row[1])
    return records, word


def improved(conn, actor, c, old, now):
    """A real inflow since giving up AND a materially better down payment now."""
    if not old or c["price"] is None:
        return None
    previous = max(0, old["available"] - c["reserve"])
    if c["down"] < previous + max(1000, c["value"]//10):
        return None
    row = conn.execute("""
        SELECT d.event_id FROM event_deltas d JOIN events e USING(event_id)
        WHERE d.entity_type='person' AND d.entity_id=? AND d.field='money_cents'
          AND d.delta_value>0 AND d.event_id>? AND e.timestamp<=?
        ORDER BY d.event_id DESC LIMIT 1""", (actor, old["event"], now)).fetchone()
    return row[0] if row else None


def pick(scores, draw, temperature):
    weights = [math.exp(v/temperature) for v in scores]
    total = sum(weights)
    mark, cum = draw*total, 0
    for i, w in enumerate(weights):
        cum += w
        if mark < cum:
            break
    return i, [w/total for w in weights]


def menu(conn, actor, now, c, ordinary):
    records, word = sources(conn, actor, c, now)
    last = records[0] if records else None
    refusal = next((r for r in records if r["outcome"]=="refused"), None)
    stopped = last and last["outcome"]=="abandon"
    reopen = improved(conn, actor, c, last, now) if stopped else None
    gift = meaning(conn,actor,c["object"],c["loss"],now)
    c.update(gift=gift, use_gift=True, prior=last, refused=refusal, word=word, improved_by=reopen)
    held = conn.execute("SELECT owner_person_id FROM objects WHERE id=?", (c["object"],)).fetchone()[0]
    due = not last or now-last["time"]>=1440
    if held == actor:
        return None
    values = profile(conn,actor).values
    fair = values.get("fairness",0.5)
    word_cost = values.get("loyalty",fair) if word else 0
    pull = c["salience"] + (gift["adjustment"] if gift else 0)
    options = []
    for score, it in ordinary:
        if it and it.target==c["object"] and it.action in ("steal","take"):
            if stopped:
                continue  # a better cash offer only reopens the lawful route
            try:
                validate(conn,it)
            except WorldError:
                continue
            if it.action=="steal" and held==c["owner"]:
                # Same fairness cost as world.values, plus a live commitment.
                options.append((it,score+pull-0.8*fair-word_cost,score))
                continue
        options.append((it,score,score))
    if due and (not stopped or reopen) and not (c["planned"] and c["price"] is None):
        base = scores_for(c, True, mask_gift=True)
        for action, score in scores_for(c).items():
            if stopped and action!="offer":
                continue
            if action=="offer" and refusal and c["down"]<=refusal["down"]:
                # A personally refused, unimproved offer gets no free daily reroll.
                continue
            options.append((Intent(actor,action,c["object"],reason="joint_loss"),score,base[action]))
    return options


class JointLoss(LossChoice):
    exact_recovery = True

    def __init__(self, spec):
        super().__init__(spec)
        self.turns = []  # offline audit only, never read by agents

    def contest(self, conn, actor, now, decider):
        if not isinstance(decider,VolitionDecider):
            raise WorldError("joint_loss_v1 requires VolitionDecider")
        c = context(conn,actor,now,joint=True)
        if not c or seizure(conn,actor,now) is not None:
            return None
        options = menu(conn,actor,now,c,decider.scored(conn,actor,now))
        if not options:
            return None
        intents, full, masked = zip(*options)
        draw = rng(world_seed(conn),now,actor,"volition_pick").random()
        i, probs = pick(full,draw,decider.temperature)
        j, neutral = pick(masked,draw,decider.temperature)
        use = self.spec.params["mode"]=="joint"
        at, alt = (i,j) if use else (j,i)
        names = [it.action if it else "idle" for it in intents]
        trace = dict(actor=actor, time=now, context=c, draw=draw, temperature=decider.temperature,
                     options=[dict(action=n,target=it.target if it else None,full=v,masked=w)
                              for n,it,v,w in zip(names,intents,full,masked)],
                     full=i, masked=j, selected=at, prior_revision=conn.execute("SELECT MAX(event_id) FROM events").fetchone()[0])
        self.turns.append(trace)
        chosen = intents[at]
        if chosen is None:
            return None, None
        if chosen.reason=="joint_loss":
            def group(dist):
                return {n:round(sum(p for a,p in zip(names,dist) if a==n),8) for n in dict.fromkeys(names)}
            actual, other = (probs,neutral) if use else (neutral,probs)
            eid = self.resolve(conn,actor,now,c,names[at],group(actual),draw,names[alt],group(other),
                               "joint",dict(full=names[i],masked=names[j],prior_revision=trace["prior_revision"]))
            return eid, None
        scores = list(zip(full if use else masked,intents))
        info = build(conn,actor,scores,chosen,decider.temperature,now)
        if chosen.action=="steal" and chosen.target==c["object"] and full[at]!=masked[at]:
            info["loss_choice"] = dict(loss=c["loss"],memory=c["memory"],gift=c["gift"],word=c["word"],
                                       prior=c["prior"],refused=c["refused"],applied=use,draw=draw)
        return None, replace(chosen,trace=info)
