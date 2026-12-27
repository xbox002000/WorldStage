"""Optional loss decisions. Prior ownership plus a direct memory is not the
same as sentimental love. A repurchase motive comes from known loss and own
values; the owner has a separate choice. The story only reads the outcome.
"""
from __future__ import annotations
import json
import math

from worldstage.agent.volition import need
from worldstage.world.attention import world_seed
from worldstage.world.events import Change, EventSpec, MemorySpec, apply_event
from worldstage.world.mechanics.base import Mechanic
from worldstage.world.profiles import profile
from worldstage.world.rng import rng


def context(conn, actor, now, *, joint=False):
    """Latest still-relevant directly known transfer, never a hidden transfer."""
    rows = conn.execute("""
      SELECT d.event_id,d.entity_id,d.new_value,MIN(m.memory_id),e.truth
      FROM event_deltas d JOIN events e USING(event_id)
      JOIN memories m ON m.event_id=e.event_id AND m.observer_id=? AND m.source_type='direct_observation'
      JOIN objects o ON o.id=d.entity_id
      WHERE d.entity_type='object' AND d.field='rightful_owner_id'
        AND d.old_value=? AND d.new_value IS NOT NULL AND d.new_value<>d.old_value
        AND e.type='jade_settled'
        AND e.timestamp<=? AND m.created_at<=? AND m.confidence>=0.8
        AND o.rightful_owner_id=d.new_value AND o.status='normal'
        AND NOT EXISTS (SELECT 1 FROM event_deltas x WHERE x.entity_type='object'
          AND x.entity_id=d.entity_id AND x.field='rightful_owner_id'
          AND x.event_id>d.event_id AND x.old_value IS NOT x.new_value)
      GROUP BY d.event_id,d.entity_id,d.new_value ORDER BY d.event_id DESC,d.entity_id
    """,(actor,actor,now,now)).fetchall()
    direct = """ AND EXISTS (SELECT 1 FROM memories z WHERE z.event_id=events.event_id
          AND z.about_event_id=events.event_id AND z.source_type='direct_observation'
          AND z.confidence>=0.8 AND z.observer_id=json_extract(events.truth,'$.actor')
          AND z.created_at=events.timestamp)""" if joint else ""
    for loss, obj, owner, mem, raw in rows:
        if joint and not conn.execute("SELECT 1 FROM memories WHERE memory_id=? AND about_event_id=?",
                                      (mem,loss)).fetchone():
            continue
        prior = conn.execute("""SELECT timestamp,truth FROM events WHERE type='loss_decision'
             AND json_extract(truth,'$.actor')=? AND json_extract(truth,'$.loss')=?
             AND json_extract(truth,'$.object')=?""" + direct + " ORDER BY event_id DESC LIMIT 1",
             (actor,loss,obj)).fetchone()
        last = json.loads(prior[1]) if prior else None
        if not joint and last and (last["outcome"] in ("abandon","bought") or now-prior[0]<1440):
            continue
        person=conn.execute("SELECT * FROM people WHERE id=?",(actor,)).fetchone()
        seller=conn.execute("SELECT * FROM people WHERE id=?",(owner,)).fetchone()
        item=conn.execute("SELECT * FROM objects WHERE id=?",(obj,)).fetchone()
        if not person or not seller or person["status"]=="inactive" or seller["status"]=="inactive":
            continue
        # A real alternative even for a poor debtor: offer full-price
        # repurchase with a cash down payment and a new debt. Seller may refuse.
        value=item["value_cents"]
        reserve=2000
        down=min(value,max(0,person["money_cents"]-reserve))
        credit=value-down
        existing=conn.execute("SELECT debt_cents FROM relationships WHERE actor_id=? AND target_id=?",(actor,owner)).fetchone()
        feasible=(seller["location_id"]==person["location_id"] and item["owner_person_id"]==owner
                  and value>0 and existing is not None and existing[0]==0)
        # A rejected offer is remembered. A materially improved down payment
        # can reopen negotiation, otherwise allow two days of ordinary life.
        # The buyer does not inspect the seller's hidden willingness.
        refused=conn.execute("""SELECT timestamp,truth FROM events WHERE type='loss_decision'
            AND json_extract(truth,'$.actor')=? AND json_extract(truth,'$.loss')=?
            AND json_extract(truth,'$.object')=? AND json_extract(truth,'$.outcome')='refused'
            """ + direct + " ORDER BY event_id DESC LIMIT 1",(actor,loss,obj)).fetchone()
        if feasible and refused:
            prior_down=json.loads(refused[1])["context"]["down"]
            if now-refused[0]<2880 and down<prior_down+max(1000,value//10):
                feasible=False
        # A previously stated wish persists. No repetitive monologues when
        # there is no opportunity; ordinary turns continue until next encounter.
        planned=bool(last and (last["outcome"] in ("seek","refused") or last["context"].get("planned")))
        if not joint and planned and not feasible:
            continue
        p=profile(conn,actor)
        values=p.values if p else {}
        # A recorded pledge repayment made the lost item part of a debt
        # settlement. This is NOT an invented cherished-object backstory.
        t=json.loads(raw)
        # Read only the person's own known contract memory if it exists.
        contract=t.get("contract")
        remembered=bool(contract and conn.execute("""SELECT 1 FROM memories
            WHERE event_id=? AND observer_id=? AND source_type='direct_observation' AND created_at<=?""",
            (contract,actor,now)).fetchone())
        if joint and remembered:
            remembered = bool(conn.execute("""
                SELECT 1 FROM events e JOIN memories m USING(event_id)
                WHERE e.event_id=? AND e.type='jade_pledged' AND e.event_id<?
                  AND json_extract(e.truth,'$.object')=? AND json_extract(e.truth,'$.actor')=?
                  AND m.observer_id=? AND m.about_event_id=e.event_id AND m.created_at<=?
                  AND m.source_type='direct_observation' AND m.confidence>=0.8""",
                (contract,loss,obj,actor,actor,now)).fetchone())
        salience=0.2 + 0.45*values.get("security",0.5) + (0.25*values.get("family",0.5) if remembered else 0.0)
        return dict(loss=loss,object=obj,owner=owner,memory=mem,contract=contract if remembered else None,
                    price=value if feasible else None,down=down if feasible else None,credit=credit if feasible else None,
                    value=value,available=person["money_cents"],
                    reserve=reserve,security=values.get("security",0.5),family=values.get("family",0.5),
                    salience=round(salience,4),pressure=need(conn,actor),
                    planned=planned)
    return None


def scores_for(c, ablate=False, *, mask_gift=False):
    """Same feasible set, same draw, only item-specific loss salience removed."""
    s=0 if ablate else c["salience"]
    pressure=c["pressure"]
    scores={"abandon":0.45 + 0.6*pressure - 0.45*s,
            "defer":0.45}
    if not c["planned"] and c["price"] is None:
        scores["seek"]=0.35 + 0.8*s - 0.15*pressure
    if c["price"] is not None:
        # Security cuts both ways: previous loss matters, but renewed debt
        # violates the same desire for security. No penalty if there is cash.
        cash_cost=c["down"]/max(c["available"],1)
        debt_ratio=c["credit"]/max(c["value"],1)
        # Being free of debt is a competing positive value, not just an
        # obstacle: notice that a large credit balance makes leaving the
        # object behind attractive. No preferred outcome is scripted.
        debt_aversion=0.65*c["security"]+0.35*c["family"]
        scores["abandon"]+=0.25*debt_ratio*debt_aversion
        scores["offer"]=0.55+1.0*s-0.6*cash_cost*c["security"]-debt_ratio*debt_aversion
    if c.get("use_gift") and c.get("gift") and not mask_gift:
        for action in ("seek", "offer"):
            if action in scores:
                scores[action] += c["gift"]["adjustment"]
    return scores


def choose(c, draw, ablate=False, *, mask_gift=False):
    scores = scores_for(c, ablate, mask_gift=mask_gift)
    weights={k:math.exp(v/0.35) for k,v in scores.items()}
    total=sum(weights.values()); probs={k:v/total for k,v in weights.items()}
    x=draw; selected=list(probs)[-1]
    for k,v in probs.items():
        x-=v
        if x<0:
            selected=k; break
    return selected,{k:round(v,6) for k,v in probs.items()}


def _sale(conn, actor, c, now):
    """Independent seller decision, no forced acceptance or free recovery."""
    owner=c["owner"]; price=c["price"]
    trust=conn.execute("SELECT trust FROM relationships WHERE actor_id=? AND target_id=?",(owner,actor)).fetchone()
    t=trust[0] if trust else 0
    seller=profile(conn,owner)
    v=seller.values if seller else {}
    down_ratio=c["down"]/max(c["value"],1)
    credit_ratio=c["credit"]/max(c["value"],1)
    accept=0.5+0.55*need(conn,owner)+0.85*t+0.8*down_ratio-0.55*credit_ratio
    keep=0.6+0.35*v.get("security",0.5)
    p=1/(1+math.exp((keep-accept)/0.35))
    draw=rng(world_seed(conn),now,owner,"loss_sale:"+c["object"]).random()
    return draw<p,round(p,6),round(draw,6)


class LossChoice(Mechanic):
    """Opt-in: one deliberation per loss per day, a goal may persist."""
    def before_decision(self, conn, actor, now):
        c=context(conn,actor,now)
        if not c:
            return None
        draw=rng(world_seed(conn),now,actor,"loss_choice:"+c["object"]).random()
        mode = self.spec.params.get("gift")
        if mode in ("observe", "use"):
            from worldstage.world.mechanics.gifts import meaning
            c["gift"] = meaning(conn, actor, c["object"], c["loss"], now)
            c["use_gift"] = mode == "use"
        selected,probs=choose(c,draw)
        alternate,ablate_probs=choose(c,draw,ablate=True)
        return self.resolve(conn, actor, now, c, selected, probs, draw, alternate, ablate_probs, mode)

    def resolve(self, conn, actor, now, c, selected, probs, draw, alternate, ablate_probs, mode, contest=None):
        outcome=selected; changes=[]; consent=None
        owner,obj=c["owner"],c["object"]
        if selected=="offer":
            accepted,p,u=_sale(conn,actor,c,now)
            consent={"accepted":accepted,"probability":p,"draw":u,"actor":owner}
            if accepted:
                outcome="bought"
                changes=[Change("object",obj,"owner_person_id",value=actor),
                         Change("object",obj,"rightful_owner_id",value=actor)]
                if c["down"]:
                    changes += [Change("person",actor,"money_cents",delta=-c["down"]),
                                Change("person",owner,"money_cents",delta=c["down"])]
                if c["credit"]:
                    changes.append(Change("relationship",f"{actor}:{owner}","debt_cents",delta=c["credit"]))
            else:
                outcome="refused"
        text={"seek":"想攢錢買回失去的物品","abandon":"決定不再追求這件物品",
              "defer":"暫時不作決定","bought":"雙方同意買回，所有權與現金、欠款同時交割",
              "refused":"提出買回的價格，但對方拒絕"}[outcome]
        truth={"actor":actor,"target":owner,"object":obj,"loss":c["loss"],"memory":c["memory"],
               "context":c,"selected":selected,"outcome":outcome,"alternatives":probs,
               "ablation":{"selected":alternate,"alternatives":ablate_probs},
               "draw":draw,"consent":consent,"text":text}
        if contest is not None:
            truth["contest"] = contest
        if mode == "use":
            masked, dist = choose(c, draw, mask_gift=True)
            truth["without_gift"] = {"selected": masked, "alternatives": dist}
        people=[(actor,"actor")]+([(owner,"target")] if selected=="offer" else [])
        memories=[MemorySpec(actor,text,1.0)]+([MemorySpec(owner,text,1.0)] if selected=="offer" else [])
        eid=apply_event(conn,EventSpec(timestamp=now,type="loss_decision",trigger_type="decision",importance=0.75,
              parent_event_id=c["loss"],truth=truth,participants=people,changes=changes,memories=memories))
        return eid
