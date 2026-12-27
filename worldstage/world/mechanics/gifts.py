"""Opt-in Jianghu prehistory. Gifts change both title and possession before day one."""
import json
from types import SimpleNamespace

from worldstage.world.content import build_content_world, jianghu_drama
from worldstage.world.events import Change, EventSpec, MemorySpec, apply_event
from worldstage.world.profiles import profile
from worldstage.world.state import WorldError

GIFTS = (("watch_jun", "ming", "jun"), ("wallet_ming", "jun", "ming"))


def build_gift_world(conn, seed):
    # Start at the instant before the gifts. Never edit the shared content module.
    donors = {obj: donor for obj, donor, _ in GIFTS}
    objects = [(obj, label, donors.get(obj, owner), value, tags)
               for obj, label, owner, value, tags in jianghu_drama.OBJECTS]
    content = SimpleNamespace(**{**vars(jianghu_drama), "OBJECTS": objects})
    build_content_world(conn, seed, "jianghu_drama_v1", content)
    for obj, donor, recipient in GIFTS:
        _give(conn, obj, donor, recipient)


def _give(conn, obj, donor, recipient):
    people = {pid: (name, here) for pid, name, here in conn.execute("SELECT id,name,location_id FROM people")}
    row = conn.execute("SELECT name FROM objects WHERE id=? AND status='normal' AND rightful_owner_id=? "
                       "AND owner_person_id=?", (obj, donor, donor)).fetchone()
    if not row or donor == recipient or people[donor][1] != people[recipient][1]:
        raise WorldError("a gift requires its owner, the object and a recipient together")
    text = f"{people[donor][0]}把{row[0]}送給了{people[recipient][0]}。"
    apply_event(conn, EventSpec(
        timestamp=0, type="backstory", trigger_type="rule", location_id=people[donor][1],
        truth={"kind": "gift", "actor": donor, "target": recipient, "object": obj, "text": text},
        participants=[(donor, "donor"), (recipient, "recipient")],
        changes=[Change("object", obj, key, value=recipient) for key in ("owner_person_id", "rightful_owner_id")],
        memories=[MemorySpec(pid, text, 1.0) for pid in (donor, recipient)]))


def known_gifts(conn, actor, before, now):
    """Only the actor's own direct experience. A statement alone cannot confer title."""
    for eid, raw, mid in conn.execute("""
        SELECT e.event_id,e.truth,m.memory_id FROM events e
        JOIN memories m ON m.event_id=e.event_id AND m.about_event_id=e.event_id
        JOIN event_participants p ON p.event_id=e.event_id AND p.person_id=m.observer_id
        WHERE e.type='backstory' AND json_extract(e.truth,'$.kind')='gift'
          AND e.event_id < ? AND e.timestamp<=? AND m.created_at=e.timestamp
          AND m.observer_id=? AND m.source_type='direct_observation' AND m.confidence>=0.8
          AND EXISTS (SELECT 1 FROM event_participants d WHERE d.event_id=e.event_id
                      AND d.role='donor' AND d.person_id=json_extract(e.truth,'$.actor'))
          AND EXISTS (SELECT 1 FROM event_participants r WHERE r.event_id=e.event_id
                      AND r.role='recipient' AND r.person_id=json_extract(e.truth,'$.target'))
          AND m.belief=json_extract(e.truth,'$.text')
          AND ((p.role='recipient' AND m.observer_id=json_extract(e.truth,'$.target'))
            OR (p.role='donor' AND m.observer_id=json_extract(e.truth,'$.actor')))
        ORDER BY e.event_id,m.memory_id""", (before, now, actor)):
        t = json.loads(raw)
        if t["actor"] == t["target"]:
            continue
        fields = {r[0] for r in conn.execute("""
            SELECT field FROM event_deltas WHERE event_id=? AND entity_type='object'
              AND entity_id=? AND old_value=? AND new_value=?""", (eid, t["object"], t["actor"], t["target"]))}
        if {"owner_person_id", "rightful_owner_id"} <= fields:
            yield eid, mid, t


def meaning(conn, actor, obj, loss, now):
    """Signed appraisal, not a fixed retrieval bonus. Only the recipient's side of the relation."""
    for eid, mid, t in known_gifts(conn, actor, loss, now):
        if t["object"] != obj or t["target"] != actor:
            continue
        donor = t["actor"]
        row = conn.execute("SELECT trust,affection FROM relationships WHERE actor_id=? AND target_id=?",
                           (actor, donor)).fetchone()
        p = profile(conn, actor)
        if row is None or not p or "fairness" not in p.values:
            return None
        trust, affection = row
        fairness = p.values["fairness"]
        return dict(event=eid, memory=mid, donor=donor, object=obj, trust=trust, affection=affection,
                    fairness=fairness, adjustment=round(fairness * (trust + affection) / 2, 6))
    return None
