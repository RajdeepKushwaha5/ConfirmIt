import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.core.signatures import sign_base64, sign_hex
from app.integrations.kipps import RecordingKipps
from app.main import create_app
from app.worker import run_due_jobs
from tests.conftest import GOOD_ADDRESS

TOKEN = "test-token-0123456789"
CHECKOUT = {
    "first_name": "Priya", "phone": "98765 44459", "items_summary": "1 x Cotton Kurta (M)", "amount": 799,
    "address": GOOD_ADDRESS, "pincode": "201301", "language": "en", "payment": "cod", "consent": True,
}


@pytest.fixture
def client(settings: Settings, kipps: RecordingKipps) -> Iterator[TestClient]:
    app = create_app(settings, kipps=kipps, start_worker=False)
    with TestClient(app) as c:
        yield c


def place(client: TestClient, **overrides: object) -> dict[str, object]:
    response = client.post("/api/store/orders", json={**CHECKOUT, **overrides})
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


def action(client: TestClient, order_id: object, name: str, token: str = TOKEN, **data: str) -> dict[str, object]:
    response = client.post(f"/kipps/{token}/action",
                           json={"order_id": order_id, "phone": "+919876544459", "action": name, **data})
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


def test_health_and_pages(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").json()["kipps"] == "demo"
    for page in ("/", "/courier", "/dashboard"):
        assert client.get(page).status_code == 200


def test_checkout_creates_order_and_rejects_bad_input(client: TestClient) -> None:
    body = place(client)
    assert body["stage"] == "awaiting_confirmation" and body["created"] is True
    assert client.post("/api/store/orders", json={**CHECKOUT, "pincode": "12"}).status_code == 422
    assert client.post("/api/store/orders", json={**CHECKOUT, "phone": "12345678901"}).status_code == 422


def test_full_cod_journey_through_the_api(client: TestClient, settings: Settings, kipps: RecordingKipps) -> None:
    order_id = place(client)["order_id"]
    confirmed = action(client, order_id, "confirm")
    assert confirmed["ok"] is True and confirmed["stage"] == "confirmed"
    for event in ("shipped", "out_for_delivery"):
        assert client.post("/api/sim/courier", json={"order_id": order_id, "event": event}).status_code == 200
    ndr = client.post("/api/sim/courier", json={"order_id": order_id, "event": "ndr", "reason": "door locked"})
    assert ndr.json()["stage"] == "delivery_failed"
    rescued = action(client, order_id, "new_date", date="2026-12-24")
    assert rescued["stage"] == "rescue_scheduled"
    client.post("/api/sim/courier", json={"order_id": order_id, "event": "out_for_delivery"})
    client.post("/api/sim/courier", json={"order_id": order_id, "event": "delivered"})

    run_due_jobs(client.app.state.session_factory, kipps, settings)  # type: ignore[attr-defined]
    names = [name for name, _ in kipps.calls]
    assert names.count("trigger_campaign") == 2  # confirmation + rescue
    assert "send_template" in names and "upsert_contact" in names

    dash = client.get("/api/dashboard").json()
    assert dash["metrics"]["rescued_delivered"] == 1
    assert dash["metrics"]["rto_prevented_rupees"] == settings.rto_cost_rupees
    assert dash["kipps_recorded"][0]["payload"].get("phone_number", "+91******4459").startswith("+91***")

    detail = client.get(f"/api/orders/{order_id}").json()
    assert detail["phone"] == "+91******4459"
    assert [a["to"] for a in detail["audit"]][-1] == "delivered"


def test_callbacks_need_the_token_and_the_right_phone(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    wrong_token = client.post("/kipps/nope/action",
                              json={"order_id": order_id, "phone": "+919876544459", "action": "confirm"})
    assert wrong_token.status_code == 404
    wrong_phone = client.post(f"/kipps/{TOKEN}/action",
                              json={"order_id": order_id, "phone": "+919999999999", "action": "cancel"})
    assert wrong_phone.json()["ok"] is False
    bad_phone = client.post(f"/kipps/{TOKEN}/action", json={"order_id": order_id, "phone": "1234567890",
                                                             "action": "cancel"})
    assert bad_phone.json()["ok"] is False  # no usable phone: asks for the last 4 digits instead


def test_refused_action_returns_ok_false_with_reason(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    body = action(client, order_id, "new_date", date="2026-12-24")
    assert body["ok"] is False and "cannot new_date" in str(body["reply"])


def test_lookup_requires_last4(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    ok = client.post(f"/kipps/{TOKEN}/lookup", json={"order_id": order_id, "phone": "+919876544459",
                                                      "last4": "4459"}).json()
    assert ok["found"] is True and ok["status"] == "waiting for your confirmation"
    wrong = client.post(f"/kipps/{TOKEN}/lookup", json={"order_id": order_id, "phone": "+919876544459",
                                                         "last4": "0000"}).json()
    assert wrong["found"] is False
    unknown = client.post(f"/kipps/{TOKEN}/lookup", json={"order_id": "CI-0", "phone": "+919876544459",
                                                           "last4": "4459"}).json()
    assert unknown["found"] is False


@pytest.mark.parametrize(
    ("payload", "stage"),
    [({"user_data": {"decision": "confirm"}}, "confirmed"), ({"user_data": {"decision": "cancel"}}, "cancelled")],
)
def test_call_ended_applies_the_spoken_decision(client: TestClient, payload: dict[str, object], stage: str) -> None:
    order_id = place(client)["order_id"]
    body = {**payload, "custom_fields": {"order_id": order_id}, "phone_number": "+919876544459"}
    result = client.post(f"/kipps/{TOKEN}/call-ended", json=body).json()
    assert result == {"ok": True, "applied": True, "stage": stage}


def test_call_ended_without_decision_changes_nothing(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    body = {"user_data": {}, "custom_fields": {"order_id": order_id}, "phone_number": "+919876544459"}
    assert client.post(f"/kipps/{TOKEN}/call-ended", json=body).json() == {"ok": True, "applied": False}
    assert client.post(f"/kipps/{TOKEN}/call-ended", content=b"not json").status_code == 422


def shopify_body(**overrides: object) -> bytes:
    data = {
        "id": 820982911946154508, "order_number": 1042, "total_price": "799.00",
        "payment_gateway_names": ["Cash on Delivery (COD)"],
        "shipping_address": {"first_name": "Priya", "address1": "Flat 12B, Green Park Society",
                             "address2": "Sector 21", "city": "Noida", "zip": "201301", "phone": "+91 98765 44459"},
        "line_items": [{"title": "Cotton Kurta (M)", "quantity": 1}],
        "note_attributes": [{"name": "confirmit_consent", "value": "yes"}],
    }
    data.update(overrides)
    return json.dumps(data).encode()


def test_shopify_webhook_verifies_hmac_and_maps_cod(client: TestClient) -> None:
    body = shopify_body()
    bad = client.post("/webhooks/shopify/orders", content=body, headers={"X-Shopify-Hmac-SHA256": "bad"})
    assert bad.status_code == 401
    ok = client.post("/webhooks/shopify/orders", content=body,
                     headers={"X-Shopify-Hmac-SHA256": sign_base64("shopify-secret", body)})
    assert ok.status_code == 200 and ok.json()["order_id"] == "SH-1042"
    again = client.post("/webhooks/shopify/orders", content=body,
                        headers={"X-Shopify-Hmac-SHA256": sign_base64("shopify-secret", body)})
    assert again.json()["created"] is False
    junk = b"[1, 2]"
    assert client.post("/webhooks/shopify/orders", content=junk,
                       headers={"X-Shopify-Hmac-SHA256": sign_base64("shopify-secret", junk)}).status_code == 422


def test_courier_webhook_checks_signature(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    action(client, order_id, "confirm")
    body = json.dumps({"order_id": order_id, "event": "shipped", "event_id": "c-1"}).encode()
    assert client.post("/webhooks/courier", content=body, headers={"X-Courier-Signature": "00"}).status_code == 401
    ok = client.post("/webhooks/courier", content=body,
                     headers={"X-Courier-Signature": sign_hex("courier-secret", body)})
    assert ok.json()["stage"] == "shipped"
    done = json.dumps({"order_id": order_id, "event": "delivered", "event_id": "c-2"}).encode()
    assert client.post("/webhooks/courier", content=done,
                       headers={"X-Courier-Signature": sign_hex("courier-secret", done)}).json()["stage"] == "delivered"
    bad = json.dumps({"order_id": order_id, "event": "shipped", "event_id": "c-3"}).encode()
    assert client.post("/webhooks/courier", content=bad,
                       headers={"X-Courier-Signature": sign_hex("courier-secret", bad)}).status_code == 409
    junk = b"{}"
    assert client.post("/webhooks/courier", content=junk,
                       headers={"X-Courier-Signature": sign_hex("courier-secret", junk)}).status_code == 422


def test_unknown_order_detail_is_404_and_reset_clears(client: TestClient) -> None:
    place(client)
    assert client.get("/api/orders/CI-0").status_code == 404
    assert len(client.get("/api/orders").json()) == 1
    assert client.post("/api/demo/reset").json() == {"ok": True}
    assert client.get("/api/orders").json() == []


def test_demo_endpoints_are_off_outside_demo_mode(settings: Settings, kipps: RecordingKipps) -> None:
    app = create_app(settings.model_copy(update={"demo_mode": False}), kipps=kipps, start_worker=False)
    with TestClient(app) as c:
        assert c.post("/api/demo/reset").status_code == 404
        assert c.post("/api/sim/courier", json={"order_id": "x", "event": "shipped"}).status_code == 404


def test_callbacks_disabled_without_token(settings: Settings, kipps: RecordingKipps) -> None:
    app = create_app(settings.model_copy(update={"kipps_callback_token": ""}), kipps=kipps, start_worker=False)
    with TestClient(app) as c:
        response = c.post("/kipps/anything/action", json={"order_id": "x", "phone": "+919876544459",
                                                          "action": "confirm"})
        assert response.status_code == 503


def test_phone_can_come_from_the_query_string(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    body = {"order_id": order_id, "action": "confirm"}
    ok = client.post(f"/kipps/{TOKEN}/action?phone=919876544459", json=body).json()
    assert ok["ok"] is True and ok["stage"] == "confirmed"
    lookup = client.post(f"/kipps/{TOKEN}/lookup?phone=%2B919876544459",
                         json={"order_id": order_id, "last4": "4459"}).json()
    assert lookup["found"] is True


def test_without_phone_the_bot_asks_for_last4_and_then_it_works(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    body = {"order_id": order_id, "action": "confirm"}
    asked = client.post(f"/kipps/{TOKEN}/action?phone=%7B%7Bphone_number%7D%7D", json=body).json()
    assert asked["ok"] is False and "last 4 digits" in asked["reply"]
    wrong = client.post(f"/kipps/{TOKEN}/action", json={**body, "last4": "0000"}).json()
    assert wrong["ok"] is False and wrong["reply"] == "order not found"
    ok = client.post(f"/kipps/{TOKEN}/action", json={**body, "last4": "4459"}).json()
    assert ok["ok"] is True and ok["stage"] == "confirmed"


def test_phone_header_is_accepted(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    ok = client.post(f"/kipps/{TOKEN}/action", json={"order_id": order_id, "action": "cancel"},
                     headers={"X-Buyer-Phone": "+919876544459"}).json()
    assert ok["ok"] is True and ok["stage"] == "cancelled"


def test_activity_feed_lists_stage_changes_newest_first(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    action(client, order_id, "confirm")
    feed = client.get("/api/activity").json()
    assert [e["to"] for e in feed[:2]] == ["confirmed", "awaiting_confirmation"]
    assert feed[0]["order_id"] == order_id and feed[0]["channel"] == "buyer on WhatsApp"
    assert feed[1]["channel"] == "ConfirmIt"


def test_voice_decision_with_last4_is_recorded_as_the_hindi_call(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    response = client.post(f"/kipps/{TOKEN}/action?channel=voice",
                           json={"order_id": order_id, "action": "confirm", "last4": "4459"})
    assert response.json()["ok"] is True
    feed = client.get("/api/activity").json()
    assert feed[0]["to"] == "confirmed" and feed[0]["actor"] == "voice"
    assert feed[0]["channel"] == "buyer on the Hindi call"


def test_call_page_embeds_the_kipps_voice_agent_with_the_orders_details(
    settings: Settings, kipps: RecordingKipps,
) -> None:
    app = create_app(settings.model_copy(update={"kipps_voice_agent_id": "voice-1"}), kipps=kipps, start_worker=False)
    with TestClient(app) as c:
        order_id = place(c)["order_id"]
        body = c.get(f"/api/call/{order_id}").json()
        url = body["embed_url"]
        assert url.startswith("https://app.kipps.ai/iframe-voice-bot/voice-1/call?")
        for part in (f"order_id={order_id}", "phone_number=%2B919876544459", "first_name=Priya", "order_amount=799"):
            assert part in url
        assert body["order"]["phone"].startswith("+91") and "*" in body["order"]["phone"]
        assert c.get("/api/call/NOPE").status_code == 404
        assert c.get("/call").status_code == 200


def test_call_page_is_off_outside_demo_mode_or_without_a_voice_agent(
    settings: Settings, kipps: RecordingKipps,
) -> None:
    for update in ({"demo_mode": False, "kipps_voice_agent_id": "voice-1"}, {"kipps_voice_agent_id": ""}):
        app = create_app(settings.model_copy(update=update), kipps=kipps, start_worker=False)
        with TestClient(app) as c:
            order_id = place(c)["order_id"]
            assert c.get(f"/api/call/{order_id}").status_code == 404


def test_call_ended_keeps_the_summary_and_transcript_on_the_order(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    body = {
        "call": {"id": "call-1", "duration": 42, "metadata": {"order_id": order_id, "phone_number": "+919876544459"}},
        "summary": "Customer confirmed the kurta order and asked for evening delivery.",
        "transcript": [{"role": "assistant", "content": "Namaste Priya ji"}, {"role": "user", "content": "haan"}],
        "user_data": {"decision": "confirm"},
    }
    assert client.post(f"/kipps/{TOKEN}/call-ended", json=body).json()["applied"] is True
    calls = client.get(f"/api/orders/{order_id}").json()["calls"]
    assert calls[0]["summary"].startswith("Customer confirmed")
    assert "user: haan" in calls[0]["transcript"] and calls[0]["decision"] == "confirm"
    assert calls[0]["duration_seconds"] == 42


def test_call_ended_without_a_decision_still_keeps_the_summary(client: TestClient) -> None:
    order_id = place(client)["order_id"]
    body = {"order_id": order_id, "call_summary": "Customer was busy, asked to call later."}
    assert client.post(f"/kipps/{TOKEN}/call-ended", json=body).json() == {"ok": True, "applied": False}
    calls = client.get(f"/api/orders/{order_id}").json()["calls"]
    assert calls[0]["summary"] == "Customer was busy, asked to call later." and calls[0]["decision"] == ""


def test_checkout_returns_a_confirm_on_whatsapp_link_in_the_buyers_language(
    settings: Settings, kipps: RecordingKipps,
) -> None:
    app = create_app(settings.model_copy(update={"store_whatsapp_number": "919000000009"}), kipps=kipps,
                     start_worker=False)
    with TestClient(app) as c:
        en = place(c)
        hi = place(c, language="hi", phone="98765 44460")
        assert en["whatsapp_url"] == f"https://wa.me/919000000009?text=Confirm%20my%20order%20{en['order_id']}"
        assert str(hi["whatsapp_url"]).startswith("https://wa.me/919000000009?text=")
        assert str(hi["order_id"]) in str(hi["whatsapp_url"])


def test_no_whatsapp_link_without_a_store_number(client: TestClient) -> None:
    assert place(client)["whatsapp_url"] == ""
