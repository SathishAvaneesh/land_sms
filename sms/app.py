"""
Inbound SMS webhook -> transcript -> model -> guarded reply -> writeback.

Wire this to a GHL Workflow:
  Trigger: "Customer Replied" (Reply Channel = SMS)
  Action:  Custom Webhook -> POST https://your-host/inbound
           Header: Authorization: Bearer <WEBHOOK_SECRET>
           Body:   { "contactId": "{{contact.id}}", "message": "{{message.body}}" }
"""

import logging
import os
import time
from contextlib import suppress

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request

from . import guardrails as g
from .ghl import GHL, transcript_for_prompt
from .llm import LLMError, run_turn
from .prompts import SYSTEM_PROMPT
from .scoring import deal_priority, needs_valuation
from .store import Store

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("land_sms")

app = FastAPI()
ghl = GHL()
store = Store()

WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]


@app.post("/inbound")
async def inbound(
    request: Request,
    background: BackgroundTasks,
    authorization: str = Header(default=""),
):
    if authorization != f"Bearer {WEBHOOK_SECRET}":
        raise HTTPException(401, "bad token")

    payload = await request.json()
    contact_id = payload.get("contactId")
    body = (payload.get("message") or "").strip()
    if not contact_id:
        raise HTTPException(400, "missing contactId")

    # Idempotency: GHL retries on failure, and two fast inbounds can race.
    if not store.claim(contact_id, body):
        log.info("duplicate/locked, skipping: %s", contact_id)
        return {"ok": True, "skipped": "duplicate"}

    # Opt-out is checked BEFORE the model ever sees the message. A "STOP" must
    # never depend on an LLM deciding it's a STOP.
    if g.is_opt_out(body):
        store.mark_opted_out(contact_id)
        with suppress(Exception):
            ghl.add_tags(contact_id, ["opted-out"])
        log.info("opt-out honored: %s", contact_id)
        return {"ok": True, "opted_out": True}

    background.add_task(handle, contact_id)
    return {"ok": True}


def handle(contact_id: str) -> None:
    try:
        _handle(contact_id)
    except Exception:
        log.exception("turn failed, escalating: %s", contact_id)
        store.escalate(contact_id, "handler_exception")


def _handle(contact_id: str) -> None:
    convo_id = ghl.find_conversation(contact_id)
    if not convo_id:
        store.escalate(contact_id, "no_conversation")
        return

    contact = ghl.get_contact(contact_id)
    messages = ghl.get_messages(convo_id)
    transcript = transcript_for_prompt(messages, contact)

    try:
        turn, telemetry = run_turn(SYSTEM_PROMPT, transcript)
    except LLMError as e:
        # Malformed output is an escalation, never a silent drop.
        store.escalate(contact_id, f"llm_invalid: {e}")
        return

    log.info("turn %s %s", contact_id, telemetry)

    if turn.opt_out:
        store.mark_opted_out(contact_id)
        ghl.add_tags(contact_id, ["opted-out"])
        return

    # ---- writeback happens regardless of whether we send
    est_value = store.est_value(contact_id)  # None until you wire a valuation source
    priority = deal_priority(turn.extracted, turn.likelihood_to_sell, est_value)

    ex = turn.extracted
    ghl.update_custom_fields(
        contact_id,
        {
            "asking_price": ex.asking_price,
            "back_taxes_liens": ex.back_taxes_or_liens,
            "road_access": ex.road_access,
            "wetlands_flood": ex.wetlands_or_flood,
            "utilities": ex.utilities,
            "acreage": ex.acreage,
            "timeline": ex.timeline,
            "motivation": ex.motivation,
            "callback_time": ex.callback_time,
            "sentiment": turn.sentiment,
            "likelihood_to_sell": turn.likelihood_to_sell,
            "deal_priority": priority,
        },
    )
    tags = [f"sentiment-{turn.sentiment}", f"priority-{priority}"]
    if turn.ready_for_handoff:
        tags.append("ready-for-handoff")
    if needs_valuation(ex, est_value):
        tags.append("needs-valuation")
    ghl.add_tags(contact_id, tags)

    store.save_turn(contact_id, turn, priority, telemetry)

    if turn.escalate_to_human:
        store.escalate(contact_id, turn.escalation_reason or "model_escalation")
        ghl.add_tags(contact_id, ["escalated"])
        return  # a human takes it from here — the bot says nothing

    if not turn.send_reply or not turn.reply_text:
        return

    # ---- the single send chokepoint
    decision = g.can_send(
        contact_opted_out=store.is_opted_out(contact_id),
        msgs_last_24h=store.msgs_last_24h(contact_id),
        ai_turns_this_convo=store.ai_turns(contact_id),
    )
    if not decision.allowed:
        log.info("send blocked (%s): %s", decision.reason, contact_id)
        if decision.reason == "quiet_hours":
            store.queue_for_window(contact_id, turn.reply_text, g.next_send_window())
        elif decision.reason == "max_ai_turns":
            store.escalate(contact_id, "hit max AI turns")
        return

    time.sleep(g.reply_delay_seconds())  # look human, not like a bot

    ghl.send_sms(contact_id, turn.reply_text)
    store.record_send(contact_id)
    log.info("replied: %s", contact_id)


@app.get("/health")
def health():
    return {"ok": True, "kill_switch": g.kill_switch_on()}
