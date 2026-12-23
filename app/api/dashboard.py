"""Read-only views for the seller dashboard, plus a demo reset. Phones are always masked."""

import json
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.deps import get_session, get_settings_dep
from app.config import Settings
from app.core.phone import mask
from app.integrations.kipps import RecordingKipps
from app.models import AuditEvent, CallRecord, InboundEvent, Job, Order
from app.services import state
from app.services.actions import ActionError, apply_action
from app.services.metrics import compute

router = APIRouter(prefix="/api")

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
LIST_LIMIT = 100


def order_view(order: Order) -> dict[str, object]:
    return {
        "order_id": order.order_id, "phone": mask(order.phone), "first_name": order.first_name,
        "items": order.items_summary, "amount": order.amount, "payment": order.payment,
        "language": order.language, "stage": order.stage, "risk_score": order.risk_score,
        "risk_band": order.risk_band, "risk_reasons": order.risk_reasons, "tags": order.tags,
        "ndr_attempt": order.ndr_attempt, "ndr_reason": order.ndr_reason,
        "redelivery_date": order.redelivery_date, "handoff_summary": order.handoff_summary,
        "consent": order.consent_at is not None, "created_at": order.created_at.isoformat(),
        "stage_updated_at": order.stage_updated_at.isoformat(),
    }


@router.get("/dashboard")
def dashboard(request: Request, session: SessionDep, settings: SettingsDep) -> dict[str, object]:
    alerts = session.execute(
        select(Job, Order.order_id).join(Order, Job.order_pk == Order.id)
        .where(Job.kind == state.NOTIFY_SELLER).order_by(Job.id.desc()).limit(20)
    ).all()
    kipps = request.app.state.kipps
    return {
        "metrics": compute(session, settings.rto_cost_rupees).as_dict(),
        "alerts": [{"order_id": oid, "message": job.payload.get("message"), "at": job.created_at.isoformat()}
                   for job, oid in alerts],
        "kipps_mode": "live" if settings.kipps_live else "demo (calls recorded, not sent)",
        "kipps_recorded": [{"call": name, "payload": _masked(payload)}
                           for name, payload in (kipps.calls[-15:] if isinstance(kipps, RecordingKipps) else [])],
    }


def _masked(payload: dict[str, object]) -> dict[str, object]:
    out = dict(payload)
    for key in ("phone", "phone_number", "to"):
        if isinstance(out.get(key), str):
            out[key] = mask(str(out[key]))
    return out


CHANNEL = {"customer": "buyer on WhatsApp", "voice": "buyer on the Hindi call", "courier": "courier",
           "system": "ConfirmIt", "agent": "support agent"}
ACTIVITY_LIMIT = 25


@router.get("/activity")
def activity(session: SessionDep) -> list[dict[str, object]]:
    """The latest stage changes across all orders, newest first, for the dashboard's live feed."""
    rows = session.execute(
        select(AuditEvent, Order.order_id, Order.first_name).join(Order, AuditEvent.order_pk == Order.id)
        .order_by(AuditEvent.id.desc()).limit(ACTIVITY_LIMIT)
    ).all()
    return [{"order_id": oid, "buyer": name, "from": a.from_stage, "to": a.to_stage, "cause": a.cause,
             "actor": a.actor, "channel": CHANNEL.get(a.actor, a.actor), "at": a.at.isoformat()}
            for a, oid, name in rows]


@router.get("/orders")
def list_orders(session: SessionDep) -> list[dict[str, object]]:
    orders = session.scalars(select(Order).order_by(Order.id.desc()).limit(LIST_LIMIT)).all()
    return [order_view(o) for o in orders]


@router.get("/orders/{order_id}")
def order_detail(order_id: str, session: SessionDep) -> dict[str, object]:
    order = session.scalar(select(Order).where(Order.order_id == order_id))
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "order not found")
    audit = session.scalars(select(AuditEvent).where(AuditEvent.order_pk == order.id).order_by(AuditEvent.id)).all()
    jobs = session.scalars(select(Job).where(Job.order_pk == order.id).order_by(Job.id)).all()
    calls = session.scalars(
        select(CallRecord).where(CallRecord.order_pk == order.id).order_by(CallRecord.id.desc())).all()
    return {
        **order_view(order),
        "audit": [{"from": a.from_stage, "to": a.to_stage, "cause": a.cause, "actor": a.actor,
                   "at": a.at.isoformat()} for a in audit],
        "jobs": [{"kind": j.kind, "status": j.status, "attempts": j.attempts, "run_at": j.run_at.isoformat(),
                  "last_error": j.last_error, "payload": json.loads(j.payload_json)} for j in jobs],
        "calls": [{"decision": c.decision, "summary": c.summary, "transcript": c.transcript,
                   "duration_seconds": c.duration_seconds, "at": c.at.isoformat()} for c in calls],
    }


class SimCustomerIn(BaseModel):
    order_id: str = Field(min_length=1, max_length=40)
    action: str = Field(min_length=1, max_length=20)
    date: str = ""
    address: str = ""
    pincode: str = ""
    reason: str = ""


@router.post("/sim/customer")
def simulate_customer(body: SimCustomerIn, session: SessionDep, settings: SettingsDep) -> dict[str, object]:
    """Demo only: apply what a buyer would tap in WhatsApp, for rehearsals without sending messages."""
    if not settings.demo_mode:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    order = session.scalar(select(Order).where(Order.order_id == body.order_id))
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "order not found")
    try:
        result = apply_action(session, order, body.action, body.model_dump(exclude={"order_id", "action"}),
                              actor="customer")
    except ActionError as exc:
        session.rollback()
        return {"ok": False, "reply": str(exc), "stage": order.stage}
    session.commit()
    return {"ok": True, "reply": result.reply, "stage": result.stage}


KIPPS_VOICE_IFRAME = "https://app.kipps.ai/iframe-voice-bot/{agent}/call?"


@router.get("/call/{order_id}")
def call_params(order_id: str, session: SessionDep, settings: SettingsDep) -> dict[str, object]:
    """Demo only: the Kipps voice agent's web embed for one order. In production Campaign C places a phone call
    with the same agent; the browser call needs no calling number. Values fill the agent's {{placeholders}}."""
    if not settings.demo_mode or not settings.kipps_voice_agent_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    order = session.scalar(select(Order).where(Order.order_id == order_id))
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "order not found")
    params = {
        "caller_id": f"confirmit-{order.order_id}", "phone_number": order.phone, "caller_name": order.first_name,
        "first_name": order.first_name, "order_id": order.order_id, "order_amount": str(order.amount),
        "items_summary": order.items_summary, "address_short": order.address_short, "language": order.language,
    }
    url = KIPPS_VOICE_IFRAME.format(agent=settings.kipps_voice_agent_id) + urlencode(params)
    return {"embed_url": url, "order": order_view(order)}


@router.post("/demo/reset")
def demo_reset(request: Request, session: SessionDep, settings: SettingsDep) -> dict[str, bool]:
    if not settings.demo_mode:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    for table in (Job, AuditEvent, CallRecord, InboundEvent, Order):
        session.execute(delete(table))
    session.commit()
    kipps = request.app.state.kipps
    if isinstance(kipps, RecordingKipps):
        kipps.calls.clear()
    return {"ok": True}
