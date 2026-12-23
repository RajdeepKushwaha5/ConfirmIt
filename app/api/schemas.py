"""Request and response bodies."""

from pydantic import BaseModel, Field


class StoreOrderIn(BaseModel):
    """The demo store's checkout form."""

    first_name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=10, max_length=20)
    items_summary: str = Field(min_length=1, max_length=200)
    amount: int = Field(gt=0, le=500_000)
    address: str = Field(min_length=5, max_length=400)
    pincode: str = Field(pattern=r"^\d{6}$")
    language: str = Field(default="en", pattern=r"^(en|hi)$")
    payment: str = Field(default="cod", pattern=r"^(cod|prepaid)$")
    consent: bool = False


class OrderCreatedOut(BaseModel):
    order_id: str
    stage: str
    risk_score: int
    risk_band: str
    risk_reasons: list[str]
    created: bool
    whatsapp_url: str = ""  # click-to-chat link: the buyer confirms on WhatsApp in one tap


class ActionIn(BaseModel):
    """Sent by the Kipps Flow agent's API node (or the AI agent's function)."""

    order_id: str = Field(min_length=1, max_length=40)
    phone: str = Field(default="", max_length=20)  # or ?phone= on the URL (Kipps fills {{phone_number}} there)
    action: str = Field(min_length=1, max_length=20)
    address: str = ""
    pincode: str = ""
    date: str = ""
    reason: str = ""
    statement: str = ""
    summary: str = ""
    last4: str = Field(default="", max_length=4)  # proof of ownership when the phone cannot be passed


class ActionOut(BaseModel):
    ok: bool
    order_id: str
    stage: str
    reply: str


class LookupIn(BaseModel):
    """The WhatsApp AI agent asks for an order. The buyer must give the order id and their phone's last 4 digits."""

    order_id: str = Field(min_length=1, max_length=40)
    phone: str = Field(default="", max_length=20)  # or ?phone= on the URL
    last4: str = Field(pattern=r"^\d{4}$")


class CourierEventIn(BaseModel):
    order_id: str = Field(min_length=1, max_length=40)
    event: str = Field(pattern=r"^(shipped|out_for_delivery|delivered|ndr)$")
    reason: str = Field(default="", max_length=120)
    event_id: str = Field(default="", max_length=80)
