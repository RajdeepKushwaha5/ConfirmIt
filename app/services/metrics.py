"""Dashboard numbers. The headline is an estimate: (orders cancelled before shipping + failed deliveries
rescued and then delivered) x the configured cost of one returned COD parcel."""

from dataclasses import asdict, dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditEvent, Order

SHIPPED_STAGES = ("shipped", "out_for_delivery", "delivery_failed", "rescue_scheduled", "delivered", "returned")


@dataclass(frozen=True)
class Metrics:
    orders: int
    by_stage: dict[str, int]
    confirm_requests: int
    confirmed_by_customer: int
    confirmation_rate: float
    cancelled_before_ship: int
    on_hold: int
    failed_deliveries: int
    rescued: int
    rescued_delivered: int
    returned: int
    rto_cost_rupees: int
    rto_prevented_rupees: int

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def _count(session: Session, *conditions: object) -> int:
    return int(session.scalar(select(func.count()).select_from(Order).where(*conditions)) or 0)  # type: ignore[arg-type]


def compute(session: Session, rto_cost: int) -> Metrics:
    by_stage = dict(session.execute(select(Order.stage, func.count()).group_by(Order.stage)).all())
    confirm_requests = _count(session, Order.payment == "cod", Order.consent_at.is_not(None))
    confirmed = int(session.scalar(
        select(func.count(func.distinct(AuditEvent.order_pk)))
        .where(AuditEvent.to_stage == "confirmed", AuditEvent.actor.in_(("customer", "voice")))
    ) or 0)
    cancelled_before_ship = _count(session, Order.stage == "cancelled")
    rescued = _count(session, Order.tags_json.like('%"rescued"%'))
    rescued_delivered = _count(session, Order.tags_json.like('%"rescued"%'), Order.stage == "delivered")
    return Metrics(
        orders=sum(by_stage.values()),
        by_stage=by_stage,
        confirm_requests=confirm_requests,
        confirmed_by_customer=confirmed,
        confirmation_rate=round(confirmed / confirm_requests, 3) if confirm_requests else 0.0,
        cancelled_before_ship=cancelled_before_ship,
        on_hold=by_stage.get("on_hold", 0),
        failed_deliveries=_count(session, Order.ndr_attempt > 0),
        rescued=rescued,
        rescued_delivered=rescued_delivered,
        returned=by_stage.get("returned", 0),
        rto_cost_rupees=rto_cost,
        rto_prevented_rupees=(cancelled_before_ship + rescued_delivered) * rto_cost,
    )
