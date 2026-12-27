"""Dialogue for scene cards: written by a language model, from what each speaker knows, and checked before it is kept.

On the plot engine's path this replaces the fixed line bank of narrative/lines.py: the model gets the scene card (POV,
question, turn) and only events shared firsthand by all eligible speakers. It answers with lines
that name the facts they stand on. Every line goes through `KnowledgeGate.check_line` before the scene is accepted. A scene whose
lines fail is asked again once with the reasons; if it still fails it is written by the offline writer instead, and the
failure is kept in the scene's record.

`OfflineWriter` is deterministic and needs no network (tests, `--dry`): the anchor's own spoken line (lines.py's phrasing, the
world's words), the other one's answer, and the POV's thought on a previously shown event, in their own belief.
"""
from __future__ import annotations

import json

from worldstage.narrative.ledger import FactLedger, KnowledgeGate
from worldstage.narrative.lines import line as bank_line
from worldstage.narrative.scene_cards import SceneCard

NARRATOR = "旁白"
PRICES = {"gemini-3.5-flash-lite": (0.30, 2.50)}   # USD per 1M tokens (input, output), ai.google.dev pricing, standard paid tier
OUT_TOKENS_PER_SCENE = 450
RETRY_RATE = 0.3
SCHEMA = {
    "type": "object",
    "properties": {"lines": {"type": "array", "items": {"type": "object", "properties": {
        "speaker": {"type": "string"}, "text": {"type": "string"}, "uses": {"type": "array", "items": {"type": "integer"}},
        "kind": {"type": "string", "enum": ["say", "inner", "action"]}}, "required": ["speaker", "text", "uses", "kind"]}}},
    "required": ["lines"],
}


def _narration(ledger: FactLedger, card: SceneCard) -> dict:
    f = ledger.facts[card.anchor]
    return {"speaker": NARRATOR, "text": f"【{card.location or '某處'}・第{f.day + 1}天】{f.summary}。", "uses": [card.anchor], "kind": "narration"}


class OfflineWriter:
    name = "offline"

    def write(self, ledger: FactLedger, card: SceneCard, gate: KnowledgeGate) -> list[dict]:
        f = ledger.facts[card.anchor]
        out = [_narration(ledger, card)]
        b = bank_line(f.fact_id, f.type, f.truth, ledger.names)
        if b and f.actor:
            say = _address(b["say"], ledger.name(f.actor), ledger.name(f.target) if f.target else "")
            out.append({"speaker": f.actor, "text": say, "uses": [f.fact_id], "kind": "say"})
            if b.get("answer") and f.target:
                answer = b["answer"]
                if f.truth.get("outcome") == "caught" and (f.truth.get("claim") or {}).get("act") not in ("steal", "take"):
                    answer = "……是，是我。"
                out.append({"speaker": f.target, "text": answer, "uses": [f.fact_id], "kind": "say"})
        # A callback needs a scene the audience saw and a memory the POV actually has.
        if not ledger.knows(card.pov, card.anchor, card.ts):
            return out
        recall = [fid for fid in card.recall if ledger.knows(card.pov, fid, card.ts)]
        if recall:
            fid = recall[-1]
            k = ledger.how(card.pov, fid)
            out.append({"speaker": card.pov, "text": f"（心想）{_address(k.belief, ledger.name(card.pov), '')}……{_feel(card)}",
                        "uses": [fid, card.anchor], "kind": "inner"})
        else:
            out.append({"speaker": card.pov, "text": f"（心想）{_feel(card)}", "uses": [card.anchor], "kind": "inner"})
        return out


def _address(text: str, speaker: str, listener: str) -> str:
    """Spoken to somebody, a sentence names its speaker as 我 and its listener as 你."""
    if speaker:
        text = text.replace(speaker, "我")
    if listener:
        text = text.replace(listener, "你")
    return text


def _feel(card: SceneCard) -> str:
    return f"本來是{card.turn['before']}，現在{card.turn['after']}了。"


def _scene_context(ledger: FactLedger, card: SceneCard) -> tuple[list[str], list[int]]:
    """One shared request, so keep only the principals' common direct experience. Never send private beliefs."""
    f = ledger.facts[card.anchor]

    def firsthand(pid: str, fid: int) -> bool:
        k = ledger.how(pid, fid)
        return k is not None and k.since <= card.ts and k.how in ("did_it", "direct_observation")

    speakers = [p for p in card.cast if p in (f.actor, f.target, card.pov) and firsthand(p, card.anchor)]
    facts = [fid for fid in card.recall if fid in ledger.facts and ledger.facts[fid].ts < card.ts
             and all(firsthand(p, fid) for p in speakers)]
    return speakers, facts + [card.anchor]


def prompt_for(ledger: FactLedger, card: SceneCard) -> str:
    speakers, facts = _scene_context(ledger, card)
    if not speakers:
        return ""
    f = ledger.facts[card.anchor]
    claim = f"當場的說法（未必屬實）：{f.claim_text}。\n" if f.type in ("tell", "confront", "accuse") and f.claim_text else ""
    people = "、".join(f"{ledger.name(p)}（id={p}）" for p in speakers)
    past = "；".join(f"[{fid}] {ledger.facts[fid].summary}" for fid in facts[:-1])
    return (
        "你是武俠劇的對白編劇。只能根據列出的事件寫這一場，不得新增事件。\n"
        f"場景：{card.location}，第{f.day + 1}天。本場 [{f.fact_id}] {f.summary}。\n{claim}"
        f"懸念問題：{card.question}。轉折：{card.turn['before']} → {card.turn['after']}。\n"
        f"只能替以下人物寫台詞，speaker 填 id：{people}。\n"
        + (f"視角人物：{ledger.name(card.pov)}。\n" if card.pov in speakers else "")
        + (f"共同經歷的前情，請自然回扣：{past}。\n" if past else "")
        + "每行 uses 必須列出所依據的事件編號，只能使用上列編號。人名和物品要有引用的事件為據。\n"
        "寫 4 到 8 行，繁體中文，口語、有潛台詞，最後一行要落在轉折上。"
    )


def estimate_tokens(text: str) -> int:
    cjk = sum(1 for ch in text if ord(ch) > 0x2E80)
    return cjk + (len(text) - cjk) // 4 + 1


def estimate_cost(ledger: FactLedger, cards: list[SceneCard], model: str) -> dict:
    tin = sum(estimate_tokens(prompt_for(ledger, c)) for c in cards)
    tout = OUT_TOKENS_PER_SCENE * len(cards)
    tin, tout = int(tin * (1 + RETRY_RATE)), int(tout * (1 + RETRY_RATE))
    pin, pout = PRICES.get(model, (0.30, 2.50))
    return {"model": model, "scenes": len(cards), "input_tokens": tin, "output_tokens": tout,
            "usd": round(tin / 1e6 * pin + tout / 1e6 * pout, 4)}


class LLMWriter:
    name = "llm"

    def __init__(self, client, fallback: OfflineWriter | None = None) -> None:
        self.client, self.fallback = client, fallback or OfflineWriter()
        self.rejected: list[dict] = []
        self.fallbacks: list[str] = []

    def write(self, ledger: FactLedger, card: SceneCard, gate: KnowledgeGate) -> list[dict]:
        speakers, facts = _scene_context(ledger, card)
        if not speakers:
            self.fallbacks.append(card.scene_id)
            return self.fallback.write(ledger, card, gate)
        prompt = prompt_for(ledger, card)
        by_name = {ledger.name(p): p for p in speakers}
        for attempt in range(2):
            try:
                raw = self.client.generate_json(prompt, SCHEMA, temperature=0.8)
            except Exception as e:  # noqa: BLE001 - a call that fails is a scene for the offline writer
                self.rejected.append({"scene": card.scene_id, "attempt": attempt, "why": [f"call failed: {type(e).__name__}"]})
                break
            rows = raw.get("lines") if isinstance(raw, dict) else None
            lines, bad = [], []
            if not isinstance(rows, list) or not rows:
                bad.append("缺少台詞")
                rows = []
            for row in rows:
                if (not isinstance(row, dict) or not isinstance(row.get("speaker"), str)
                        or not isinstance(row.get("text"), str) or not row["text"].strip()
                        or row.get("kind") not in ("say", "inner", "action")
                        or not isinstance(row.get("uses"), list) or any(type(u) is not int for u in row["uses"])):
                    bad.append("台詞格式錯誤，uses 必須是事件編號陣列")
                    continue
                sp = by_name.get(row["speaker"], row["speaker"])
                if sp not in speakers:
                    bad.append("說話者不在場或不在指定名單")
                    continue
                if not set(row["uses"]).issubset(facts):
                    bad.append("只能引用提示列出的事件")
                    continue
                # Gate details can contain the very secret the writer was denied. Return only safe codes.
                bad.extend(v.code for v in gate.check_line(sp, row["text"], row["uses"], card.ts))
                lines.append({"speaker": sp, "kind": row["kind"], "text": row["text"], "uses": row["uses"]})
            if not bad and lines:
                return [_narration(ledger, card)] + lines
            self.rejected.append({"scene": card.scene_id, "attempt": attempt, "why": bad})
            prompt += "\n上一版被退回，原因：" + json.dumps(bad, ensure_ascii=False) + "。請改正。"
        self.fallbacks.append(card.scene_id)
        return self.fallback.write(ledger, card, gate)


def _reported_words(f, a, b):
    # Keep the difference between small talk, coldness and open hostility audible.
    words = _address(f.claim_text, a, b)
    return (words.replace("敵意地質問", "氣勢洶洶地質問").replace("冷淡地對", "冷冰冰地對")
            .replace("親切地對", "和和氣氣地對"))


class StoryWriter(OfflineWriter):
    """A short offline cut. Show the reported words, the answer, and the direction of the loss of trust."""
    name = "story"

    def write(self, ledger: FactLedger, card: SceneCard, gate: KnowledgeGate) -> list[dict]:
        f = ledger.facts[card.anchor]
        a, b = ledger.name(f.actor), ledger.name(f.target)
        t = f.truth
        intro = f.summary + "。"
        speech = []
        if f.type == "talk":
            topic = {"tea": "茶", "herbs": "藥草"}.get(t.get("topic"))
            tone = {"neutral": "平平常常", "cold": "冷淡", "warm": "親切", "hostile": "帶著敵意"}.get(t.get("tone"))
            if topic and tone:
                intro = f"{a}跟{b}談的是{topic}，語氣{tone}。"
        elif f.type == "steal" and f.target and not ledger.knows(f.target, f.fact_id, f.ts):
            intro += f"{b}當時並不知情。"
        elif f.type == "notice_missing" and t.get("suspect"):
            intro += f"{a}懷疑的是{b}。"
        elif f.type == "tell":
            intro = f"{a}轉告{b}時，已經記岔了。" if t.get("misremembered") else f"{a}對{b}說。"
            speech.append((f.actor, _reported_words(f, a, b) + "。"))
        elif f.type in ("confront", "accuse"):
            words = _reported_words(f, a, b)
            outcome = t.get("outcome")
            if f.type == "confront":
                source = ledger.facts.get(t.get("tell_event"))
                if source and source.type == "confront" and source.actor == f.target and source.target == f.actor:
                    intro = f"這回，換{a}問{b}。"
                question = f"你說{words}。當真？"
                if t.get("tell_event") in card.recall:
                    question = f"上回你說，{words}。這話你還認嗎？"
                elif (t.get("dilemma") or {}).get("serves", {}).get("truth"):
                    question = f"我只問一句。{words}，你敢說這是實話？"
                elif outcome == "inconclusive":
                    question = f"{words}，這話怎麼證明？"
                speech.append((f.actor, question))
            else:
                speech.append((f.actor, f"{words}，對不對？"))
            reply = {"misinformed": "我知道的就這些。難道我也弄錯了？", "unfounded": "這句話是真的。你不信我？",
                     "distortion_exposed": "……是我把話說重了。", "false": "你冤枉了我。", "caught": "……是。",
                     "inconclusive": "這件事，還說不清。", "denied": "我沒拿。", "lie_exposed": "我騙了你。"}.get(t.get("outcome"))
            if reply:
                speech.append((f.target, reply))
        else:
            return [x for x in super().write(ledger, card, gate) if x["kind"] != "inner"]

        out = [dict(_narration(ledger, card), text=intro)]
        for speaker, text in speech:
            uses = [card.anchor]
            if speaker == f.actor and t.get("tell_event") in card.recall:
                uses.append(t["tell_event"])
            if speaker in card.cast and ledger.knows(speaker, card.anchor, card.ts):
                out.append({"speaker": speaker, "text": text, "uses": uses, "kind": "say"})
        if f.type in ("confront", "accuse"):
            # Consequences are read by the narrator. A witness's private attitude is not dialogue knowledge.
            row = ledger.conn.execute(
                "SELECT entity_id FROM event_deltas WHERE event_id=? AND entity_type='relationship' AND field='trust' "
                "AND old_value-new_value >= 0.1 ORDER BY old_value-new_value DESC, entity_id LIMIT 1", (f.fact_id,)).fetchone()
            if row:
                who, toward = row[0].split(":", 1)
                who, toward = ledger.name(who), ledger.name(toward)
                if outcome == "false":
                    cost = f"{b}受了冤。{who}也不像先前那樣信{toward}了。"
                elif outcome == "unfounded":
                    cost = f"話是真的。可從這一刻起，{who}更難相信{toward}了。"
                elif outcome == "caught":
                    cost = f"這一聲「是」之後，{who}還能信{toward}幾分？"
                else:
                    cost = f"{who}對{toward}的信任薄了幾分。"
                out.append(dict(_narration(ledger, card), text=cost))
        return out
