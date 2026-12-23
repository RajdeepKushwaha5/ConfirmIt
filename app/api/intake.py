"""Orders in: the demo store checkout and Shopify-format webhooks; courier events in (signed)."""

import json
import secrets
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_session, get_settings_dep
from app.api.schemas import CourierEventIn, OrderCreatedOut, StoreOrderIn
from app.config import Settings
from app.core.signatures import verify_base64, verify_hex
from app.models import Order
from app.services.courier import CourierEventError, apply_courier_event
from app.services.orders import NewOrder, OrderInputError, create_order

router = APIRouter()

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
COD_GATEWAY = "Cash on Delivery (COD)"


CONFIRM_TEXT = {"en": "Confirm my order {}", "hi": "मेरा ऑर्डर {} कन्फ़र्म करें"}


def whatsapp_url(order: Order, settings: Settings) -> str:
    """wa.me link that opens WhatsApp with the confirmation already typed. A chat the buyer starts needs no
    paid template, and the Kipps AI agent answers it."""
    if not settings.store_whatsapp_number or order.payment != "cod" or order.consent_at is None:
        return ""
    text = CONFIRM_TEXT.get(order.language, CONFIRM_TEXT["en"]).format(order.order_id)
    return f"https://wa.me/{settings.store_whatsapp_number}?text={quote(text)}"


def _created(order: Order, created: bool, settings: Settings) -> OrderCreatedOut:
    return OrderCreatedOut(order_id=order.order_id, stage=order.stage, risk_score=order.risk_score,
                           risk_band=order.risk_band, risk_reasons=order.risk_reasons, created=created,
                           whatsapp_url=whatsapp_url(order, settings))


def _save(session: Session, settings: Settings, new: NewOrder) -> OrderCreatedOut:
    try:
        order, created = create_order(session, new, settings)
    except OrderInputError as exc:
        session.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    session.commit()
    return _created(order, created, settings)


@router.post("/api/store/orders", response_model=OrderCreatedOut, status_code=status.HTTP_201_CREATED)
def store_checkout(body: StoreOrderIn, session: SessionDep, settings: SettingsDep) -> OrderCreatedOut:
    order_id = f"CI-{secrets.randbelow(90_000) + 10_000}"
    return _save(session, settings, NewOrder(order_id=order_id, **body.model_dump()))


def shopify_to_new_order(data: dict[str, Any]) -> NewOrder:
    """Map the fields of a Shopify orders/create payload we need. Consent comes from a checkout attribute."""
    ship = data.get("shipping_address") or {}
    attrs = {a.get("name"): a.get("value") for a in data.get("note_attributes") or []}
    items = ", ".join(f"{i.get('quantity', 1)} x {i.get('title', 'item')}" for i in data.get("line_items") or [])
    address = ", ".join(p for p in (ship.get("address1"), ship.get("address2"), ship.get("city")) if p)
    gateways = data.get("payment_gateway_names") or []
    return NewOrder(
        order_id=f"SH-{data.get('order_number') or data.get('id')}",
        phone=str(ship.get("phone") or data.get("phone") or ""),
        first_name=str(ship.get("first_name") or "Customer"),
        items_summary=items[:200] or "your items",
        amount=round(float(data.get("total_price") or 0)),
        address=address,
        pincode=str(ship.get("zip") or "").replace(" ", ""),
        language="hi" if attrs.get("confirmit_language") == "hi" else "en",
        payment="cod" if COD_GATEWAY in gateways else "prepaid",
        consent=str(attrs.get("confirmit_consent", "")).lower() in ("yes", "true", "1"),
    )


@router.post("/webhooks/shopify/orders", response_model=OrderCreatedOut)
async def shopify_order(
    request: Request, session: SessionDep, settings: SettingsDep,
    x_shopify_hmac_sha256: Annotated[str | None, Header()] = None,
) -> OrderCreatedOut:
    body = await request.body()
    if not verify_base64(settings.shopify_webhook_secret, body, x_shopify_hmac_sha256):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad signature")
    try:
        new = shopify_to_new_order(json.loads(body))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "not a Shopify order payload") from exc
    return _save(session, settings, new)


def _apply_courier(session: Session, settings: Settings, body: CourierEventIn) -> dict[str, object]:
    try:
        order, applied = apply_courier_event(session, settings, body.order_id, body.event, body.reason,
                                             body.event_id)
    except CourierEventError as exc:
        session.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    session.commit()
    return {"ok": True, "applied": applied, "order_id": order.order_id, "stage": order.stage}


@router.post("/webhooks/courier")
async def courier_webhook(
    request: Request, session: SessionDep, settings: SettingsDep,
    x_courier_signature: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    body = await request.body()
    if not verify_hex(settings.courier_webhook_secret, body, x_courier_signature):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad signature")
    try:
        event = CourierEventIn.model_validate_json(body)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid courier event") from exc
    return _apply_courier(session, settings, event)


@router.post("/api/sim/courier")
def courier_simulator(body: CourierEventIn, session: SessionDep, settings: SettingsDep) -> dict[str, object]:
    """The demo courier simulator page. Disabled outside demo mode."""
    if not settings.demo_mode:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    event_id = body.event_id or f"sim-{secrets.token_hex(6)}"
    return _apply_courier(session, settings, body.model_copy(update={"event_id": event_id}))
