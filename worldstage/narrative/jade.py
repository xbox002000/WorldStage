"""A short, read-only edition of the first contest. Same editor for both scenarios."""
from __future__ import annotations

from worldstage.world.profiles import profile

PAIR = {"jun", "ming"}


def _n(num):
    return "零一二三四五六七八九十"[int(num)] if 0 <= num <= 10 and int(num) == num else str(num)


def edition(conn, events):
    names = dict(conn.execute("SELECT id,name FROM people"))
    topics = dict(conn.execute("SELECT * FROM content_topics"))
    # Keep a source list per paragraph. Never infer an action from a later score.
    eps = [[], [], []]

    def put(i, text, *refs):
        eps[i].append({"text": text, "sources": list(refs)})

    def first(kind):
        return next((e for e in events if e["type"] == kind), None)

    hero = profile(conn, "jun")
    put(0, f"秦硯舟是{hero.background['education']}。{hero.background['family']}。", "profile:jun")
    call = next((e for e in events if e["type"] == "intervention" and e["truth"]["target"] == "chief_disciple"), None)
    due = int(call["truth"]["params"]["day"]) if call else None
    loan = first("jade_pledged")
    if loan:
        put(0, "債主就在青雲門裡，叫林嘯。\n\n秦家的玉佩押到第八天清晨。到時只要還欠一文，玉就姓林了。", loan["event_id"])
    campaigns = [e for e in events if e["type"] == "campaign"]
    ally = next((e["truth"]["target"] for e in campaigns if e["truth"]["actor"] in PAIR
                 and e["truth"]["endorsed"] and e["truth"]["target"] not in PAIR), None)
    vote = first("succession")
    ballot = vote["truth"] if vote else {}
    winner = ballot.get("winner")
    council = first("succession_council")
    choice = first("jade_choice")
    late = loan and due is not None and due > loan["truth"]["due_day"]
    said = set()
    promises = {}
    for e in events:
        t, k, eid = e["truth"], e["type"], e["event_id"]
        a, b = t.get("actor"), t.get("target")
        day = e["timestamp"] // 1440
        i = 2 if vote and eid >= vote["event_id"] else int(due is not None and day >= due - 1)
        if e is call:
            put(0, f"青雲門要重選首席弟子。第{_n(due + 1)}天開票。", eid)
            if late:
                put(0, "等到開票，玉佩早已過了贖期。", loan["event_id"], eid)
            elif loan and due == loan["truth"]["due_day"]:
                put(0, "秦硯舟選上，便能拿首席的津貼還債。還有一條路，得等他和林嘯都出來爭，才能走。", loan["event_id"], eid)
        elif k == "misplace" and a == "jun":
            put(i, f"第{_n(day + 1)}天，秦硯舟把玉佩落下了。", eid)
        elif k == "find" and a == "jun" and t.get("own"):
            put(i, "玉佩是他自己找回來的。", eid)
        elif k == "repay" and (a, b) == ("jun", "ming"):
            put(i, "秦硯舟還了林嘯一筆錢。" + ("還沒還清。" if t["left_cents"] else ""), eid)
        elif k == "campaign" and a in PAIR:
            ok = t["endorsed"]
            if b == ally or b in PAIR:
                key = (a, b, ok)
                if key not in said:
                    previous = promises.get(b)
                    if previous and previous[0] != a:
                        response = "這一回，" + names[b] + ("也答應了。" if ok else "沒答應。")
                        put(i, f"{names[b]}已經應過{names[previous[0]]}。{names[a]}也來討這一票。" + response, previous[1], eid)
                    else:
                        again = "又" if (a, b, False) in said else ""
                        put(i, f"{names[a]}{again}向{names[b]}討一票。" + ("對方應了。" if ok else "沒討到。"), eid)
                    if ok:
                        promises[b] = (a, eid)
                    said.add(key)
            elif a == "jun" and not ok and "miss" not in said:
                put(i, "秦硯舟找同門求一票，碰了壁。", eid)
                said.add("miss")
        elif k == "praise" and a == "jun" and "praise" not in said:
            put(i, "掌門當眾誇了秦硯舟。", eid)
            said.add("praise")
        elif k == "succession_pledge" and a in PAIR:
            put(i, f"{names[a]}說：「{t['line']}」", eid)
        elif e is council:
            fav = t["favoured"]
            if fav in PAIR:
                put(1, f"長老議過，看好的是{names[fav]}。", eid)
            elif not fav:
                put(1, "長老議到最後，誰也沒說看好誰。", eid)
            if "jun" in t["candidates"] and "jun" in promises:
                p, source = promises["jun"]
                put(1, f"可秦硯舟答應過{names[p]}的那一票，明早要投給誰？", source, eid)
            if loan and due == loan["truth"]["due_day"] and PAIR <= set(t["candidates"]) and choice:
                put(1, "依約，秦硯舟現在只要退選，把自己那一票給林嘯，便能拿回玉佩，家債也一筆勾銷。留下來，輸了就得交出整塊玉。", loan["event_id"], eid)
        elif e is choice:
            put(2, t["text"], eid)
        elif k == "jade_settled":
            put(i, t["text"], eid)
        elif e is vote:
            votes = t["votes"]
            if (not choice or choice["truth"]["action"] != "withdraw") and "jun" in votes:
                pick = votes["jun"]
                who = "自己" if pick == "jun" else names[pick] if pick in PAIR or pick == ally else "另一名弟子"
                put(2, f"秦硯舟把票投給了{who}。", eid)
            if ally in votes and winner in PAIR and votes[ally] in PAIR:
                put(2, f"{names[ally]}投給了{names[votes[ally]]}。", eid)
            victor = names[winner] if not ally or winner in PAIR or winner == ally else "另一名弟子"
            if len(t["candidates"]) > 1 and all(v == 1 for p, v in t["tally"].items() if p != winner):
                put(2, f"{_n(len(votes))}人投票。除了" + victor + "，其餘爭首席的人各得一票。", eid)
            put(2, f"{victor}得了{_n(t['tally'][winner])}票，坐上首席之位。", eid)
        elif i == 2 and k == "steal" and t.get("victim") in PAIR:
            put(2, f"第{_n(day + 1)}天，有人從{names[t['victim']]}身上偷走了那枚玉佩。", eid)
        elif i == 2 and k == "goal_change" and t.get("kind") == "leave_job" and a == "jun" and t["to"] == "formed":
            put(2, f"到了第{_n(day + 1)}天，秦硯舟想{t['text']}。", eid)
        elif i == 2 and k == "talk" and {a, b} == PAIR and t.get("tone") == "warm" and t.get("topic") in topics and a not in said:
            topic = topics[t["topic"]]
            put(2, f"第{_n(day + 1)}天，{names[a]}找{names[b]}說話，談的是{topic}。", eid)
            said.add(a)
    return eps


def markdown(eps):
    out = []
    for num, ep in enumerate(eps, 1):
        out.append(f"## 第 {num} 集")
        out.extend(p["text"] for p in ep)
        if not ep:
            out.append("這一集沒有足夠的事可講。")
    return "\n\n".join(out) + "\n"
