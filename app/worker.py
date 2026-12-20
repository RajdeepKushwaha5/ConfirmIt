"""Durable job runner. Jobs are rows, so they survive restarts; a claim is an atomic UPDATE, so two workers
never run the same job. Failed jobs retry with backoff, then stop and alert the seller."""

import logging
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db import utcnow
from app.integrations.kipps import KippsError, KippsPort
from app.integrations.payloads import contact_payload, lead_payload
from app.models import Job, Order
from app.services import state
from app.services.deadline import run_confirm_deadline

log = logging.getLogger("confirmit.worker")

MAX_JOB_ATTEMPTS = 5
RETRY_BASE_SECONDS = 15
BATCH_SIZE = 20


def claim_due(session: Session, limit: int = BATCH_SIZE) -> list[int]:
    now = utcnow()
    ids = session.scalars(
        select(Job.id).where(Job.status == "pending", Job.run_at <= now).order_by(Job.run_at).limit(limit)
    ).all()
    claimed: list[int] = []
    for job_id in ids:
        result = session.execute(
            update(Job).where(Job.id == job_id, Job.status == "pending")
            .values(status="running", attempts=Job.attempts + 1)
        )
        if result.rowcount == 1:  # type: ignore[attr-defined]
            claimed.append(job_id)
    session.commit()
    return claimed


def _execute(session: Session, job: Job, order: Order | None, kipps: KippsPort, settings: Settings) -> str:
    if order is None:
        return "no order"
    if job.kind == state.SYNC_CONTACT:
        kipps.upsert_contact(contact_payload(order))
    elif job.kind == state.TRIGGER_CONFIRM:
        kipps.trigger_campaign(settings.kipps_confirm_webhook_url or "campaign-a", lead_payload(order))
    elif job.kind == state.TRIGGER_NDR:
        kipps.trigger_campaign(settings.kipps_ndr_webhook_url or "campaign-b", lead_payload(order))
    elif job.kind == state.SEND_UPDATE:
        status_text = str(job.payload.get("status_text", order.stage))
        kipps.send_template(order.phone, f"{settings.template_order_update}_{order.language}",
                            [order.first_name, order.order_id, status_text])
    elif job.kind == state.CONFIRM_DEADLINE:
        return run_confirm_deadline(session, order)
    elif job.kind == state.NOTIFY_SELLER:
        log.info("seller alert for %s: %s", order.order_id, job.payload.get("message"))
    else:
        raise ValueError(f"unknown job kind {job.kind}")
    return "ok"


def _fail(session: Session, job: Job, order: Order | None, error: Exception) -> None:
    job.last_error = str(error)[:500]
    retryable = not isinstance(error, KippsError) or error.retryable
    if retryable and job.attempts < MAX_JOB_ATTEMPTS:
        job.status = "pending"
        job.run_at = utcnow() + timedelta(seconds=RETRY_BASE_SECONDS * 2 ** (job.attempts - 1))
        return
    job.status = "failed"
    if order is not None and job.kind != state.NOTIFY_SELLER:
        state.add_tags(order, "kipps-failed")
        state.enqueue(session, state.NOTIFY_SELLER, order, {"message": f"Could not complete {job.kind}: {error}"})


def run_one(factory: sessionmaker[Session], job_id: int, kipps: KippsPort, settings: Settings) -> str:
    with factory() as session:
        job = session.get(Job, job_id)
        if job is None:
            return "missing"
        order = session.get(Order, job.order_pk) if job.order_pk else None
        try:
            outcome = _execute(session, job, order, kipps, settings)
        except Exception as exc:  # any failure is recorded on the job and retried or alerted, never lost
            session.rollback()
            job = session.get(Job, job_id)
            order = session.get(Order, job.order_pk) if job and job.order_pk else None
            if job is None:
                return "missing"
            log.warning("job %s (%s) failed: %s", job.id, job.kind, exc)
            _fail(session, job, order, exc)
            session.commit()
            return "failed"
        job.status = "done"
        session.commit()
        return outcome


def run_due_jobs(factory: sessionmaker[Session], kipps: KippsPort, settings: Settings) -> int:
    with factory() as session:
        claimed = claim_due(session)
    for job_id in claimed:
        run_one(factory, job_id, kipps, settings)
    return len(claimed)
