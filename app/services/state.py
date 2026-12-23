"""The one place an order changes stage: checks the transition, writes the audit row, queues the Kipps sync."""

import json
from datetime import datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.stages import Stage, check_transition
from app.db import utcnow
from app.models import AuditEvent, InboundEvent, Job, Order

SYNC_CONTACT = "kipps_sync_contact"
TRIGGER_CONFIRM = "kipps_trigger_confirm"
TRIGGER_NDR = "kipps_trigger_ndr"
SEND_UPDATE = "kipps_send_update"
CONFIRM_DEADLINE = "confirm_deadline"
CONFIRM_REMINDER = "confirm_reminder"  # still unconfirmed: WhatsApp reminder, and a call for high-risk orders
TRIGGER_CALL = "kipps_trigger_call"
NOTIFY_SELLER = "notify_seller"


def first_seen(session: Session, key: str) -> bool:
    """Record an inbound event key. False if it was already processed (duplicate delivery)."""
    try:
        with session.begin_nested():
            session.add(InboundEvent(key=key))
    except IntegrityError:
        return False
    return True


def enqueue(
    session: Session, kind: str, order: Order | None, payload: dict[str, object] | None = None,
    run_at: datetime | None = None,
) -> Job:
    job = Job(
        kind=kind, order_pk=order.id if order else None, payload_json=json.dumps(payload or {}),
        run_at=run_at or utcnow(),
    )
    session.add(job)
    return job


def add_tags(order: Order, *tags: str) -> None:
    merged = list(dict.fromkeys([*order.tags, *tags]))
    order.tags_json = json.dumps(merged)


def remove_tags(order: Order, *tags: str) -> None:
    order.tags_json = json.dumps([tag for tag in order.tags if tag not in tags])


def move(session: Session, order: Order, target: Stage, cause: str, actor: str) -> bool:
    """Move the order to target. Returns False (no change) if it is already there; raises on an illegal move."""
    current = Stage(order.stage)
    if current is target:
        return False
    check_transition(current, target)
    now = utcnow()
    order.stage = target.value
    order.stage_updated_at = now
    order.last_event = cause[:120]
    session.add(AuditEvent(order_pk=order.id, from_stage=current.value, to_stage=target.value,
                           cause=cause[:200], actor=actor, at=now))
    enqueue(session, SYNC_CONTACT, order)
    return True
