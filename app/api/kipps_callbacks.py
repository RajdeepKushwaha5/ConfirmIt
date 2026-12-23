"""Endpoints Kipps calls: the Flow agent's API node, the AI agent's API function, the voice end-of-call webhook.

Every path carries the secret callback token, and every request must name an order AND the phone it belongs
to, so a caller that guessed one of them cannot change anything. Answers are fast (Flow API node timeout: 10 s).
"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_session, get_settings_dep, require_callback_token
from app.api.schemas import ActionIn, ActionOut, LookupIn
from app.config import Settings
from app.core.phone import InvalidPhoneError, mask, normalise_in
from app.models import CallRecord, Order
from app.services.actions import ActionError, apply_action, find_order

log = logging.getLogger("confirmit.kipps_callbacks")
router = APIRouter(prefix="/kipps/{token}")

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]

STAGE_WORDS = {
    "awaiting_confirmation": "waiting for your confirmation", "confirmed": "confirmed, getting ready to ship",
    "address_fixed": "updated with your new address", "on_hold": "on hold until you confirm",
    "cancelled": "cancelled", "shipped": "shipped", "out_for_delivery": "out for delivery today",
    "delivery_failed": "not delivered yet: the courier could not deliver it",
    "rescue_scheduled": "booked for another delivery attempt", "delivered": "delivered",
    "returned": "returned to the seller", "needs_human": "with our support team", "placed": "placed",
}


ASK_LAST4 = "Please share the last 4 digits of the phone number used for this order."
NO_MATCH = "No order matches that number and phone."


class NeedsProofError(Exception):
    """The request names an order but carries neither the buyer's phone nor the last 4 digits."""


def _known_phone(*candidates: str) -> str | None:
    """The first real phone among body / ?phone= / X-Buyer-Phone. Unfilled {{placeholders}} are ignored."""
    for value in (c.strip() for c in candidates if c):
        if "{{" in value:
            log.info("ignoring an unfilled placeholder in the phone field")
            continue
        try:
            return normalise_in(value)
        except InvalidPhoneError:
            continue
    return None


def verified_order(session: Session, order_id: str, phone: str | None, last4: str) -> Order:
    """Proof of ownership: the full phone matches, or (when Kipps cannot pass the phone) the last 4 digits do."""
    if phone:
        return find_order(session, order_id, phone)
    if len(last4) != 4 or not last4.isdigit():
        raise NeedsProofError
    order = session.scalar(select(Order).where(Order.order_id == order_id.strip()))
    if order is None or order.phone[-4:] != last4:
        raise ActionError("order not found")
    return order


@router.post("/action", response_model=ActionOut)
def customer_action(
    token: str, body: ActionIn, session: SessionDep, settings: SettingsDep, phone: str = "", channel: str = "",
    x_buyer_phone: Annotated[str, Header()] = "",
) -> ActionOut:
    """channel=voice marks a decision taken on the Hindi call (the voice agent's function URL sets it)."""
    require_callback_token(token, settings)
    data = body.model_dump(include={"address", "pincode", "date", "reason", "statement", "summary"})
    buyer = _known_phone(body.phone, phone, x_buyer_phone)
    actor = "voice" if channel == "voice" else "customer"
    try:
        order = verified_order(session, body.order_id, buyer, body.last4)
        result = apply_action(session, order, body.action, data, actor=actor)
    except NeedsProofError:
        return ActionOut(ok=False, order_id=body.order_id, stage="", reply=ASK_LAST4)
    except ActionError as exc:
        session.rollback()
        log.info("action %s refused for %s: %s", body.action, mask(buyer or "unknown"), exc)
        return ActionOut(ok=False, order_id=body.order_id, stage="", reply=str(exc))
    session.commit()
    return ActionOut(ok=True, order_id=result.order_id, stage=result.stage, reply=result.reply)


@router.post("/lookup")
def order_lookup(
    token: str, body: LookupIn, session: SessionDep, settings: SettingsDep, phone: str = "",
    x_buyer_phone: Annotated[str, Header()] = "",
) -> dict[str, object]:
    """Answer only from our data, and only if the last 4 digits match the phone on the order."""
    require_callback_token(token, settings)
    buyer = _known_phone(body.phone, phone, x_buyer_phone)
    try:
        order = verified_order(session, body.order_id, buyer, body.last4)
    except (ActionError, NeedsProofError):
        return {"found": False, "message": NO_MATCH}
    if order.phone[-4:] != body.last4:
        return {"found": False, "message": NO_MATCH}
    return {
        "found": True, "order_id": order.order_id, "status": STAGE_WORDS.get(order.stage, order.stage),
        "items": order.items_summary, "amount_rupees": order.amount, "payment": order.payment,
        "redelivery_date": order.redelivery_date or None,
    }


def _first(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str | int) and str(value).strip():
            return str(value).strip()
    return ""


MAX_DEPTH = 4
TRANSCRIPT_LIMIT = 4000


def _deep(payload: Any, *keys: str, depth: int = 0) -> Any:
    """The first value under any of keys, searching nested objects (Kipps' webhook shape varies by call type)."""
    if not isinstance(payload, dict) or depth > MAX_DEPTH:
        return None
    for key in keys:
        value = payload.get(key)
        if value not in (None, "", [], {}):
            return value
    for value in payload.values():
        found = _deep(value, *keys, depth=depth + 1)
        if found not in (None, "", [], {}):
            return found
    return None


def _text(value: Any) -> str:
    return str(value).strip() if isinstance(value, str | int) else ""


def call_decision(payload: dict[str, Any]) -> tuple[str, str, str]:
    """(order_id, phone, decision) from an end-of-call webhook. The voice agent saves user_data.decision as
    confirm / cancel; the order id and phone come from the placeholders the call was started with."""
    decision = _text(_deep(payload, "decision", "outcome")).lower()
    phone = _text(_deep(payload, "phone", "phone_number", "to_number"))
    return _text(_deep(payload, "order_id")), phone, decision


def _transcript(value: Any) -> str:
    if isinstance(value, list):
        lines = [f"{t.get('role', t.get('speaker', '?'))}: {t.get('content', t.get('text', ''))}"
                 for t in value if isinstance(t, dict)]
        value = "\n".join(lines)
    return _text(value)[:TRANSCRIPT_LIMIT]


def _keep_call(session: Session, payload: dict[str, Any], order_id: str, decision: str) -> None:
    """Store the call's summary and transcript on the order, whether or not a decision was taken."""
    order = session.scalar(select(Order).where(Order.order_id == order_id)) if order_id else None
    if order is None:
        return
    duration = _deep(payload, "duration_seconds", "duration", "call_duration")
    session.add(CallRecord(
        order_pk=order.id, decision=decision if decision in ("confirm", "cancel") else "",
        summary=_text(_deep(payload, "summary", "call_summary"))[:1000],
        transcript=_transcript(_deep(payload, "transcript", "conversation")),
        duration_seconds=int(duration) if isinstance(duration, int | float) else 0,
    ))


@router.post("/call-ended")
async def call_ended(token: str, request: Request, session: SessionDep, settings: SettingsDep) -> dict[str, object]:
    require_callback_token(token, settings)
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "expected JSON") from exc
    payload = payload if isinstance(payload, dict) else {}
    log.info("call ended; payload keys: %s", sorted(payload)[:20])
    order_id, phone, decision = call_decision(payload)
    _keep_call(session, payload, order_id, decision)
    session.commit()
    if decision not in ("confirm", "cancel") or not order_id or not phone:
        log.info("call ended without a usable decision for order %s", order_id or "?")
        return {"ok": True, "applied": False}
    try:
        buyer = _known_phone(phone)
        if buyer is None:
            return {"ok": False, "applied": False, "error": "invalid phone"}
        order = find_order(session, order_id, buyer)
        data = {"reason": "cancelled on the confirmation call"} if decision == "cancel" else {}
        result = apply_action(session, order, decision, data, actor="voice")
    except ActionError as exc:
        session.rollback()
        return {"ok": False, "applied": False, "error": str(exc)}
    session.commit()
    return {"ok": True, "applied": True, "stage": result.stage}
