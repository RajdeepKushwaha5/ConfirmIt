from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.stages import Stage
from app.db import utcnow
from app.models import AuditEvent, Job, Order
from app.services import state
from app.services.actions import ActionError, apply_action, find_order
from app.services.courier import CourierEventError, apply_courier_event
from app.services.deadline import run_confirm_deadline
from app.services.orders import OrderInputError, create_order
from tests.conftest import new_order


def jobs(session: Session, order: Order) -> list[str]:
    return list(session.scalars(select(Job.kind).where(Job.order_pk == order.id).order_by(Job.id)))


def test_cod_order_with_consent_awaits_confirmation_and_queues_the_flow(session: Session, settings: Settings) -> None:
    order, created = create_order(session, new_order(), settings)
    session.commit()
    assert created
    assert order.stage == "awaiting_confirmation"
    assert order.phone == "+919876544459"
    assert set(order.tags) >= {"cod", "risk-medium"} or set(order.tags) >= {"cod", "risk-low"}
    assert jobs(session, order) == [state.SYNC_CONTACT, state.TRIGGER_CONFIRM, state.CONFIRM_REMINDER,
                                    state.CONFIRM_DEADLINE]
    audit = session.scalars(select(AuditEvent).where(AuditEvent.order_pk == order.id)).all()
    assert [(a.from_stage, a.to_stage) for a in audit] == [("placed", "awaiting_confirmation")]


def test_first_order_scores_first_order_reason(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    assert "first order from this phone" in order.risk_reasons


def test_repeat_order_id_is_idempotent(session: Session, settings: Settings) -> None:
    first, _ = create_order(session, new_order(), settings)
    session.commit()
    again, created = create_order(session, new_order(), settings)
    assert not created
    assert again.id == first.id
    assert session.scalar(select(Order).where(Order.order_id == "CI-1001")) is not None
    assert len(session.scalars(select(Order)).all()) == 1


def test_no_consent_means_no_whatsapp_trigger(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(consent=False), settings)
    assert state.TRIGGER_CONFIRM not in jobs(session, order)
    assert "no-consent" in order.tags


def test_prepaid_order_is_confirmed_without_asking(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(payment="prepaid"), settings)
    assert order.stage == "confirmed"
    assert state.TRIGGER_CONFIRM not in jobs(session, order)


def test_high_value_order_is_tagged(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(amount=6000), settings)
    assert "high-value" in order.tags


def test_repeat_cod_orders_and_name_change_raise_risk(session: Session, settings: Settings) -> None:
    for i, name in enumerate(["Priya", "Priya", "Rahul"]):
        order, _ = create_order(session, new_order(order_id=f"CI-20{i}", first_name=name), settings)
        session.commit()
    assert "2 other COD orders in 24 hours" in order.risk_reasons
    assert "name differs from past orders on this phone" in order.risk_reasons


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [("phone", "12345", "10-digit"), ("pincode", "2013", "6 digits"), ("amount", 0, "positive"),
     ("payment", "upi", "cod or prepaid"), ("language", "fr", "en or hi")],
)
def test_invalid_orders_are_rejected(session: Session, settings: Settings, field: str, value: object,
                                     message: str) -> None:
    with pytest.raises(OrderInputError, match=message):
        create_order(session, new_order(**{field: value}), settings)


def test_customer_confirms(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    result = apply_action(session, order, "confirm", {}, "customer")
    assert result.stage == "confirmed"
    assert "confirmed" in result.reply


def test_repeated_confirm_is_a_no_op(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    apply_action(session, order, "confirm", {}, "customer")
    before = len(jobs(session, order))
    apply_action(session, order, "confirm", {}, "customer")
    assert len(jobs(session, order)) == before


def test_change_address_validates_and_confirms(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(language="hi"), settings)
    with pytest.raises(ActionError):
        apply_action(session, order, "change_address", {"address": "short", "pincode": "1"}, "customer")
    result = apply_action(session, order, "change_address",
                          {"address": "House 4, MG Road, Lucknow", "pincode": "226001"}, "customer")
    assert result.stage == "confirmed"
    assert order.pincode == "226001"
    assert result.reply.startswith("पता")


def test_cancel_records_reason_and_alerts_seller(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    apply_action(session, order, "cancel", {"reason": "ordered by mistake"}, "customer")
    assert order.stage == "cancelled"
    assert order.cancel_reason == "ordered by mistake"
    assert state.NOTIFY_SELLER in jobs(session, order)


def test_action_that_does_not_fit_the_stage_is_refused(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    with pytest.raises(ActionError, match="cannot new_date"):
        apply_action(session, order, "new_date", {"date": "2026-12-24"}, "customer")
    with pytest.raises(ActionError, match="unknown action"):
        apply_action(session, order, "explode", {}, "customer")


def test_find_order_needs_matching_phone(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    session.commit()
    assert find_order(session, "CI-1001", "+919876544459").id == order.id
    with pytest.raises(ActionError):
        find_order(session, "CI-1001", "+919999999999")
    with pytest.raises(ActionError):
        find_order(session, "CI-9999", "+919876544459")


def ship(session: Session, settings: Settings, order: Order) -> None:
    apply_action(session, order, "confirm", {}, "customer")
    apply_courier_event(session, settings, order.order_id, "shipped", event_id="e-ship")
    apply_courier_event(session, settings, order.order_id, "out_for_delivery", event_id="e-ofd")


def test_failed_delivery_triggers_rescue_and_new_date_schedules_it(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    ship(session, settings, order)
    apply_courier_event(session, settings, order.order_id, "ndr", "customer not available", "e-ndr1")
    assert order.stage == "delivery_failed"
    assert "ndr-open" in order.tags
    assert jobs(session, order).count(state.TRIGGER_NDR) == 1
    with pytest.raises(ActionError, match="YYYY-MM-DD"):
        apply_action(session, order, "new_date", {"date": "tomorrow"}, "customer")
    result = apply_action(session, order, "new_date", {"date": "2026-12-24"}, "customer")
    assert result.stage == "rescue_scheduled"
    assert "2026-12-24" in result.reply
    assert "rescued" in order.tags and "ndr-open" not in order.tags


def test_duplicate_courier_event_is_ignored(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    ship(session, settings, order)
    _, applied = apply_courier_event(session, settings, order.order_id, "ndr", "door locked", "e-dup")
    _, again = apply_courier_event(session, settings, order.order_id, "ndr", "door locked", "e-dup")
    assert applied and not again
    assert order.ndr_attempt == 1


def test_third_failure_returns_the_order(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    ship(session, settings, order)
    for attempt in range(1, 4):
        apply_courier_event(session, settings, order.order_id, "ndr", "not available", f"n{attempt}")
        if attempt < 3:
            apply_courier_event(session, settings, order.order_id, "out_for_delivery", event_id=f"o{attempt}")
    assert order.stage == "returned"
    assert "second-failure" in order.tags


def test_fix_address_and_no_call_paths(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    ship(session, settings, order)
    apply_courier_event(session, settings, order.order_id, "ndr", "address not found", "x1")
    apply_action(session, order, "fix_address", {"address": "Flat 9, Lake View, Patna", "pincode": "800001"},
                 "customer")
    assert order.stage == "rescue_scheduled"
    apply_courier_event(session, settings, order.order_id, "ndr", "customer refused", "x2")
    apply_action(session, order, "no_call", {}, "customer")
    assert order.stage == "needs_human"
    assert "fake-attempt" in order.tags
    assert "customer refused" in order.handoff_summary


def test_handoff_writes_summary(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    apply_action(session, order, "handoff", {"reason": "angry", "summary": "Wants a refund now."}, "agent")
    assert order.stage == "needs_human"
    assert order.handoff_summary == "Wants a refund now."


def test_delivered_closes_the_order(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    ship(session, settings, order)
    apply_courier_event(session, settings, order.order_id, "delivered", event_id="d1")
    assert order.stage == "delivered"
    assert state.SEND_UPDATE in jobs(session, order)


def test_courier_event_errors(session: Session, settings: Settings) -> None:
    create_order(session, new_order(), settings)
    with pytest.raises(CourierEventError, match="unknown"):
        apply_courier_event(session, settings, "CI-1001", "teleported")
    with pytest.raises(CourierEventError, match="not found"):
        apply_courier_event(session, settings, "CI-404", "shipped")
    with pytest.raises(CourierEventError, match="cannot apply delivered"):
        apply_courier_event(session, settings, "CI-1001", "delivered")


@pytest.mark.parametrize(("band", "expected_stage", "outcome"),
                         [("high", "on_hold", "held"), ("low", "shipped", "shipped")])
def test_confirm_deadline(session: Session, settings: Settings, band: str, expected_stage: str,
                          outcome: str) -> None:
    order, _ = create_order(session, new_order(), settings)
    order.risk_band = band
    assert run_confirm_deadline(session, order) == outcome
    assert order.stage == expected_stage


def test_confirm_deadline_skips_orders_that_moved_on(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    apply_action(session, order, "confirm", {}, "customer")
    assert run_confirm_deadline(session, order) == "skipped"


def test_deadline_job_is_scheduled_in_the_future(session: Session, settings: Settings) -> None:
    create_order(session, new_order(), settings)
    session.commit()
    job = session.scalar(select(Job).where(Job.kind == state.CONFIRM_DEADLINE))
    assert job is not None
    assert job.run_at > utcnow() + timedelta(minutes=settings.confirm_deadline_minutes - 1)


def test_move_rejects_illegal_transitions(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    from app.core.stages import IllegalTransitionError

    with pytest.raises(IllegalTransitionError):
        state.move(session, order, Stage.DELIVERED, "skip ahead", "system")


def test_reminder_is_scheduled_before_the_deadline(session: Session, settings: Settings) -> None:
    create_order(session, new_order(), settings)
    session.commit()
    reminder = session.scalar(select(Job).where(Job.kind == state.CONFIRM_REMINDER))
    deadline = session.scalar(select(Job).where(Job.kind == state.CONFIRM_DEADLINE))
    assert reminder is not None and deadline is not None
    assert utcnow() + timedelta(minutes=settings.confirm_reminder_minutes - 1) < reminder.run_at < deadline.run_at


def test_no_reminder_without_consent_or_after_the_deadline(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(consent=False), settings)
    late = settings.model_copy(update={"confirm_reminder_minutes": settings.confirm_deadline_minutes})
    other, _ = create_order(session, new_order(order_id="CI-1002", phone="9876544460"), late)
    session.commit()
    assert state.CONFIRM_REMINDER not in jobs(session, order)
    assert state.CONFIRM_REMINDER not in jobs(session, other)
