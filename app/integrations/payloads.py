"""What we send to Kipps about an order. Only order-relevant fields leave our system (PII minimisation)."""

from typing import Any

from app.models import Order

CUSTOM_FIELDS = (
    "order_id", "order_amount", "items_summary", "pincode", "address_short", "risk_score", "risk_reasons",
    "order_stage", "language", "stage_updated_at", "last_event", "ndr_reason", "ndr_attempt", "handoff_summary",
)


def custom_fields(order: Order) -> dict[str, str | int]:
    """Keyed by custom-field name (checked against the live API, 19 Dec). Number fields take ints."""
    values: dict[str, str | int] = {
        "order_id": order.order_id,
        "order_amount": order.amount,
        "items_summary": order.items_summary,
        "pincode": order.pincode,
        "address_short": order.address_short,
        "risk_score": order.risk_score,
        "risk_reasons": "; ".join(order.risk_reasons) or "none",
        "order_stage": order.stage,
        "language": order.language,
        "stage_updated_at": order.stage_updated_at.strftime("%Y-%m-%d %H:%M UTC"),
        "last_event": order.last_event,
        "ndr_reason": order.ndr_reason,
        "ndr_attempt": order.ndr_attempt,
        "handoff_summary": order.handoff_summary,
    }
    return {name: values[name] for name in CUSTOM_FIELDS}


def contact_payload(order: Order) -> dict[str, Any]:
    """Body for POST /api/v1/contacts/contacts/ (Kipps merges by phone_number)."""
    return {
        "phone_number": order.phone,
        "first_name": order.first_name,
        "tags": order.tags,
        "custom_fields": custom_fields(order),
        "source": "WORKFLOW_WEBHOOK",
    }


def lead_payload(order: Order) -> dict[str, Any]:
    """Body for a campaign's API/Webhook trigger. Map each key to a contact field in the trigger node.

    `order_stage` is left out on purpose: Kipps routers read lead data before the contact, and the stage in the
    lead would be frozen at trigger time. Routers must see the live stage on the Contact.
    """
    fields = {k: v for k, v in custom_fields(order).items() if k != "order_stage"}
    return {"phone": order.phone, "first_name": order.first_name, **fields}
