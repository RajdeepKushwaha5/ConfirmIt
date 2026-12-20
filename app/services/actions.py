"""What the buyer chose (from the Kipps Flow agent's API node or the voice agent), applied to the order."""

import re
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.stages import IllegalTransitionError, Stage
from app.models import Order
from app.services.state import NOTIFY_SELLER, add_tags, enqueue, move, remove_tags

_PINCODE = re.compile(r"^\d{6}$")

ACTIONS = ("confirm", "change_address", "cancel", "new_date", "fix_address", "no_call", "handoff")

REPLIES = {
    "confirm": {"en": "Thank you! Your order is confirmed and will ship soon.",
                "hi": "धन्यवाद! आपका ऑर्डर कन्फ़र्म हो गया है और जल्द भेजा जाएगा।"},
    "change_address": {"en": "Address updated. Your order is confirmed.",
                       "hi": "पता अपडेट हो गया। आपका ऑर्डर कन्फ़र्म है।"},
    "cancel": {"en": "Your order has been cancelled. Nothing will be shipped.",
               "hi": "आपका ऑर्डर रद्द कर दिया गया है। कुछ नहीं भेजा जाएगा।"},
    "new_date": {"en": "Done. The courier will try again on {date}.",
                 "hi": "हो गया। कूरियर {date} को फिर से डिलीवरी करेगा।"},
    "fix_address": {"en": "Address updated. The courier will try again at the new address.",
                    "hi": "पता अपडेट हो गया। कूरियर नए पते पर फिर से डिलीवरी करेगा।"},
    "no_call": {"en": "Sorry about that. A team member will look into it and contact you.",
                "hi": "इसके लिए खेद है। हमारी टीम इसकी जाँच करके आपसे संपर्क करेगी।"},
    "handoff": {"en": "A team member will reply to you here shortly.",
                "hi": "हमारी टीम का कोई सदस्य जल्द ही यहाँ जवाब देगा।"},
}


class ActionError(ValueError):
    """The action is unknown, its data is invalid, or it does not fit the order's current stage."""


@dataclass(frozen=True)
class ActionResult:
    order_id: str
    stage: str
    reply: str


def find_order(session: Session, order_id: str, phone: str) -> Order:
    """Both must match: a caller that knows only one of them cannot touch the order."""
    order = session.scalar(select(Order).where(Order.order_id == order_id.strip()))
    if order is None or order.phone != phone:
        raise ActionError("order not found")
    return order


def _valid_address(data: dict[str, str]) -> tuple[str, str]:
    address, pincode = data.get("address", "").strip(), data.get("pincode", "").strip()
    if len(address) < 10 or not _PINCODE.match(pincode):
        raise ActionError("address must be at least 10 characters and pincode 6 digits")
    return address, pincode


def _valid_date(data: dict[str, str]) -> str:
    raw = data.get("date", "").strip()
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError as exc:
        raise ActionError("date must be YYYY-MM-DD") from exc


def apply_action(session: Session, order: Order, action: str, data: dict[str, str], actor: str) -> ActionResult:
    handler = _HANDLERS.get(action)
    if handler is None:
        raise ActionError(f"unknown action {action!r}")
    try:
        handler(session, order, data, actor)
    except IllegalTransitionError as exc:
        raise ActionError(f"cannot {action} an order that is {order.stage}") from exc
    reply = REPLIES[action][order.language].format(date=order.redelivery_date)
    return ActionResult(order_id=order.order_id, stage=order.stage, reply=reply)


def _confirm(session: Session, order: Order, data: dict[str, str], actor: str) -> None:
    move(session, order, Stage.CONFIRMED, f"confirmed by {actor}", actor)


def _change_address(session: Session, order: Order, data: dict[str, str], actor: str) -> None:
    order.address, order.pincode = _valid_address(data)
    move(session, order, Stage.ADDRESS_FIXED, "address changed by customer", actor)
    move(session, order, Stage.CONFIRMED, "confirmed with new address", actor)


def _cancel(session: Session, order: Order, data: dict[str, str], actor: str) -> None:
    order.cancel_reason = data.get("reason", "not given").strip()[:120]
    move(session, order, Stage.CANCELLED, f"cancelled by customer: {order.cancel_reason}", actor)
    enqueue(session, NOTIFY_SELLER, order, {"message": f"Order cancelled before shipping ({order.cancel_reason})"})


def _new_date(session: Session, order: Order, data: dict[str, str], actor: str) -> None:
    order.redelivery_date = _valid_date(data)
    add_tags(order, "rescued")
    remove_tags(order, "ndr-open")
    move(session, order, Stage.RESCUE_SCHEDULED, f"re-delivery booked for {order.redelivery_date}", actor)


def _fix_address(session: Session, order: Order, data: dict[str, str], actor: str) -> None:
    order.address, order.pincode = _valid_address(data)
    add_tags(order, "rescued")
    remove_tags(order, "ndr-open")
    move(session, order, Stage.RESCUE_SCHEDULED, "re-delivery to corrected address", actor)


def _no_call(session: Session, order: Order, data: dict[str, str], actor: str) -> None:
    statement = data.get("statement", "customer says the courier never called or came").strip()[:300]
    add_tags(order, "fake-attempt")
    order.handoff_summary = (
        f"Delivery dispute on {order.order_id} (attempt {order.ndr_attempt}). Courier reason: "
        f"{order.ndr_reason or 'none'}. Customer: {statement}"
    )
    move(session, order, Stage.NEEDS_HUMAN, "fake delivery attempt reported", actor)
    enqueue(session, NOTIFY_SELLER, order, {"message": "Customer disputes the courier's delivery attempt"})


def _handoff(session: Session, order: Order, data: dict[str, str], actor: str) -> None:
    order.handoff_summary = data.get("summary", "").strip()[:1000] or "Customer asked for a person."
    move(session, order, Stage.NEEDS_HUMAN, f"handed to a person: {data.get('reason', 'requested')}", actor)
    enqueue(session, NOTIFY_SELLER, order, {"message": "Conversation handed to a human agent"})


_HANDLERS = {
    "confirm": _confirm, "change_address": _change_address, "cancel": _cancel, "new_date": _new_date,
    "fix_address": _fix_address, "no_call": _no_call, "handoff": _handoff,
}
