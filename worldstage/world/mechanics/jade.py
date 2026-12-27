"""Optional Jianghu scenario. A creditor holds a lien and a standing offer, not the ballot.

Only the two original candidates can invoke the clause, between council and vote.
The normal loan balance, campaign, roll, promises and faction vote are authoritative.
"""
from __future__ import annotations

import json

from worldstage.agent.volition import VolitionDecider, need
from worldstage.contracts.mechanic import MechanicSpec, NarrativeMechanicPack
from worldstage.world.attention import var, world_seed
from worldstage.world.domains.factions import _idx, _pid, members
from worldstage.world.events import Change, EventSpec, MemorySpec, apply_event
from worldstage.world.intent import Intent
from worldstage.world.mechanics.base import Mechanic
from worldstage.world.profiles import profile
from worldstage.world.state import WorldError

PACK = NarrativeMechanicPack("jade_v1", [MechanicSpec("jade_v1", "constraint", "jun")])
SEAT, JADE, DEBTOR, LENDER = "chief_disciple", "watch_jun", "jun", "ming"
DUE = 7  # zero-based day
PAIR = "jun:ming"


def _balance(conn):
    return conn.execute("SELECT debt_cents FROM relationships WHERE actor_id='jun' AND target_id='ming'").fetchone()[0]


def _jade(conn):
    return conn.execute("SELECT * FROM objects WHERE id=?", (JADE,)).fetchone()


def _event(conn, kind):
    row = conn.execute("SELECT event_id,truth FROM events WHERE type=? ORDER BY event_id DESC LIMIT 1", (kind,)).fetchone()
    return (row[0], json.loads(row[1])) if row else (None, {})


def _record(conn, now, kind, parent, data, text, changes):
    return apply_event(conn, EventSpec(
        timestamp=now, type=kind, trigger_type="mechanic", importance=0.8, parent_event_id=parent,
        truth={"actor": DEBTOR, "target": LENDER, "seat": SEAT, "object": JADE, "text": text, **data},
        participants=[(DEBTOR, "debtor"), (LENDER, "creditor")], changes=changes,
        memories=[MemorySpec(p, text, 1.0) for p in (DEBTOR, LENDER)]))


def _open(conn):
    jade = _jade(conn)
    if (not jade or jade["status"] != "normal" or jade["owner_person_id"] != DEBTOR
            or jade["rightful_owner_id"] != DEBTOR or _balance(conn) or jade["value_cents"] <= 0):
        raise WorldError("jade_v1 needs unencumbered jade and a fresh account")
    principal = jade["value_cents"]
    text = ("秦硯舟家的債主是林嘯。玉佩押到第八天清晨。若當日開票且兩人都爭首席，議事後秦可退選，把票給林，換回玉佩，餘債全免。"
            "當日秦當選就由首席津貼代償。屆時仍欠一文，整塊玉便歸林嘯。")
    _record(conn, 0, "jade_pledged", _event(conn, "mechanic")[0],
            {"principal": principal, "due_day": DUE}, text, [
                Change("relationship", PAIR, "debt_cents", delta=principal),
                Change("object", JADE, "owner_person_id", value=None),
                Change("object", JADE, "status", value="pledged")])


def _eligible(conn, council):
    seat = conn.execute("SELECT * FROM seats WHERE seat_id=?", (SEAT,)).fetchone()
    if (not seat or seat["status"] != "vacant" or seat["decide_by"] != DUE or council.get("seat") != SEAT
            or council.get("eve_of") != DUE or _jade(conn)["status"] != "pledged" or not _balance(conn)
            or _event(conn, "jade_choice")[0]):
        return False
    return all(p in council["candidates"] and p in members(conn, seat["faction_id"])
               and var(conn, f"cand.{p}") == 1 for p in (DEBTOR, LENDER))


def _choose(conn, now, council):
    # Only promises made directly to the debtor, his own word and the public council.
    # A promise may have gone stale. Do not peek at how its maker will vote.
    promises = {}
    for eid, raw in conn.execute("SELECT event_id,truth FROM events WHERE type='campaign' ORDER BY event_id"):
        t = json.loads(raw)
        if t["actor"] == DEBTOR and t["endorsed"] and t["seat"] == SEAT and t["target"] not in council["candidates"]:
            promises[t["target"]] = eid
    values = profile(conn, DEBTOR).values
    promised = _pid(conn, var(conn, "vote.jun"))
    favoured = council["favoured"]
    safe = (values["family"] + values["security"]) / 2 + 0.5 * need(conn, DEBTOR) + 0.25 * (promised == LENDER)
    stand = values["fairness"] + 0.45 * bool(promises) + 0.4 * (favoured == DEBTOR) + 0.2 * (promised not in (None, LENDER))
    scores = {"withdraw": round(safe, 4), "stand": round(stand, 4)}
    options = [(s, Intent(DEBTOR, k, LENDER, reason="jade_v1")) for k, s in scores.items()]
    return VolitionDecider(world_seed(conn)).pick(options, DEBTOR, now), {
        "scores": scores, "promises": promises, "own_word": promised, "favoured": favoured}


def _release(conn, owner):
    return [Change("relationship", PAIR, "debt_cents", delta=-_balance(conn)),
            Change("object", JADE, "status", value="normal"),
            Change("object", JADE, "owner_person_id", value=owner),
            Change("object", JADE, "rightful_owner_id", value=owner)]


def _decide(conn, now, intent, reasons):
    eid, council = _event(conn, "succession_council")
    if (now != DUE * 1440 or not _eligible(conn, council) or intent.actor != DEBTOR or intent.target != LENDER
            or intent.action not in ("withdraw", "stand")):
        raise WorldError("ineligible jade ballot")
    changes = []
    if intent.action == "withdraw":
        changes = _release(conn, DEBTOR) + [Change("var", "cand.jun", "value", delta=-1)]
        diff = _idx(conn, LENDER) - var(conn, "vote.jun")
        if diff:
            changes.append(Change("var", "vote.jun", "value", delta=diff))
        text = "秦硯舟撤下自己的名字，把票給了林嘯。欠款一筆勾銷，玉佩退回。"
    else:
        text = "秦硯舟留下自己的名字。玉佩還押著。"
    _record(conn, now, "jade_choice", eid, {**reasons, "action": intent.action, "balance": _balance(conn),
            "contract": _event(conn, "jade_pledged")[0]}, text, changes)


def _settle(conn, now, cause, winner):
    if _jade(conn)["status"] != "pledged":
        return
    due = _balance(conn)
    owner = DEBTOR if not due or winner == DEBTOR else LENDER
    changes = _release(conn, owner)
    if not due:
        text = "家債已清，玉佩退還秦硯舟。"
    elif owner == DEBTOR:
        changes.append(Change("person", LENDER, "money_cents", delta=due))
        text = "首席的津貼直接付給了林嘯。秦硯舟還清了債，取回玉佩。"
    else:
        text = "餘債勾銷。那塊玉佩從此歸林嘯所有。"
    _record(conn, now, "jade_settled", cause, {"owner": owner, "balance": due, "winner": winner,
            "contract": _event(conn, "jade_pledged")[0], "choice": _event(conn, "jade_choice")[0]}, text, changes)


class Jade(Mechanic):
    def bias(self, conn, actor, now, scored):
        if actor not in (DEBTOR, LENDER) or now >= DUE * 1440 or _jade(conn)["status"] != "pledged":
            return scored
        # The stipend and the chance to bargain matter only until one is on the ballot.
        if var(conn, f"cand.{actor}") or not _balance(conn):
            return scored
        boost = 0.5 * (profile(conn, actor).values["family"] if actor == DEBTOR else profile(conn, actor).values["ambition"])
        return [(s + boost if it and it.action == "campaign" else s, it) for s, it in scored]

    def on_dawn(self, conn, day):
        if day == 0:
            _open(conn)
        if day != DUE or _jade(conn)["status"] != "pledged":
            return
        now = day * 1440
        seat = conn.execute("SELECT status,decide_by FROM seats WHERE seat_id=?", (SEAT,)).fetchone()
        if not seat or tuple(seat) != ("vacant", day):
            _settle(conn, now, _event(conn, "jade_pledged")[0], None)
            return
        _, council = _event(conn, "succession_council")
        if _eligible(conn, council):
            _decide(conn, now, *_choose(conn, now, council))

    def after_event(self, conn, event_id):
        row = conn.execute("SELECT timestamp,type,truth FROM events WHERE event_id=? AND type IN "
                           "('repay','succession','seat_put_off')", (event_id,)).fetchone()
        if row and _jade(conn)["status"] == "pledged":
            now, kind, raw = row
            t = json.loads(raw)
            if kind == "repay" and not _balance(conn):
                _settle(conn, now, event_id, None)
            elif kind != "repay" and t.get("seat") == SEAT and now == DUE * 1440:
                _settle(conn, now, event_id, t.get("winner"))
