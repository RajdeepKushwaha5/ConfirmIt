"""The confirmation deadline: what happens to a COD order nobody confirmed in time."""

from sqlalchemy.orm import Session

from app.core.stages import Stage
from app.models import Order
from app.services.state import NOTIFY_SELLER, SEND_UPDATE, enqueue, move


def run_confirm_deadline(session: Session, order: Order) -> str:
    """High risk: hold it and alert the seller. Otherwise: ship, and tell the buyer they can still cancel.

    Returns what was done. An order that already moved on (confirmed, cancelled, ...) is left alone.
    """
    if order.stage != Stage.AWAITING_CONFIRMATION.value:
        return "skipped"
    if order.risk_band == "high":
        move(session, order, Stage.ON_HOLD, "no confirmation before deadline; high risk", "system")
        enqueue(session, NOTIFY_SELLER, order, {"message": "High-risk COD order unconfirmed: on hold"})
        return "held"
    move(session, order, Stage.SHIPPED, "no confirmation before deadline; low risk, shipped", "system")
    if order.consent_at is not None:
        text = {"en": "shipped (you can still cancel by replying here)",
                "hi": "भेज दिया गया (रद्द करने के लिए यहाँ जवाब दें)"}[order.language]
        enqueue(session, SEND_UPDATE, order, {"status_text": text})
    return "shipped"
