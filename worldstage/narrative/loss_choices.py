"""A sourced reading of the loss-decision experiment; never an invented motive."""
from __future__ import annotations
import json


def _day(ts):
    n=ts//1440+1
    return "零一二三四五六七八九十"[n] if n<=10 else "十"+"一二三四五六七八九"[n-11] if n<20 else str(n)


def edition(conn):
    people=dict(conn.execute("SELECT id,name FROM people"))
    objects=dict(conn.execute("SELECT id,name FROM objects"))
    profiles={pid:json.loads(raw) for pid,raw in conn.execute("SELECT person_id,profile FROM character_profiles")}
    episodes=[]
    groups={}
    for eid,ts,raw in conn.execute("SELECT event_id,timestamp,truth FROM events WHERE type='loss_decision' ORDER BY event_id"):
        t=json.loads(raw);groups.setdefault((t["actor"],t["object"],t["loss"]),[]).append((eid,ts,t))
    for (actor,obj,loss), decisions in groups.items():
        a=people[actor];item=objects[obj]
        out=[]
        def add(text,*refs):
            out.append({"text":text,"sources":list(refs)})
        core=profiles.get(actor,{}).get("core",{})
        if core.get("want"):
            add(f"{a}原本想要的，是{core['want']}。",f"profile:{actor}")
        event=conn.execute("SELECT timestamp,truth FROM events WHERE event_id=?",(loss,)).fetchone()
        if not event:
            continue
        lt=json.loads(event[1]);owner=decisions[0][2]["target"];b=people[owner]
        contract=decisions[0][2]["context"].get("contract")
        if lt.get("balance",0)>0 and contract:
            add(f"第{_day(event[0])}天，餘債抵清，原本屬於他的{item}歸了{b}。",loss,contract)
        else:
            add(f"第{_day(event[0])}天，{item}的所有權轉給了{b}。",loss)
        opening = None
        first_id, _, first = decisions[0]
        if "gift" in first["context"]:
            from worldstage.world.mechanics.gifts import known_gifts
            history = [{"text": gift["text"], "sources": [gid], "memory": mid}
                       for gid, mid, gift in known_gifts(conn, actor, loss, event[0])
                       if {gift["actor"], gift["target"]} == {actor, owner} or gift["object"] == obj]
            out[:0] = history
            opening = list(out)
            c = first["context"]
            if c["price"] is not None:
                if c["credit"]:
                    terms = (f"先付{c['down']}，再向{b}欠下{c['credit']}" if c["down"]
                             else f"請{b}把全數{c['credit']}記成新債")
                    cost = f"若要買回{item}，{a}得{terms}。{b}也可以不答應。"
                else:
                    cost = f"若要買回{item}，{a}得拿出{c['price']}。{b}也可以不答應。"
                opening.append({"text": cost, "sources": [first_id]})
                question = f"{a}會開這個口嗎？"
            else:
                question = f"{a}還想買回{item}嗎？"
            opening.append({"text": question, "sources": [first_id]})
        mentioned=set()
        repeated=[]
        prev_refusal=None
        prev_offer=None
        prev_offer_id=None
        for eid,ts,t in decisions:
            c=t["context"];outcome=t["outcome"];day=_day(ts)
            if outcome=="defer":
                if opening is not None:
                    add(f"第{day}天，{a}沒有作決定。",eid)
                continue
            if outcome=="seek":
                if outcome not in mentioned:
                    add(f"{a}沒打算就此放手。他想攢錢買回{item}。",eid)
                mentioned.add(outcome);continue
            if outcome=="abandon":
                if repeated:
                    add(f"又有{len(repeated)}次相同條件的請求遭到拒絕。",*repeated)
                    repeated=[]
                add(f"第{day}天，{a}決定不再追求這枚{item}。",eid)
                continue
            if outcome in ("bought","refused"):
                down=c.get("down",c.get("price",0));credit=c.get("credit",0)
                terms=(down,credit)
                if outcome=="refused" and prev_refusal==terms:
                    repeated.append(eid)
                    continue
                if repeated:
                    add(f"又有{len(repeated)}次相同條件的請求遭到拒絕。",*repeated)
                    repeated=[]
                if credit:
                    if down:
                        add(f"第{day}天，{a}開價：先付{down}，再欠{credit}。要拿回{item}，便得重新負債。",eid)
                    else:
                        add(f"第{day}天，{a}提出買回{item}。他要把整筆玉價都記成新債：{credit}。",eid)
                else:
                    add(f"第{day}天，{a}提出用{down}買回{item}。",eid)
                if prev_offer and down<prev_offer[0] and credit>prev_offer[1]:
                    add("這一次，現付的錢比上次少；要背的債，卻比上次多。",prev_offer_id,eid)
                prev_offer=terms
                prev_offer_id=eid
                if outcome=="refused":
                    add(f"{b}拒絕了。",eid)
                    prev_refusal=terms
                    continue
                # Verify actual settlement; no credit outcome inferred from intention.
                deltas=conn.execute("SELECT entity_type,entity_id,field,old_value,new_value FROM event_deltas WHERE event_id=?",(eid,)).fetchall()
                if ("object",obj,"rightful_owner_id",owner,actor) not in [tuple(d) for d in deltas]:
                    raise ValueError("purchase outcome lacks ownership settlement")
                if credit and ("relationship",f"{actor}:{owner}","debt_cents",0,credit) not in [tuple(d) for d in deltas]:
                    raise ValueError("purchase outcome lacks debt settlement")
                add(f"{b}答應了。{item}重新屬於{a}。"+(f"但他又欠了{b}一筆債。" if credit else ""),eid)
                if credit:
                    add(f"{item}回來了，債也回來了。",eid)
                if credit:
                    later=list(conn.execute("""SELECT e.event_id,d.old_value,d.new_value
                        FROM event_deltas d JOIN events e USING(event_id)
                        WHERE d.entity_type='relationship' AND d.entity_id=? AND d.field='debt_cents'
                        AND e.event_id>? AND e.type='repay'
                        AND NOT EXISTS (SELECT 1 FROM event_deltas x
                            WHERE x.entity_type='relationship' AND x.entity_id=d.entity_id AND x.field='debt_cents'
                            AND x.event_id>? AND x.event_id<d.event_id AND x.new_value>x.old_value)
                        ORDER BY e.event_id""",(f"{actor}:{owner}",eid,eid)))
                    if later:
                        add(f"後來，他又開始還錢。最後一筆還款之後，尚欠{later[-1][2]}。",*(r[0] for r in later))
                    else:
                        add("到這段世界紀錄結束，尚未見到這筆新債的還款。",eid)
        if repeated:
            add(f"又有{len(repeated)}次相同條件的請求遭到拒絕。",*repeated)
        if opening is None and all(t["outcome"]=="defer" for _,_,t in decisions):
            add("此後他暫緩決定，沒有提出買回，也沒有放棄。",*(d[0] for d in decisions))
        episodes.append({"actor":actor,"object":obj,"loss":loss,"paragraphs":out})
        if opening is not None:
            episodes[-1]["opening"] = opening
    return episodes
