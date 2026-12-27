from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from collections import Counter
from typing import Protocol

from worldstage.world.events import Change, EventSpec, apply_event
from worldstage.world.intent import Intent, intent_sort_key, validate
from worldstage.world.rng import rng as make_rng
from worldstage.world.rules import resolve
from worldstage.world.state import WorldError

DAY = 1440
DECISION_SLOTS = (730, 1090, 1270)  # after arrivals at cafe, park and home
UPKEEP_SLOT = 1439
JITTER_MAX = 25  # minutes: people never act on the dot
PRELUDE = ("backstory", "mechanic", "awakening")  # set-up events that may precede a day without being part of one
# a night's sleep: anger and shame settle into unease, lighter feelings pass (social.exchange)
OVERNIGHT = {"angry": "uneasy", "ashamed": "uneasy", "scared": "uneasy", "embarrassed": "calm", "uneasy": "calm",
             "hurt": "calm", "happy": "calm", "relieved": "calm"}
FADE = 0.02  # social.exchange: a night apart moves trust and affection this share of the way to indifference
MISPLACE_RATE = 0.06  # chance per carried item per departure, times the person's absent_minded trait


class Decider(Protocol):
    def decide(self, conn: sqlite3.Connection, actor: str, now: int) -> Intent | None: ...


class Simulation:
    """Event-driven day loop. Scheduled actions are rules; social choices go to a tiered decider.

    Every day ends with a `day_end` event, so a world can always tell which days are complete and resume from
    the next one. A day interrupted half-way cannot be resumed: restore the last good copy of the database.
    """

    def __init__(self, conn: sqlite3.Connection, active: Decider, ambient: Decider, active_ids: set[str],
                 feed: str | None = None, mechanics: list | None = None, producer=None) -> None:
        self.conn = conn
        # whoever arranges opportunities (producer/): anything with dawn(conn, day, now). It acts only through
        # world.interventions, so what it can do to the world is its closed vocabulary and no more
        self.producer = producer
        self.feed = feed  # name of the outside-event feed (world/feeds/*.json); None = a closed town
        self.economy = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'world_vars'").fetchone() is not None
        if mechanics is None and self.economy:
            from worldstage.world.mechanics import mechanics_of
            mechanics = mechanics_of(conn)  # the pack recorded in the world itself
        self.mechanics = mechanics or []
        self.exact_recovery = any(getattr(m, 'exact_recovery', False) for m in self.mechanics)
        from worldstage.agent.animal import AnimalDecider
        from worldstage.world.animals import animal_ids
        self.animals = animal_ids(conn) if self.economy else set()
        self.animal_decider = AnimalDecider(self.seed if hasattr(self, "seed") else
                                            conn.execute("SELECT value FROM meta WHERE key = 'world_seed'").fetchone()[0])
        from worldstage.world.recipes import compiled, recipe_of
        self.primitives = set(compiled(recipe_of(conn)).order) if self.economy else set()
        # worlds with exchanges record why a choice was made (agent/trace.py); the record is the world's truth and
        # changes nothing about the choice (tests/test_trace.py runs the same world with it off)
        self.trace = "social.exchange" in self.primitives
        from worldstage.world.domains import active as active_domains
        self.domains = active_domains(conn) if self.economy else ()
        for d in {id(active): active, id(ambient): ambient}.values():
            if hasattr(d, "mechanics"):
                d.mechanics = self.mechanics
        self.active = active
        self.ambient = ambient
        self.active_ids = active_ids
        self.stats: Counter = Counter()
        self.seed = conn.execute("SELECT value FROM meta WHERE key = 'world_seed'").fetchone()[0]
        self._now = 0  # the last moment an event was applied at: an exchange never makes time run backwards
        from worldstage.agent.reply import Replier
        self.replier = Replier(self.seed)
        if "space.perception" in self.primitives:  # simulated inside its own space: witnesses must see, finders must see
            from worldstage.world.space import attach, oracle
            if oracle(conn) is None:
                from worldstage.runtime.perception import RuntimeSpace
                attach(conn, RuntimeSpace(conn))
        # where the time goes (world/profiling.py): measured, never used to decide
        from worldstage.world.profiling import Profile
        self.profile = Profile()
        for d in {id(active): active, id(ambient): ambient}.values():
            if not getattr(d, "_timed", False) and hasattr(d, "decide"):
                self.profile.wrap(d, "decide", "decide")
                d._timed = True
        self.profile.wrap(self.replier, "reply", "reply")
        self.profile.wrap(self.replier, "intervene", "reply")
        self.profile.wrap(self, "_after", "after")
        self.profile.wrap(self, "_upkeep", "upkeep")
        if "space.perception" in self.primitives:
            from worldstage.world.space import oracle as _oracle
            sp = _oracle(conn)
            if sp is not None and hasattr(sp, "rt") and not getattr(sp, "_timed", False):
                self.profile.wrap(sp.rt, "advance", "space.runtime")
                self.profile.wrap(sp, "weight", "space.query")
                self.profile.wrap(sp, "perceives_thing", "space.query")
                sp._timed = True

    # -- days ----------------------------------------------------------------------------------------------------
    def next_day(self) -> int:
        """The first day that has not been simulated. Raises if the last day was left unfinished."""
        last_any = self.conn.execute(
            f"SELECT MAX(timestamp) FROM events WHERE type NOT IN ({','.join('?' * len(PRELUDE))})", PRELUDE).fetchone()[0]
        if last_any is None:
            return 0
        last_end = self.conn.execute("SELECT MAX(timestamp) FROM events WHERE type = 'day_end'").fetchone()[0]
        if last_end is None or last_any > last_end:
            raise WorldError("the last simulated day is incomplete: restore the previous copy of the world")
        return last_end // DAY + 1

    def run(self, days: int) -> list[int]:
        start = self.next_day()
        done = list(range(start, start + days))
        for day in done:
            with self.profile.section("day"):
                self.run_day(day)
            self.profile.end_day(day)
        return done

    def run_day(self, day: int) -> None:
        if self.producer is not None and hasattr(self.producer, "prepare"):
            self.producer.prepare(self.conn, day)  # before anything of the day: a producer that imagines starts from a clean day boundary
        ids = [r["id"] for r in self.conn.execute("SELECT id FROM people ORDER BY id")]
        schedules = {r["id"]: json.loads(r["schedule"]) for r in self.conn.execute("SELECT id, schedule FROM people")}
        slots = sorted({int(s) for sched in schedules.values() for s in sched} | set(DECISION_SLOTS))
        if self.feed and "seeds.external" in self.primitives:
            from worldstage.world.seeds import SeedLayer
            for cand in SeedLayer(self.conn, self.feed).dawn(day):
                self.stats[f"seed_{cand.status}"] += 1
        for m in self.mechanics:
            m.on_dawn(self.conn, day)
        for dom in self.domains:
            for spec in dom.dawn(self.conn, day, day * DAY):
                self._after(apply_event(self.conn, spec))
        if self.producer is not None:
            self.producer.dawn(self.conn, day, day * DAY + 5)
        for i, slot in enumerate(slots):
            window = (slots[i + 1] if i + 1 < len(slots) else UPKEEP_SLOT) - slot
            base = day * DAY + slot
            scripted = []
            deciders = [p for p in ids if schedules[p].get(str(slot)) == "decide"] if slot not in DECISION_SLOTS else ids
            for pid in ids:
                spec = schedules[pid].get(str(slot))
                intent = self._scripted_intent(pid, spec) if spec and spec != "decide" else None
                if intent is not None:
                    ts = self._stamp(pid, base, window)
                    for dom in self.domains:  # a domain may keep, change or drop a routine step (kept late at work)
                        intent = dom.scripted(self.conn, intent, ts) if intent is not None else None
                    if intent is not None:
                        scripted.append((ts, intent))
            for ts, intent in sorted(scripted, key=lambda s: intent_sort_key(s[0], s[1])):
                self._apply(intent, ts, "schedule")
            if slot in DECISION_SLOTS and "props.parrot" in self.primitives:
                from worldstage.world.props import parrot_events
                for spec in parrot_events(self.conn, base):
                    self._after(apply_event(self.conn, spec))
                    self.stats["parrot_speaks"] += 1
            if deciders:
                # Each person decides at their own moment inside the slot; earlier deciders shape what later ones see.
                # What they start may be answered: an exchange runs until someone lets it go, or the next one's turn.
                turns = sorted((self._stamp(p, base, window), p) for p in deciders)
                for k, (ts, pid) in enumerate(turns):
                    limit = turns[k + 1][0] if k + 1 < len(turns) else base + max(0, window - 1)
                    self._decide(pid, max(ts, self._now), limit)
        self._upkeep(ids, day * DAY + UPKEEP_SLOT)
        apply_event(self.conn, EventSpec(timestamp=day * DAY + UPKEEP_SLOT, type="day_end", trigger_type="rule",
                                         importance=0.0, truth={"day": day}))

    def _stamp(self, pid: str, base: int, window: int) -> int:
        """A seed-determined minute inside the slot, never reaching the next slot's start."""
        span = min(JITTER_MAX, max(0, window - 1))
        return base + (make_rng(self.seed, base, pid, "jitter").randint(0, span) if span else 0)

    # -- actions -------------------------------------------------------------------------------------------------
    def _scripted_intent(self, pid: str, spec: str) -> Intent | None:
        action, _, target = spec.partition(":")
        if action == "move" and self.conn.execute(
            "SELECT location_id FROM people WHERE id = ?", (pid,)
        ).fetchone()[0] == target:
            return None  # already there
        return Intent(pid, action, target or None)

    def _decide(self, pid: str, now: int, limit: int | None = None) -> None:
        if pid in self.animals:
            if self.conn.execute("SELECT status FROM people WHERE id = ?", (pid,)).fetchone()[0] == "inactive":
                return
            intent = self.animal_decider.decide(self.conn, pid, now)
            self.stats["animal_decisions"] += 1
            if intent is not None:
                self._apply(intent, now, "decision")
            return
        tier = "active" if pid in self.active_ids else "ambient"
        decider = self.active if tier == "active" else self.ambient
        for m in self.mechanics:
            if hasattr(m, "contest"):
                turn = m.contest(self.conn, pid, now, decider)
                if turn is None:
                    continue
                event_id, intent = turn
                if event_id is None:
                    break  # regular intent (including idle), normal validation and effects
            else:
                event_id = m.before_decision(self.conn, pid, now)
            if event_id is not None:
                self.stats["mechanic_decisions"] += 1
                self._now = max(self._now, now)
                self._after(event_id)
                return
        else:
            intent = decider.decide(self.conn, pid, now)
        self.stats[f"{tier}_decisions"] += 1
        if intent is not None:
            event_id = self._apply(intent, now, "decision")
            if event_id is not None and "social.exchange" in self.primitives:
                self._exchange(event_id, now, now if limit is None else limit)

    def _exchange(self, event_id: int, now: int, limit: int) -> None:
        """Whoever was just spoken to, accused or confronted answers; then the other answers them, and so on,
        within the same minute (the runtime's voice bookings play it line by line; `limit`, the next person's moment
        to decide, is never passed). It ends when one lets it go or walks out. When it turns ugly, one bystander may
        step in once."""
        from worldstage.agent.reply import MAX_TURNS, heat_of
        last, stepped_in = event_id, False
        for turn in range(1, MAX_TURNS + 1):
            row = self.conn.execute("SELECT * FROM events WHERE event_id = ?", (last,)).fetchone()
            if row["type"]=="accuse" and json.loads(row["truth"]).get("outcome")=="pending":
                break  # the holder already had a turn, including the option not to reply
            ts = max(self._now, min(now, limit))
            if not stepped_in and heat_of(row) >= 3:
                stepped_in = True
                it = self.replier.intervene(self.conn, row, ts)
                if it is not None and self._apply(it, ts, "decision") is not None:
                    self.stats["interventions"] += 1
            it = self.replier.reply(self.conn, row, turn, ts)
            if it is None:
                break
            answered = self._apply(it, ts, "decision")
            if answered is None or it.action == "move":
                break
            self.stats["replies"] += 1
            last = answered

    def _apply(self, intent: Intent, now: int, trigger: str, *, reclaim=None) -> int | None:
        try:
            with self.profile.section("apply.validate"):
                validate(self.conn, intent)
        except WorldError:
            self.stats[f"rejected_{trigger}"] += 1
            return None
        if intent.action == "move" and "items.ownership" in self.primitives:
            self._maybe_misplace(intent.actor, now)
        reported = None
        if intent.action == "accuse" and reclaim is None:
            for mechanic in self.mechanics:
                if hasattr(mechanic, "reported"):
                    reclaim = mechanic.reported(self.conn, intent, now)
                    if reclaim:
                        reported = mechanic
                        break
        with self.profile.section("apply.resolve"):
            if reclaim and intent.action=="accuse":
                from worldstage.world.items import resolve_accuse
                spec = resolve_accuse(self.conn,intent,now,trigger,pending=True)
            else:
                spec = resolve(self.conn, intent, now, trigger)
            if reclaim:
                from worldstage.world.mechanics.reclaim import annotate
                spec = annotate(spec,reclaim)
        with self.profile.section("apply.effects"):
            for dom in self.domains:  # what each domain adds to any event (reputation after a public shaming, ...)
                spec = dom.effects(self.conn, spec, self.primitives)
            if trigger == "decision" and "character.values" in self.primitives:
                from worldstage.world.values import with_dilemma  # a choice that betrays one held value to serve another
                spec = with_dilemma(self.conn, intent, spec)
        if self.exact_recovery and spec.type=="steal" and spec.truth.get("owner_noticed"):
            # The witness already knows. A second overnight guess would create
            # a suspect even though the owner personally saw this exact theft.
            from worldstage.world.items import _missing_flag
            oid = spec.truth["object"]
            if self.conn.execute("SELECT 1 FROM objects WHERE id=? AND rightful_owner_id=?",
                                 (oid,spec.truth["victim"])).fetchone():
                spec = replace(spec,changes=[*spec.changes,*_missing_flag(self.conn,oid,1.0)])
        if self.trace and intent.trace is not None and trigger == "decision":
            spec = replace(spec, truth={**spec.truth, "influences": intent.trace})
        if self.animals:
            from worldstage.world.animals import with_senses
            spec = with_senses(self.conn, spec)
        with self.profile.section("apply.write"):
            event_id = apply_event(self.conn, spec)
        self.stats[f"applied_{intent.action}"] += 1
        if intent.action == "tell":
            self.stats[f"tell_{intent.mode}"] += 1
        elif intent.action == "confront":
            self.stats[f"confront_{spec.truth['outcome']}"] += 1
        self._now = max(self._now, now)
        self._after(event_id)
        if reported:
            reported.turn(self,dict(**reclaim["case"],request="report"),"reply",event_id,now)
        if spec.type=="steal" and spec.truth.get("owner_noticed"):
            for mechanic in self.mechanics:
                if hasattr(mechanic,"on_theft"):
                    mechanic.on_theft(self,event_id,now)
        return event_id

    def _after(self, event_id: int) -> None:
        """What follows from an event without anyone choosing it: mechanics react, goals are reviewed."""
        for m in self.mechanics:
            m.after_event(self.conn, event_id)
        if "goals" in self.primitives:
            from worldstage.world.goals import after_event
            for spec in after_event(self.conn, event_id, exact_recovery=self.exact_recovery):
                apply_event(self.conn, spec)
                self.stats["goal_changes"] += 1
        for dom in self.domains:  # what each domain makes of it (a demand at work after the day's work, an offer ...)
            for spec in dom.after_event(self.conn, event_id):
                self.stats[f"domain_{spec.type}"] += 1
                self._after(apply_event(self.conn, spec))

    def _maybe_misplace(self, pid: str, now: int) -> None:
        """Leaving a place, an absent-minded person may leave something behind. Nobody decides this."""
        from worldstage.world.items import misplace
        from worldstage.world.attention import world_seed
        row = self.conn.execute("SELECT traits FROM personas WHERE person_id = ?", (pid,)).fetchone()
        absent = json.loads(row[0]).get("absent_minded", 0.0) if row else 0.0
        for obj in self.conn.execute(
            "SELECT id, tags FROM objects WHERE owner_person_id = ? AND status = 'normal' ORDER BY id", (pid,)).fetchall():
            tags = json.loads(obj["tags"])
            if "fixed" in tags or "animal" in tags:
                continue
            if make_rng(world_seed(self.conn), now, f"{pid}:{obj['id']}", "misplace").random() < MISPLACE_RATE * absent:
                apply_event(self.conn, misplace(self.conn, pid, obj["id"], now))
                self.stats["misplaced"] += 1

    def _met_today(self, now: int) -> dict[str, set[str]]:
        """Who dealt with whom today (as actor and target of anything)."""
        out: dict[str, set[str]] = {}
        day0 = now // DAY * DAY
        for a, b in self.conn.execute(
                "SELECT json_extract(truth, '$.actor'), json_extract(truth, '$.target') FROM events WHERE timestamp >= ? "
                "AND json_extract(truth, '$.target') IS NOT NULL", (day0,)):
            if a and b:
                out.setdefault(a, set()).add(b)
                out.setdefault(b, set()).add(a)
        return out

    def _fade(self, pid: str, met: set[str]) -> list[Change]:
        """A night apart: trust and affection drift 2% towards indifference (social.exchange)."""
        out = []
        for other, trust, aff in self.conn.execute(
                "SELECT target_id, trust, affection FROM relationships WHERE actor_id = ? ORDER BY target_id", (pid,)).fetchall():
            if other in met or other in self.animals:
                continue
            for fld, v in (("trust", trust), ("affection", aff)):
                d = round(-FADE * v, 6)
                if abs(v) > 0.05 and d:
                    out.append(Change("relationship", f"{pid}:{other}", fld, delta=d))
        return out

    def _upkeep(self, ids: list[str], now: int) -> None:
        """Overnight: everyone goes home, pays rent, sleeps and gets hungry (one event per person); then props do
        what they do, and people notice what they no longer have."""
        met = self._met_today(now) if "social.exchange" in self.primitives else None
        for pid in ids:
            if pid in self.animals:
                continue  # an animal sleeps where it is; hunger and rent are people's business
            p = self.conn.execute("SELECT * FROM people WHERE id = ?", (pid,)).fetchone()
            changes = []
            from worldstage.world.content import home_of
            home = home_of(self.conn, pid)
            if p["location_id"] != home:
                changes.append(Change("person", pid, "location_id", value=home))
            if p["energy"] < 100:
                changes.append(Change("person", pid, "energy", delta=min(60, 100 - p["energy"])))
            if p["hunger"] < 100:
                changes.append(Change("person", pid, "hunger", delta=min(30, 100 - p["hunger"])))
            if "money.rent" in self.primitives:
                from worldstage.world.money import rent_changes
                changes += rent_changes(self.conn, pid)
            for dom in self.domains:  # life state that moves in one's sleep
                changes += dom.overnight(self.conn, pid, now)
            if met is not None:  # feelings for people one did not deal with today fade a little
                changes += self._fade(pid, met.get(pid, set()))
            if "social.exchange" in self.primitives and OVERNIGHT.get(p["emotion"], p["emotion"]) != p["emotion"]:
                changes.append(Change("person", pid, "emotion", value=OVERNIGHT[p["emotion"]]))
            if changes:
                apply_event(self.conn, EventSpec(
                    timestamp=now, type="upkeep", trigger_type="rule", location_id=home,
                    importance=0.0, truth={"actor": pid}, participants=[(pid, "actor")], changes=changes,
                ))
        if not self.economy:
            return
        from worldstage.world.items import missing_items, notice_missing
        from worldstage.world.props import overnight
        if "props.animals" in self.primitives:
            from worldstage.world.props import feed_animals
            for spec in feed_animals(self.conn, now):
                apply_event(self.conn, spec)
                self.stats["feed_pet"] += 1
        for pid in ids:
            for spec in overnight(self.conn, pid, now):
                if spec.type == "feed_pet" and "props.animals" not in self.primitives:
                    continue
                apply_event(self.conn, spec)
                self.stats[spec.type] += 1
        for pid in ids if "items.ownership" in self.primitives else []:
            for obj in missing_items(self.conn, pid):
                self._after(apply_event(self.conn, notice_missing(self.conn, pid, obj["id"], now)))
                self.stats["noticed_missing"] += 1
        from worldstage.world.goals import overnight as goals_overnight
        for spec in (goals_overnight(self.conn, now // 1440, now) if "goals" in self.primitives else []):
            apply_event(self.conn, spec)
            self.stats["goal_changes"] += 1
        for dom in self.domains:
            for spec in dom.nightly(self.conn, now // 1440, now):
                apply_event(self.conn, spec)
                self.stats[f"domain_{spec.type}"] += 1
        if "psyche" in self.primitives:
            from worldstage.world.psyche import reflect
            for pid in ids:
                with self.profile.section("upkeep.psyche"):
                    spec = reflect(self.conn, pid, now // 1440, now)
                if spec is not None:
                    apply_event(self.conn, spec)
                    self.stats["reflections"] += 1
