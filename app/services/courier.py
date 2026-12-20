"""Courier events (shipped, out for delivery, delivered, failed attempt) applied to the order."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.stages import IllegalTransitionError, Stage
from app.models import Order
from app.services.state import (
    NOTIFY_SELLER,
    SEND_UPDATE,
    TRIGGER_NDR,
    add_tags,
    enqueue,
    first_seen,
    move,
    remove_tags,
)

EVENTS = ("shipped", "out_for_delivery", "delivered", "ndr")

STATUS_TEXT = {
    "shipped": {"en": "shipped", "hi": "भेज दिया गया"},
    "out_for_delivery": {"en": "out for delivery today", "hi": "आज डिलीवरी के लिए निकल चुका"},
}


class CourierEventError(ValueError):
    pass


def apply_courier_event(
    session: Session, settings: Settings, order_id: str, event: str, reason: str = "", event_id: str = "",
) -> tuple[Order, bool]:
    """Returns (order, applied). A repeated event_id is ignored (applied=False)."""
    if event not in EVENTS:
        raise CourierEventError(f"unknown courier event {event!r}")
    order = session.scalar(select(Order).where(Order.order_id == order_id))
    if order is None:
        raise CourierEventError("order not found")
    if event_id and not first_seen(session, f"courier:{event_id}"):
        return order, False
    try:
        _apply(session, settings, order, event, reason.strip()[:120])
    except IllegalTransitionError as exc:
        raise CourierEventError(f"cannot apply {event} to an order that is {order.stage}") from exc
    return order, True


def _apply(session: Session, settings: Settings, order: Order, event: str, reason: str) -> None:
    if event == "delivered":
        remove_tags(order, "ndr-open")
        move(session, order, Stage.DELIVERED, "delivered", "courier")
    elif event == "ndr":
        _failed_attempt(session, settings, order, reason or "not given")
    else:
        target = Stage.SHIPPED if event == "shipped" else Stage.OUT_FOR_DELIVERY
        move(session, order, target, event.replace("_", " "), "courier")
        if order.consent_at is not None:
            enqueue(session, SEND_UPDATE, order, {"status_text": STATUS_TEXT[event][order.language]})


def _failed_attempt(session: Session, settings: Settings, order: Order, reason: str) -> None:
    order.ndr_attempt += 1
    order.ndr_reason = reason
    move(session, order, Stage.DELIVERY_FAILED, f"delivery attempt {order.ndr_attempt} failed: {reason}", "courier")
    if order.ndr_attempt >= settings.max_delivery_attempts:
        remove_tags(order, "ndr-open")
        move(session, order, Stage.RETURNED, f"returned after {order.ndr_attempt} failed attempts", "courier")
        enqueue(session, NOTIFY_SELLER, order, {"message": f"Order returned to origin ({reason})"})
        return
    add_tags(order, "ndr-open")
    if order.ndr_attempt >= 2:
        add_tags(order, "second-failure")
        enqueue(session, NOTIFY_SELLER, order, {"message": "Second failed delivery: please call the customer"})
    if order.consent_at is not None:
        enqueue(session, TRIGGER_NDR, order)
