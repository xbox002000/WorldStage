"""Episodes from the main line (plot engine, phase 1): the beats bound to real events become key scenes, each storyline gets a
supporting scene from the world's own record, and the scenes of an episode are cut together in time order so that the lines
interweave. Reads the world; writes nothing back to it."""
from __future__ import annotations

from worldstage.narrative.ledger import FactLedger, KnowledgeGate
from worldstage.narrative.scene_cards import SceneCard, audience_for, card_for
from worldstage.producer.spine import EPISODE_DAYS, SpineResult

SUPPORT_TYPES = ("tell", "confront", "accuse", "flirt", "confession", "shove", "duel", "steal", "take", "regret", "talk", "notice_missing")


def episodes(ledger: FactLedger, spine: SpineResult, n_episodes: int = 3, episode_days: int = EPISODE_DAYS, first_day: int = 0) -> list[dict]:
    out = []
    shown: list[SceneCard] = []
    used: set[int] = {b.event_id for b in spine.bindings.values() if b.event_id is not None}
    for n in range(1, n_episodes + 1):
        lo = first_day + (n - 1) * episode_days
        hi = lo + episode_days - 1
        scenes: list[SceneCard] = []
        povs: list[str] = []
        for bid, b in sorted(spine.bindings.items()):
            if b.beat.episode != n or b.event_id is None:
                continue
            f = ledger.facts.get(b.event_id)
            if f is None:
                continue
            cast = spine.casts.get(b.beat.line, set())
            pov = f.actor if f.actor not in povs else (f.target or f.actor)
            card = card_for(ledger, f, f"E{n}-{b.beat.line}1", n, b.beat.line, bid, pov, cast, lo)
            if card is not None:
                scenes.append(card)
                povs.append(pov)
            # a supporting scene for the line: the most important other fact of the episode among its people, from another POV
            for g in sorted(ledger.window(lo, hi), key=lambda g: (-g.importance, g.fact_id)):
                if g.fact_id in used or g.type not in SUPPORT_TYPES or not (set(g.participants) & cast) or not g.actor:
                    continue
                sp = g.actor if g.actor not in povs else (g.target if g.target and g.target not in povs else None)
                if sp is None:
                    continue
                c2 = card_for(ledger, g, f"E{n}-{b.beat.line}2", n, b.beat.line, None, sp, cast, lo)
                if c2 is None:
                    continue
                used.add(g.fact_id)
                scenes.append(c2)
                povs.append(sp)
                break
        scenes.sort(key=lambda c: (c.ts, c.scene_id))
        for i, c in enumerate(scenes, 1):
            c.scene_id = f"E{n}S{i}-{c.line}"
            audience_for(ledger, c, shown)
            shown.append(c)
        out.append({"episode": n, "first_day": lo, "last_day": hi, "scenes": scenes})
    return out


def write_all(ledger: FactLedger, eps: list[dict], writer) -> None:
    gate = KnowledgeGate(ledger)
    for ep in eps:
        for c in ep["scenes"]:
            c.lines = writer.write(ledger, c, gate)


def _sources(f):
    """Only recorded decision inputs and a recorded loss. A shared person or a generic event parent is insufficient."""
    ids = list(f.truth.get("depends_on") or ())
    if f.type == "notice_missing" and f.truth.get("loss_event"):
        ids.append(f.truth["loss_event"])
    return ids


def _case(ledger, window, shown):
    """Edit backwards from a costly decision. Never consult this cut while the world is running."""
    available = {f.fact_id: f for f in window if f.actor and f.type in
                 ("accuse", "confront", "tell", "talk", "notice_missing", "steal", "misplace", "take", "shove")}
    prior = {c.anchor for c in shown}
    limit = 6
    candidates = []
    for end in available.values():
        if end.type not in ("accuse", "confront") or not end.truth.get("outcome"):
            continue
        chain = {end.fact_id: end}
        earlier = set()
        # Breadth first, reserving room for the immediate evidence on both sides of a dispute.
        queue = [end]
        while queue:
            child = queue.pop(0)
            for fid in _sources(child):
                f = ledger.facts.get(fid)
                if f is None or (f.ts, fid) >= (child.ts, child.fact_id):
                    continue
                if f.type == "talk" and child.truth.get("incident") != fid:
                    continue  # a separate conversation used as evidence is not the original exchange
                if fid in prior:
                    earlier.add(fid)
                elif fid in available and fid not in chain and len(chain) < limit:
                    chain[fid] = f
                    queue.append(f)
        if len(chain) == 1 and not earlier:
            continue
        # Rank a choice with visible consequences above an isolated high-importance exchange.
        dilemma = sum(bool(f.truth.get("dilemma")) for f in chain.values())
        reversal = any(f.type == "confront" and (f.actor, f.target) == (end.target, end.actor)
                       for f in chain.values() if f is not end)
        exposed = any(f.type == "steal" for f in chain.values())
        score = (end.type == "accuse", exposed, dilemma, len(earlier), reversal, end.importance, len(chain), -end.fact_id)
        candidates.append((score, chain, end))
    if not candidates:
        return []
    _, chain, end = max(candidates, key=lambda item: item[0])
    # Plant the protagonist's own retelling when someone will later challenge them over that very utterance.
    challenged = {f.truth.get("tell_event") for f in ledger.facts.values() if f.type == "confront" and f.ts > end.ts}
    for f in available.values():
        if len(chain) >= limit:
            break
        if (f.type == "tell" and f.actor == end.actor and f.fact_id in challenged
                and f.ts < end.ts and set(_sources(f)) & chain.keys()):
            # The retelling must come from one of the actual reports, not just the incident they describe.
            if any(chain[s].type == "tell" for s in _sources(f) if s in chain):
                chain[f.fact_id] = f
    # Keep a counter-question, or the other side of the very same disputed report.
    for f in available.values():
        if len(chain) >= limit:
            break
        if f.type == "confront" and (end.fact_id in _sources(f) or
                (f.actor == end.actor and f.ts < end.ts and f.truth.get("incident") == end.truth.get("incident")
                 and any(s in prior and ledger.facts[s].type == "tell" for s in set(_sources(f)) & set(_sources(end))))):
            chain[f.fact_id] = f
    return sorted(chain.values(), key=lambda f: (f.ts, f.fact_id))


def story_cut(ledger: FactLedger, spine: SpineResult, n_episodes: int = 3, episode_days: int = EPISODE_DAYS,
              first_day: int = 0) -> list[dict]:
    """A single dispute per episode, with an honest empty cut when there is no evidence. Original beat audit stays intact."""
    out, shown = [], []
    beats = {b.event_id: bid for bid, b in spine.bindings.items() if b.event_id is not None}
    for n in range(1, n_episodes + 1):
        lo = first_day + (n - 1) * episode_days
        hi = lo + episode_days - 1
        scenes = []
        for f in _case(ledger, ledger.window(lo, hi), shown):
            card = card_for(ledger, f, f"E{n}S{len(scenes) + 1}-A", n, "A", beats.get(f.fact_id), f.actor, set(), lo,
                            evidence=True)
            if card is None:
                continue
            audience_for(ledger, card, shown)
            # Only carry over the actual evidence. The victim can be unaware even if listed as a participant.
            card.recall = [c.anchor for c in shown if c.episode < n and c.anchor in _sources(f)
                           and c.anchor in card.known.get(card.pov, [])][-2:]
            card.irony = [fid for fid in card.irony if fid in _sources(f) or
                          (ledger.facts[fid].type == "steal" and ledger.facts[fid].truth.get("object")
                           and ledger.facts[fid].truth["object"] == f.truth.get("object"))]
            scenes.append(card)
            shown.append(card)
        out.append({"episode": n, "first_day": lo, "last_day": hi, "scenes": scenes})
    return out
