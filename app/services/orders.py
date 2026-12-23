"""New orders: validate, score risk, save, and start the confirmation flow."""

import json
import re
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core import risk
from app.core.phone import InvalidPhoneError, normalise_in
from app.core.pincodes import rto_rate
from app.core.stages import Stage
from app.db import utcnow
from app.models import Order
from app.services.state import (
    CONFIRM_DEADLINE,
    CONFIRM_REMINDER,
    SYNC_CONTACT,
    TRIGGER_CONFIRM,
    add_tags,
    enqueue,
    first_seen,
    move,
)

_PINCODE = re.compile(r"^\d{6}$")


class OrderInputError(ValueError):
    """The order cannot be accepted as given."""


@dataclass(frozen=True)
class NewOrder:
    order_id: str
    phone: str
    first_name: str
    items_summary: str
    amount: int
    address: str
    pincode: str
    language: str = "en"
    payment: str = "cod"
    consent: bool = False


def _history(session: Session, phone: str, first_name: str) -> tuple[bool, int, bool]:
    """(is_first_order, cod_orders_last_24h, name_mismatch) for this phone."""
    since = utcnow() - timedelta(hours=24)
    past = session.scalars(select(Order).where(Order.phone == phone)).all()
    recent_cod = session.scalar(
        select(func.count()).select_from(Order)
        .where(Order.phone == phone, Order.payment == "cod", Order.created_at >= since)
    ) or 0
    mismatch = any(o.first_name.casefold() != first_name.casefold() for o in past)
    return not past, int(recent_cod), mismatch


def _validate(new: NewOrder) -> str:
    try:
        phone = normalise_in(new.phone)
    except InvalidPhoneError as exc:
        raise OrderInputError(str(exc)) from exc
    if not _PINCODE.match(new.pincode.strip()):
        raise OrderInputError("pincode must be 6 digits")
    if new.amount <= 0:
        raise OrderInputError("amount must be positive")
    if new.payment not in ("cod", "prepaid"):
        raise OrderInputError("payment must be cod or prepaid")
    if new.language not in ("en", "hi"):
        raise OrderInputError("language must be en or hi")
    return phone


def create_order(session: Session, new: NewOrder, settings: Settings) -> tuple[Order, bool]:
    """Returns (order, created). A repeated order_id returns the existing order with created=False."""
    phone = _validate(new)
    if not first_seen(session, f"order:{new.order_id}"):
        existing = session.scalar(select(Order).where(Order.order_id == new.order_id))
        if existing is None:
            raise OrderInputError("duplicate order event without a stored order")
        return existing, False

    is_first, recent_cod, mismatch = _history(session, phone, new.first_name)
    result = risk.score(risk.RiskInput(
        order_amount=new.amount, store_median=settings.store_median_amount, address=new.address,
        is_first_order=is_first, pincode_rto_rate=rto_rate(new.pincode),
        cod_orders_last_24h=recent_cod if new.payment == "cod" else 0, name_mismatch=mismatch,
    ))
    order = Order(
        order_id=new.order_id, phone=phone, first_name=new.first_name.strip()[:80],
        items_summary=new.items_summary.strip()[:200], amount=new.amount, address=new.address.strip()[:400],
        pincode=new.pincode.strip(), language=new.language, payment=new.payment,
        consent_at=utcnow() if new.consent else None, risk_score=result.score, risk_band=result.band.value,
        risk_reasons_json=json.dumps(list(result.reasons)),
    )
    session.add(order)
    session.flush()
    _start_flow(session, order, settings)
    return order, True


def _start_flow(session: Session, order: Order, settings: Settings) -> None:
    add_tags(order, order.payment, f"risk-{order.risk_band}")
    if order.amount >= settings.handoff_amount:
        add_tags(order, "high-value")
    if order.payment == "prepaid":
        move(session, order, Stage.CONFIRMED, "prepaid order", "system")
        return
    move(session, order, Stage.AWAITING_CONFIRMATION, "COD order placed", "system")
    if order.consent_at is None:
        add_tags(order, "no-consent")  # no WhatsApp or calls without consent; the seller decides
        enqueue(session, SYNC_CONTACT, order)
    else:
        enqueue(session, TRIGGER_CONFIRM, order)
        if settings.confirm_reminder_minutes < settings.confirm_deadline_minutes:
            remind_at = utcnow() + timedelta(minutes=settings.confirm_reminder_minutes)
            enqueue(session, CONFIRM_REMINDER, order, run_at=remind_at)
    deadline = utcnow() + timedelta(minutes=settings.confirm_deadline_minutes)
    enqueue(session, CONFIRM_DEADLINE, order, run_at=deadline)
