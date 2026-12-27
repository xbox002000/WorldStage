"""Read-only extraction of consequential return attempts after ownership transfer.

The owner is the rightful owner, not the temporary holder. A matched action
establishes a sequence, not the actor's subjective motive. The reader retains
event IDs and never treats a profile or decision score as an inner monologue.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict


def extract(conn: sqlite3.Connection) -> list[dict]:
    events = {}
    for eid, ts, kind, parent, truth in conn.execute(
        "SELECT event_id,timestamp,type,parent_event_id,truth FROM events ORDER BY event_id"
    ):
        events[eid] = dict(id=eid, ts=ts, kind=kind, parent=parent, truth=json.loads(truth))
    deltas = defaultdict(list)
    transfers = defaultdict(list)
    for eid, et, obj, field, old, new in conn.execute(
        "SELECT event_id,entity_type,entity_id,field,old_value,new_value "
        "FROM event_deltas ORDER BY delta_id"
    ):
        deltas[eid].append((et, obj, field, old, new))
        if et == "object" and field == "rightful_owner_id" and old != new:
            transfers[obj].append((eid, old, new))

    witnesses = defaultdict(list)
    for eid, person in conn.execute("SELECT event_id,person_id FROM event_participants WHERE role='witness' ORDER BY person_id"):
        witnesses[eid].append(person)

    def possession(eid, obj, old, new):
        return ("object", obj, "owner_person_id", old, new) in deltas[eid]

    def linked(e, eid):
        return e["parent"] == eid or eid in (e["truth"].get("depends_on") or [])

    arcs = []
    for obj, moves in transfers.items():
        for i, (loss, former, owner) in enumerate(moves):
            if not former or not owner:
                continue
            until = moves[i + 1][0] if i + 1 < len(moves) else float("inf")
            loss_event = events[loss]
            window = [e for eid, e in events.items() if loss < eid < until]
            # Exact object and actor PLUS verified possession transition.
            attempts = [e for e in window if e["kind"] == "steal"
                        and e["truth"].get("actor") == former
                        and e["truth"].get("object") == obj
                        and e["truth"].get("victim") == owner
                        and possession(e["id"], obj, owner, former)]
            for attempt in attempts or [None]:
                aid = attempt["id"] if attempt else None
                resolution = next((e for e in window if attempt and e["id"] > aid
                    and e["kind"] == "accuse" and linked(e, aid)
                    and e["truth"].get("actor") == owner
                    and e["truth"].get("target") == former
                    and e["truth"].get("object") == obj
                    and e["truth"].get("outcome") == "caught"
                    and possession(e["id"], obj, former, owner)), None)
                rid = resolution["id"] if resolution else None
                recover_goal = next((e for e in window if attempt and e["id"] > aid
                    and (rid is None or e["id"] < rid)
                    and e["kind"] == "goal_change" and linked(e, aid)
                    and (e["truth"].get("actor"), e["truth"].get("target"),
                         e["truth"].get("object"), e["truth"].get("kind"), e["truth"].get("to"))
                        == (owner, former, obj, "recover", "formed")), None)
                holder, holder_ref = (former, aid) if attempt else (None, None)
                if attempt:
                    for e in window:
                        if e["id"] <= aid:
                            continue
                        for et, entity, field, old, new in deltas[e["id"]]:
                            if (et, entity, field) == ("object", obj, "owner_person_id"):
                                holder, holder_ref = new, e["id"]
                consequences = []
                for eid in (aid, rid):
                    if eid is None:
                        continue
                    for et, entity, field, old, new in deltas[eid]:
                        if (et == "person" and entity in (former, owner) and field == "emotion"
                                and old != new
                            or et == "relationship" and field == "trust"
                                and entity.endswith(":" + former)
                                and isinstance(old, (int, float))
                                and isinstance(new, (int, float)) and new < old):
                            consequences.append(dict(event=eid, entity=entity, field=field, old=old, new=new))
                # A prior pledge is context only if the parent names this exact pair and object.
                prior = events.get(loss_event["parent"])
                debt = None
                if prior and prior["kind"] == "jade_pledged" and loss_event["kind"] == "jade_settled":
                    p = prior["truth"]
                    if (p.get("actor"), p.get("target"), p.get("object")) == (former, owner, obj):
                        balance = loss_event["truth"].get("balance")
                        principal = p.get("principal")
                        repayments = [e for eid, e in events.items() if prior["id"] < eid < loss
                             and e["kind"] == "repay" and (e["truth"].get("actor"), e["truth"].get("target")) == (former, owner)]
                        if (isinstance(principal, int) and isinstance(balance, int)
                            and principal > 0 and 0 <= balance <= principal
                            and ("relationship", f"{former}:{owner}", "debt_cents", balance, 0) in deltas[loss]
                            and sum(e["truth"].get("amount_cents", 0) for e in repayments) == principal - balance):
                            debt = dict(principal=principal, balance=balance,
                                        pledge=prior["id"], repayments=[e["id"] for e in repayments])
                arcs.append(dict(object=obj, former=former, owner=owner,
                                 loss=loss_event, attempt=attempt, resolution=resolution,
                                 consequences=consequences, debt=debt,
                                 witnesses=witnesses[rid] if rid else [], recover_goal=recover_goal,
                                 final_holder=holder, final_holder_ref=holder_ref,
                                 observed_to_end=i + 1 == len(moves)))
    return arcs


def _day(event):
    day = event["ts"] // 1440 + 1
    return "零一二三四五六七八九十"[day] if day <= 10 else str(day)


def edition(conn: sqlite3.Connection, arcs: list[dict]) -> list[dict]:
    names = dict(conn.execute("SELECT id,name FROM people"))
    items = dict(conn.execute("SELECT id,name FROM objects"))
    profiles = {pid: json.loads(p) for pid, p in conn.execute("SELECT person_id,profile FROM character_profiles")}
    paragraphs = []
    def put(text, *refs):
        paragraphs.append(dict(text=text, sources=list(refs)))
    # Never fill missing story events. Report all matched chains, or an explicit absence.
    for arc in arcs:
        actor, owner, obj = arc["former"], arc["owner"], arc["object"]
        a, b, item = names[actor], names[owner], items[obj]
        loss, attempt, resolution, debt = (arc[k] for k in ("loss", "attempt", "resolution", "debt"))
        if not attempt:
            continue
        core = profiles.get(actor, {}).get("core", {})
        if core.get("wound"):
            put(f"{a}的往事：{core['wound']}。", f"profile:{actor}")
        if core.get("want"):
            put(f"{a}想要的，是{core['want']}。", f"profile:{actor}")
        if debt:
            paid = debt["principal"] - debt["balance"]
            percent = round(100 * paid / debt["principal"], 1)
            fraction = ("零一二三四五六七八九十"[int(percent)//10] + "成"
                        if paid * 10 % debt["principal"] == 0 else f"{percent:g}%")
            if debt["repayments"] and debt["balance"] > 0:
                put(f"{a}還了{len(debt['repayments'])}筆錢，才還掉原債的{fraction}。剩下的債，押著他的{item}。",
                    debt["pledge"], *debt["repayments"])
            if debt["balance"] > 0:
                put(f"第{_day(loss)}天，餘債勾銷。{item}從此歸{b}所有。", loss["id"])
            else:
                put(f"第{_day(loss)}天，{item}的所有權轉給{b}。", loss["id"])
        else:
            put(f"第{_day(loss)}天，原屬{a}的{item}轉歸{b}。", loss["id"])
        put(f"第{_day(attempt)}天，偷走{item}的，正是它從前的主人。{a}。", loss["id"], attempt["id"])
        if attempt["truth"].get("owner_noticed") is True:
            put(f"{b}發現了。", attempt["id"])
        if resolution:
            witness_names = "、".join(names[p] for p in arc["witnesses"] if p in names)
            front = f"在{witness_names}面前，" if witness_names else ""
            put(f"{front}{b}當面指控{a}。人贓俱獲，{item}回到{b}手中。", resolution["id"])
            ashamed = next((c for c in arc["consequences"] if c["field"] == "emotion" and c["entity"] == actor and c["new"] == "ashamed"), None)
            if ashamed:
                put(f"{a}感到羞愧。", ashamed["event"])
            others = [c for c in arc["consequences"] if c["field"] == "trust" and c["event"] == resolution["id"] and c["entity"] != f"{owner}:{actor}"]
            if others:
                affected = "、".join(names.get(c["entity"].split(":")[0], c["entity"].split(":")[0]) for c in others)
                put(f"{affected}都不再像此前那樣信任他。", resolution["id"])
                if debt and debt["balance"] > 0:
                    put("債是清了。信任卻少了。", loss["id"], resolution["id"])
        else:
            goal = arc["recover_goal"]
            if goal:
                put(f"{b}有了新的目標：找回{item}。", goal["id"])
            if arc["observed_to_end"] and arc["final_holder"] == actor:
                put(f"直到觀察期結束，{item}仍在{a}手裡。", arc["final_holder_ref"])
            else:
                put("這段事件尚未找到與偷竊直接相連的指控追回結局。", attempt["id"])
    return paragraphs
