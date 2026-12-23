"""Tables: orders, their audit trail, durable jobs (the outbox), and seen inbound events (idempotency)."""

import json
from datetime import datetime

from sqlalchemy import ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.stages import Stage
from app.db import Base, utcnow


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(String(40), unique=True)
    phone: Mapped[str] = mapped_column(String(16), index=True)
    first_name: Mapped[str] = mapped_column(String(80))
    items_summary: Mapped[str] = mapped_column(String(200))
    amount: Mapped[int] = mapped_column(Integer)
    address: Mapped[str] = mapped_column(String(400))
    pincode: Mapped[str] = mapped_column(String(6))
    language: Mapped[str] = mapped_column(String(2), default="en")
    payment: Mapped[str] = mapped_column(String(8), default="cod")
    consent_at: Mapped[datetime | None] = mapped_column(default=None)

    stage: Mapped[str] = mapped_column(String(32), default=Stage.PLACED.value, index=True)
    risk_score: Mapped[int] = mapped_column(Integer, default=0)
    risk_band: Mapped[str] = mapped_column(String(8), default="low")
    risk_reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    ndr_reason: Mapped[str] = mapped_column(String(120), default="")
    ndr_attempt: Mapped[int] = mapped_column(Integer, default=0)
    redelivery_date: Mapped[str] = mapped_column(String(10), default="")
    cancel_reason: Mapped[str] = mapped_column(String(120), default="")
    handoff_summary: Mapped[str] = mapped_column(Text, default="")
    last_event: Mapped[str] = mapped_column(String(120), default="")

    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    stage_updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    version: Mapped[int] = mapped_column(Integer, default=1)

    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012  (optimistic locking)

    @property
    def risk_reasons(self) -> list[str]:
        return list(json.loads(self.risk_reasons_json))

    @property
    def tags(self) -> list[str]:
        return list(json.loads(self.tags_json))

    @property
    def address_short(self) -> str:
        text = self.address.strip()
        return text if len(text) <= 60 else f"{text[:57]}..."


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_pk: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    from_stage: Mapped[str] = mapped_column(String(32))
    to_stage: Mapped[str] = mapped_column(String(32))
    cause: Mapped[str] = mapped_column(String(200))
    actor: Mapped[str] = mapped_column(String(16))  # system | customer | agent | courier
    at: Mapped[datetime] = mapped_column(default=utcnow)


class CallRecord(Base):
    """What a Kipps voice call left behind: its summary, transcript and the buyer's decision."""

    __tablename__ = "call_records"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_pk: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    decision: Mapped[str] = mapped_column(String(16), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    transcript: Mapped[str] = mapped_column(Text, default="")
    duration_seconds: Mapped[int] = mapped_column(Integer, default=0)
    at: Mapped[datetime] = mapped_column(default=utcnow)


class Job(Base):
    """A unit of outbound work. Written in the same transaction as the state change (transactional outbox)."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_due", "status", "run_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))
    order_pk: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), default=None)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    run_at: Mapped[datetime] = mapped_column(default=utcnow)
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending | running | done | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    @property
    def payload(self) -> dict[str, object]:
        return dict(json.loads(self.payload_json))


class InboundEvent(Base):
    """Every inbound event key we have processed. A duplicate delivery hits the unique constraint and is ignored."""

    __tablename__ = "inbound_events"
    __table_args__ = (UniqueConstraint("key", name="uq_inbound_events_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(200))
    received_at: Mapped[datetime] = mapped_column(default=utcnow)
