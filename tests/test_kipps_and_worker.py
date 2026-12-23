import json

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.integrations.kipps import CircuitBreaker, HttpKipps, KippsError, RecordingKipps
from app.integrations.payloads import CUSTOM_FIELDS, contact_payload, lead_payload
from app.models import Job, Order
from app.services import state
from app.services.orders import create_order
from app.worker import run_due_jobs
from tests.conftest import new_order


def make_client(handler: httpx.MockTransport) -> HttpKipps:
    client = httpx.Client(base_url="https://kipps.test", transport=handler)
    return HttpKipps("secret-key", "https://kipps.test", agent_uuid="agent-1", client=client, sleep=lambda _: None)


def test_requests_carry_the_api_key_and_documented_bodies() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/integrations/whatsapp-user/":
            return httpx.Response(200, json=[{"whatsapp_number": "919000000009", "status": "active"}])
        return httpx.Response(200, json={"message": "Credentials are valid."})

    kipps = make_client(httpx.MockTransport(handler))
    assert kipps.check_credentials()
    kipps.upsert_contact({"phone_number": "+919876544459"})
    kipps.send_template("+919876544459", "order_update_en", ["Priya", "CI-1", "shipped"])
    kipps.send_template("+919876544459", "order_update_hi", ["Priya", "CI-1", "shipped"])
    kipps.trigger_campaign("https://kipps.test/campaign/webhook/abc/inbound/", {"phone": "+919876544459"})
    assert all(r.headers["Authorization"] == "Api-Key secret-key" for r in seen)
    assert [r.url.path for r in seen] == [
        "/test/", "/api/v1/contacts/contacts/", "/integrations/whatsapp-user/",
        "/integrations/whatsapp-agent/send-template/", "/integrations/whatsapp-agent/send-template/",
        "/campaign/webhook/abc/inbound/",
    ]  # the sending number is looked up once, then reused
    body = json.loads(seen[3].content)
    assert body == {"to": "+919876544459", "template_name": "order_update_en", "whatsapp_number": "919000000009",
                    "parameters": {"body": ["Priya", "CI-1", "shipped"]}, "agent_uuid": "agent-1"}


def test_send_template_uses_the_configured_number_without_a_lookup() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"result": {"delivery_status": "sent"}})

    client = httpx.Client(base_url="https://kipps.test", transport=httpx.MockTransport(handler))
    kipps = HttpKipps("k", "https://kipps.test", whatsapp_number="919000000001", client=client, sleep=lambda _: None)
    kipps.send_template("+919876544459", "order_update_en", ["Priya", "CI-1", "shipped"])
    assert [r.url.path for r in seen] == ["/integrations/whatsapp-agent/send-template/"]
    assert json.loads(seen[0].content)["whatsapp_number"] == "919000000001"


def test_send_template_fails_clearly_without_a_connected_number() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    kipps = make_client(httpx.MockTransport(handler))
    with pytest.raises(KippsError, match="no connected WhatsApp number"):
        kipps.send_template("+919876544459", "order_update_en", ["Priya", "CI-1", "shipped"])


def test_upsert_patches_tags_when_kipps_ignored_them() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(200, json={"id": "c-1", "tags": [{"name": "cod"}, {"name": "risk-low"}]})
        return httpx.Response(200, json={"id": "c-1", "tags": [{"name": "cod"}, {"name": "rescued"}]})

    kipps = make_client(httpx.MockTransport(handler))
    result = kipps.upsert_contact({"phone_number": "+919876544459", "tags": ["cod", "rescued"]})
    assert [r.method for r in seen] == ["POST", "PATCH"]
    assert seen[1].url.path == "/api/v1/contacts/contacts/c-1/"
    assert json.loads(seen[1].content) == {"tags": ["cod", "rescued"]}
    assert result["id"] == "c-1"


def test_upsert_skips_patch_when_tags_already_match() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201, json={"id": "c-1", "tags": [{"name": "cod"}]})

    make_client(httpx.MockTransport(handler)).upsert_contact({"phone_number": "+919876544459", "tags": ["cod"]})
    assert [r.method for r in seen] == ["POST"]


def test_retries_on_429_then_succeeds() -> None:
    statuses = iter([429, 503, 200])
    kipps = make_client(httpx.MockTransport(lambda _: httpx.Response(next(statuses), json={"ok": True})))
    assert kipps.upsert_contact({"phone_number": "+919876544459"}) == {"ok": True}


def test_client_error_is_not_retried() -> None:
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(400, text="bad phone")

    kipps = make_client(httpx.MockTransport(handler))
    with pytest.raises(KippsError) as info:
        kipps.upsert_contact({"phone_number": "x"})
    assert not info.value.retryable
    assert len(calls) == 1


def test_network_errors_exhaust_retries_and_open_the_breaker() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    kipps = make_client(httpx.MockTransport(handler))
    kipps.breaker = CircuitBreaker(threshold=2, cooldown=60, clock=lambda: 0.0)
    for _ in range(2):
        with pytest.raises(KippsError, match="ConnectError"):
            kipps.upsert_contact({"phone_number": "+919876544459"})
    with pytest.raises(KippsError, match="circuit open"):
        kipps.upsert_contact({"phone_number": "+919876544459"})


def test_breaker_half_opens_after_cooldown() -> None:
    now = [0.0]
    breaker = CircuitBreaker(threshold=1, cooldown=10, clock=lambda: now[0])
    breaker.record(ok=False)
    assert not breaker.allow()
    now[0] = 11.0
    assert breaker.allow()


def test_non_json_response_is_returned_raw() -> None:
    kipps = make_client(httpx.MockTransport(lambda _: httpx.Response(200, text="OK")))
    assert kipps.upsert_contact({"phone_number": "+91"}) == {"raw": "OK"}


def test_payloads_hold_only_order_fields(session: Session, settings: Settings) -> None:
    order, _ = create_order(session, new_order(), settings)
    contact = contact_payload(order)
    assert set(contact["custom_fields"]) == set(CUSTOM_FIELDS)
    assert contact["phone_number"] == "+919876544459"
    assert "address" not in contact["custom_fields"]  # only the short form leaves our system
    lead = lead_payload(order)
    assert lead["phone"] == "+919876544459" and lead["order_id"] == order.order_id
    assert "order_stage" not in lead  # routers must read the live stage from the Contact


def test_worker_runs_due_jobs_and_marks_them_done(
    factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps,
) -> None:
    with factory() as session:
        create_order(session, new_order(), settings)
        session.commit()
    assert run_due_jobs(factory, kipps, settings) == 2  # sync + trigger; the deadline job is in the future
    assert [name for name, _ in kipps.calls] == ["upsert_contact", "trigger_campaign"]
    with factory() as session:
        statuses = dict(session.execute(select(Job.kind, Job.status)).all())
    assert statuses[state.SYNC_CONTACT] == "done"
    assert statuses[state.CONFIRM_DEADLINE] == "pending"


def test_worker_retries_then_gives_up_and_alerts(
    factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps,
) -> None:
    with factory() as session:
        create_order(session, new_order(consent=False), settings)
        session.commit()
    kipps.fail_next = 100
    for _ in range(6):
        run_due_jobs(factory, kipps, settings)
        with factory() as session:  # make the retry due now
            for job in session.scalars(select(Job).where(Job.status == "pending", Job.kind != state.CONFIRM_DEADLINE)):
                job.run_at = job.created_at
            session.commit()
    with factory() as session:
        sync = session.scalar(select(Job).where(Job.kind == state.SYNC_CONTACT))
        order = session.scalar(select(Order))
        assert sync is not None and sync.status == "failed" and sync.attempts == 5
        assert order is not None and "kipps-failed" in order.tags
        assert session.scalar(select(Job).where(Job.kind == state.NOTIFY_SELLER)) is not None


def test_worker_runs_deadline_and_seller_alert(
    factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps,
) -> None:
    with factory() as session:
        order, _ = create_order(session, new_order(), settings)
        order.risk_band = "high"
        session.commit()
        for job in session.scalars(select(Job)):
            job.run_at = job.created_at
        session.commit()
    run_due_jobs(factory, kipps, settings)
    run_due_jobs(factory, kipps, settings)
    with factory() as session:
        order = session.scalars(select(Order)).one()
        assert order.stage == "on_hold"
        alert = session.scalar(select(Job).where(Job.kind == state.NOTIFY_SELLER))
        assert alert is not None and alert.status == "done"


def test_status_update_uses_the_template_for_the_buyers_language(
    factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps,
) -> None:
    from app.services.actions import apply_action
    from app.services.courier import apply_courier_event

    with factory() as session:
        order, _ = create_order(session, new_order(language="hi"), settings)
        apply_action(session, order, "confirm", {}, "customer")
        apply_courier_event(session, settings, order.order_id, "shipped", event_id="s-1")
        session.commit()
    run_due_jobs(factory, kipps, settings)
    sends = [p for name, p in kipps.calls if name == "send_template"]
    assert [s["template_name"] for s in sends] == ["order_update_hi"]
    assert sends[0]["parameters"][2] == "भेज दिया गया"


def _run_reminder(factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps, band: str,
                  confirm_first: bool = False) -> list[tuple[str, dict[str, object]]]:
    from app.services.actions import apply_action

    with factory() as session:
        order, _ = create_order(session, new_order(language="hi"), settings)
        order.risk_band = band
        if confirm_first:
            apply_action(session, order, "confirm", {}, "customer")
        session.commit()
        for job in session.scalars(select(Job).where(Job.kind == state.CONFIRM_REMINDER)):
            job.run_at = job.created_at
        session.commit()
    run_due_jobs(factory, kipps, settings)
    run_due_jobs(factory, kipps, settings)  # a queued call runs on the next pass
    return [(name, p) for name, p in kipps.calls if name in ("send_template", "trigger_campaign")]


def test_reminder_sends_the_template_in_the_buyers_language(
    factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps,
) -> None:
    calls = _run_reminder(factory, settings, kipps, "low")
    reminders = [p for name, p in calls if name == "send_template"]
    assert [r["template_name"] for r in reminders] == ["cod_reminder_hi"]
    assert reminders[0]["parameters"] == ["Priya", "CI-1001", "799"]


def test_reminder_is_skipped_once_the_buyer_answered(
    factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps,
) -> None:
    calls = _run_reminder(factory, settings, kipps, "low", confirm_first=True)
    assert not [p for name, p in calls if name == "send_template"]


def test_high_risk_reminder_also_starts_the_call_campaign_when_one_is_set(
    factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps,
) -> None:
    with_call = settings.model_copy(update={"kipps_call_webhook_url": "https://kipps.test/campaign/webhook/c/in/"})
    calls = _run_reminder(factory, with_call, kipps, "high")
    triggers = [p for name, p in calls if name == "trigger_campaign"]
    assert triggers[-1]["webhook_url"] == "https://kipps.test/campaign/webhook/c/in/"


def test_high_risk_reminder_does_not_call_without_a_call_campaign(
    factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps,
) -> None:
    calls = _run_reminder(factory, settings, kipps, "high")
    assert [name for name, _ in calls].count("trigger_campaign") == 1  # only Campaign A, at order time


@pytest.mark.parametrize("language", ["en", "hi"])
def test_direct_mode_sends_the_confirmation_template_instead_of_starting_campaign_a(
    factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps, language: str,
) -> None:
    direct = settings.model_copy(update={"kipps_send_mode": "direct"})
    with factory() as session:
        create_order(session, new_order(language=language), direct)
        session.commit()
    run_due_jobs(factory, kipps, direct)
    names = [name for name, _ in kipps.calls]
    assert "trigger_campaign" not in names
    send = next(p for name, p in kipps.calls if name == "send_template")
    assert send["template_name"] == f"cod_confirm_{language}"
    assert send["parameters"][:3] == ["Priya", "CI-1001", "799"] and len(send["parameters"]) == 5


def test_direct_mode_sends_the_rescue_template_after_a_failed_delivery(
    factory: sessionmaker[Session], settings: Settings, kipps: RecordingKipps,
) -> None:
    from app.services.actions import apply_action
    from app.services.courier import apply_courier_event

    direct = settings.model_copy(update={"kipps_send_mode": "direct"})
    with factory() as session:
        order, _ = create_order(session, new_order(), direct)
        apply_action(session, order, "confirm", {}, "customer")
        apply_courier_event(session, direct, order.order_id, "shipped", event_id="s-1")
        apply_courier_event(session, direct, order.order_id, "ndr", reason="buyer not at home", event_id="n-1")
        session.commit()
    run_due_jobs(factory, kipps, direct)
    rescue = [p for name, p in kipps.calls if name == "send_template" and p["template_name"].startswith("ndr_rescue")]
    assert rescue and rescue[0]["template_name"] == "ndr_rescue_en"
    assert rescue[0]["parameters"] == ["Priya", "CI-1001", "buyer not at home"]
