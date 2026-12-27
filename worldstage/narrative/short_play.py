"""Read-only, deliberately narrow cuts for the reciprocal gifts scenario.

The camera can show more than the characters know. Build a prefix of evidence
first, then render two edits of that prefix. Nothing is fed back to the world.
"""
from copy import copy
import json

from worldstage.world.mechanics.gifts import known_gifts

JADE = "watch_jun"
BAG = "wallet_ming"
PAIR = ("jun", "ming")


class Missing(Exception):
    pass


class Evidence:
    def __init__(self, conn):
        self.conn = conn
        self.rows = [(i, ts, k, place, json.loads(raw)) for i, ts, k, place, raw in
                     conn.execute("SELECT event_id,timestamp,type,location_id,truth FROM events ORDER BY event_id")]
        self.refs = {}

    def need(self, key, kind, why, *, after=0, before=None, seen=(), place=None, check=None, **values):
        for i, ts, k, loc, t in self.rows:
            if k != kind or i <= after or (before is not None and i >= before):
                continue
            if place and loc != place or not all(t.get(f) == v for f, v in values.items()):
                continue
            if check and not check(t):
                continue
            mem = dict(self.conn.execute("""
                SELECT observer_id,memory_id FROM memories
                WHERE event_id=? AND about_event_id=? AND source_type='direct_observation'
                  AND confidence>=0.8 AND created_at=? ORDER BY memory_id""", (i, i, ts)))
            if not set(seen) <= mem.keys():
                continue
            self.refs[key] = dict(event=i, timestamp=ts, type=k, location=loc, direct=mem)
            return i, t
        raise Missing(why)

    def delta(self, eid, obj, old, new, field="owner_person_id", entity="object"):
        if not self.conn.execute("""
            SELECT 1 FROM event_deltas WHERE event_id=? AND entity_type=? AND entity_id=?
            AND field=? AND old_value IS ? AND new_value IS ?""", (eid, entity, obj, field, old, new)).fetchone():
            raise Missing("缺少實際交割或清償紀錄")

    def gift(self, key, obj, donor, recipient, before):
        i, _ = self.need(key, "backstory", "缺少親歷贈與", before=before, seen=PAIR,
                         object=obj, actor=donor, target=recipient, check=lambda t:t.get("kind")=="gift")
        for person in PAIR:
            if not any(g == i for g, _, _ in known_gifts(self.conn, person, before, self.refs[key]["timestamp"])):
                raise Missing("贈與的權屬或親知不足")
        return i


def foundation(e):
    loss, t = e.need("loss", "jade_settled", "未失去受贈的玉佩", seen=PAIR,
                     actor="jun", target="ming", object=JADE, owner="ming")
    pledge, p = e.need("pledge", "jade_pledged", "沒有可核對的抵押條件", before=loss, seen=PAIR,
                       actor="jun", target="ming", object=JADE, due_day=7, seat="chief_disciple",
                       check=lambda q:q["principal"]>0)
    if t["contract"] != pledge or e.refs["loss"]["timestamp"] != 7*1440:
        raise Missing("清償不屬於這份合約或未在第八日發生")
    e.gift("jade", JADE, "ming", "jun", pledge)
    if e.refs["jade"]["location"] != "qingyun":
        raise Missing("贈玉地點不符")
    e.delta(pledge, JADE, "jun", None)
    e.delta(loss, JADE, "jun", "ming", "rightful_owner_id")
    e.delta(loss, JADE, None, "ming")
    e.delta(loss, "jun:ming", t["balance"], 0, "debt_cents", "relationship")
    balance = p["principal"]
    ids = []
    for i, _, k, _, r in e.rows:
        if pledge < i < loss and k == "repay" and (r["actor"], r["target"]) == PAIR:
            key = "pay" + str(len(ids))
            e.need(key, "repay", "缺少本人還款記憶", after=i-1, before=i+1, seen=PAIR, place="market")
            e.delta(i, "jun:ming", balance, r["left_cents"], "debt_cents", "relationship")
            balance = r["left_cents"]
            ids.append(key)
    if not ids or balance != t["balance"] or balance <= 0:
        raise Missing("餘額無法逐筆核對")
    return loss, t, p["principal"], " ".join(["pledge", *ids])


def mistaken(e, loss, t, principal, ledger):
    vote, v = e.need("stand", "jade_choice", "沒有留下參選並失玉的抉擇", before=loss, seen=PAIR,
                     actor="jun", target="ming", action="stand", object=JADE, favoured="jun",
                     contract=t["contract"], balance=t["balance"])
    if t["choice"] != vote or "withdraw" not in v["scores"]:
        raise Missing("沒有可退出的選擇")
    council, _ = e.need("council", "succession_council", "沒有議事支持", before=vote, seen=PAIR,
                        seat="chief_disciple", favoured="jun", faction="qingyun")
    e.need("vote", "succession", "沒有只得自己一票的落差", after=vote, before=loss, seen=PAIR,
           seat="chief_disciple", winner=t["winner"], faction="qingyun",
           check=lambda q: council in q["eve"] and q["winner"]!="jun" and q["tally"]["jun"]==1
           and [who for who, whom in q["votes"].items() if whom=="jun"]==["jun"])
    bag = e.gift("bag", BAG, "jun", "ming", t["contract"])
    lost, _ = e.need("drop", "misplace", "回禮未遺失", after=loss, place="qingyun",
                     object=BAG, actor="ming", rightful_owner="ming")
    found, f = e.need("pickup", "take", "沒有觀眾獨知的拾取", after=lost, object=BAG, place="qingyun",
                      rightful_owner="ming", witnessed=False, check=lambda q:q["actor"] not in PAIR)
    e.delta(lost, BAG, "ming", None)
    e.delta(found, BAG, None, f["actor"])
    name = e.conn.execute("SELECT name FROM people WHERE id=?", (f["actor"],)).fetchone()[0]
    notice, _ = e.need("guess", "notice_missing", "無相符的錯認", after=found, actor="ming",
                       suspect="jun", suspect_guilty=False, loss_event=lost, object=BAG)
    charge, _ = e.need("charge", "accuse", "沒有當面錯控", after=notice, seen=PAIR, actor="ming",
                       target="jun", object=BAG, outcome="false", place="market",
                       check=lambda q: notice in q["depends_on"] and q["claim"]["act"]=="take")
    denial = e.conn.execute("""SELECT memory_id FROM memories WHERE event_id=? AND observer_id='ming'
        AND source_id='jun' AND source_type='told_by' AND belief='秦硯舟沒有拿走錢袋'""", (charge,)).fetchone()
    if not denial:
        raise Missing("沒有當場否認")
    e.refs["charge"]["denial_memory"] = denial[0]
    e.need("clear", "goal_change", "無洗清冤屈的後續目標", after=charge, actor="jun", target="ming",
           cause_event=charge, seen=("jun",), to="formed", check=lambda q:q["kind"]=="clear_name")
    if bag <= e.refs["jade"]["event"] or e.refs["bag"]["location"] != "qingyun":
        raise Missing("互贈順序不同")
    b = t["balance"]
    return {
        "chronological": [
            (7, "jade bag", "青雲門。林嘯把玉佩送給秦硯舟。切近景，秦硯舟把錢袋送給林嘯。"),
            (17, ledger, f"市集，還款特寫。旁白「秦家欠林嘯 {principal:,}，押的是那塊玉。到開票前，還欠 {b:,}。」"),
            (30, "council pledge stand", "青雲門議事，看好秦硯舟接任首席。秦硯舟（心聲）「退選，把票給林嘯，玉就還我，債也免了。爭首席，輸了就得拿玉抵債。」"),
            (41, "stand vote loss", "秦硯舟「我不退。」開票圖上，秦名下只有他自己那一票。首席落選。畫面疊字「餘債勾銷，玉佩歸林」。"),
            (49, "drop pickup", f"青雲門。林嘯落下錢袋。鏡頭留在錢袋上。稍後，{name}拾起，沒人瞧見。"),
            (57, "guess charge", "林嘯發現錢袋不見，懷疑秦。切市集。林嘯「秦硯舟，是你拿走了錢袋。」"),
            (65, "bag charge clear", "秦硯舟「我沒拿。」閃回送出錢袋。秦硯舟（心聲）「我要怎麼向林嘯證明清白？」")],
        "play": [
            (3, "charge", "市集。林嘯「錢袋，是你拿的。」"),
            (10, "jade bag", "倒回青雲門。手部近鏡。林嘯「玉給你。」秦硯舟「那這錢袋，送你。」"),
            (22, ledger+" council stand", f"玉抵秦家債。市集還款，疊字 {principal:,} → {b:,}。切議事，看好秦。秦硯舟（心聲）「退選，票給林嘯。債清，玉還我。」"),
            (32, "council stand pledge", "玉佩滿框。秦硯舟（心聲）「要爭首席，輸了，玉就歸他。」停一拍。秦硯舟「我不退。」"),
            (41, "vote loss", "開票。秦硯舟名下一票。放大投票人，也是秦硯舟。落選。欠款歸零。玉落在林嘯手裡。"),
            (50, "drop pickup guess", f"青雲門。林嘯遺下錢袋。稍後，{name}拾起，無人看見。林發覺失物，疑心秦。"),
            (57, "charge bag", "接回市集。秦硯舟「我沒拿。」疊回他送出錢袋的手。"),
            (65, "bag clear charge pickup", f"秦硯舟（心聲）「我送你，你看得見。我沒拿，要怎麼證明給你看？」切回{name}拾起的手。黑。")],
    }


def witnessed(e, loss, t, principal, ledger):
    offer, r = e.need("bid", "loss_decision", "沒有全額賒回被拒的事件", after=loss, seen=PAIR,
                      actor="jun", target="ming", object=JADE, loss=loss, selected="offer", outcome="refused",
                      check=lambda q: q["consent"]["actor"]=="ming" and not q["consent"]["accepted"]
                      and q["context"]["down"]==0 and q["context"]["credit"]==q["context"]["price"]>0
                      and "abandon" in q["alternatives"])
    theft, _ = e.need("theft", "steal", "沒有本人目擊的同物失竊", after=offer, seen=PAIR,
                      object=JADE, actor="jun", victim="ming", owner_noticed=True, place="qingyun")
    if e.refs["bid"]["timestamp"]//1440 != 7 or e.refs["theft"]["timestamp"]//1440 != 8:
        raise Missing("未形成當日遭拒、隔日失竊的時間對照")
    e.delta(theft, JADE, "ming", "jun")
    e.need("recover", "goal_change", "未形成同物追索", after=theft, seen=("ming",), actor="ming",
           target="jun", object=JADE, cause_event=theft, to="formed", check=lambda q:q["kind"]=="recover")
    b, price = t["balance"], r["context"]["credit"]
    if not 0 < b < principal or price <= b:
        raise Missing("沒有已還款卻要多欠的代價差")
    return {
        "chronological": [
            (7, "jade", "青雲門。特寫，玉佩從林嘯手裡到了秦硯舟手裡。林嘯「這玉送你。」"),
            (16, ledger, f"切市集還款。旁白「秦家欠林嘯 {principal:,}，押上這塊玉。秦硯舟還了 {principal-b:,}。」"),
            (25, ledger+" loss", f"第八天清晨。欠款由 {b:,} 變成零。旁白「餘債抵清，原本屬於他的玉佩歸了林嘯。」"),
            (35, "loss bid", f"玉佩特寫。秦硯舟（心聲）「就此放手，債就清了。買回這塊玉，我還得再欠他 {price:,}。」"),
            (44, "bid", "切回兩人。秦硯舟「我要把玉買回來。今天不付現，全數記成新債，行嗎？」林嘯「不行。」"),
            (54, "theft", "第九天，青雲門。近景，秦硯舟從林嘯那裡偷走玉佩。鏡頭拉開。林嘯親眼看見了。"),
            (65, "jade theft recover", "回放當初送玉。林嘯（心聲）「那塊玉是我送他的。如今他偷走了，我要怎麼拿回來？」")],
        "play": [
            (3, "bid", f"秦硯舟「再記我 {price:,}。」"),
            (12, "loss bid", "林嘯「今早就清了。不要玉，你一文也不欠。」秦硯舟「我要玉。這筆記我名下。」"),
            (20, "jade", "倒回青雲門。近鏡，林嘯的手。林嘯「這塊玉，送你。」玉佩交到秦硯舟手上。"),
            (30, ledger+" loss", f"同一塊玉，押了秦家 {principal:,} 的債。市集還款 {principal-b:,}。第八天清晨，畫面疊字「玉歸林嘯，抵 {b:,}」。"),
            (41, "bid loss", f"接回開價。林嘯「抵了 {b:,}。你倒要欠我 {price:,}？」秦硯舟「今天不付現。全記帳。」"),
            (46, "bid", "只留林嘯的聲音。「不賣。」切黑。"),
            (55, "jade theft", "第九天，青雲門。同一個近鏡。秦硯舟從林嘯那裡偷走了玉佩。"),
            (65, "theft recover jade", "反打。林嘯看見了。林嘯（心聲）「頭一回，是我給他的。」閃回送玉。「我送出去的玉，得怎麼跟他討回來？」")],
    }


def select(conn):
    e = Evidence(conn)
    try:
        args = foundation(e)
    except Missing as exc:
        return dict(rejected=[str(exc)])
    errors = []
    for cut in (witnessed, mistaken):
        test = copy(e)
        test.refs = e.refs.copy()
        try:
            edits = cut(test, *args)
        except Missing as exc:
            errors.append(str(exc))
            continue
        result = dict(dramatized=True, pattern=cut.__name__, evidence=test.refs,
                      cutoff=max(r["event"] for r in test.refs.values()))
        for version, rows in edits.items():
            start = 0
            result[version] = []
            for stop, keys, line in rows:
                result[version].append(dict(start=start, end=stop, text=line,
                    sources=[test.refs[key]["event"] for key in keys.split()]))
                start = stop
        return result
    return dict(rejected=errors)


def render(rows):
    return "戲劇化演繹（dramatized）｜秒數為估計，台詞、心聲與鏡位均為改編。\n\n" + "\n\n".join(
        f'{s["start"]:02}–{s["end"]:02} 秒　{s["text"]}' for s in rows) + "\n"
