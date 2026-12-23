"""Settings from environment variables (and .env). Secrets never have defaults that work in production."""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite:///./confirmit.db"
    public_base_url: str = "http://localhost:8000"
    demo_mode: bool = True  # enables the courier simulator and the dashboard reset; set false in production

    # Kipps.AI
    kipps_api_key: str = ""
    kipps_base_url: str = "https://backend.kipps.ai"
    kipps_confirm_webhook_url: str = ""  # Campaign A: API/Webhook trigger URL
    kipps_ndr_webhook_url: str = ""  # Campaign B: API/Webhook trigger URL
    kipps_call_webhook_url: str = ""  # Campaign C (Hindi call): needs a calling number in Kipps; empty = no calls
    # "campaign": first messages go through Campaigns A/B. "direct": the backend sends the same templates itself
    # (for when Kipps' campaign runner is not processing webhook leads, seen 23 Dec 2026).
    kipps_send_mode: Literal["campaign", "direct"] = "campaign"
    kipps_agent_uuid: str = ""  # WhatsApp agent used for one-off template sends
    kipps_whatsapp_number: str = ""  # sender for one-off templates; empty = first number connected in Kipps
    store_whatsapp_number: str = ""  # country code, no "+": the "Confirm on WhatsApp" link after checkout
    kipps_voice_agent_id: str = ""  # Hindi voice agent placed in the campaigns' call steps
    seller_alert_numbers: str = ""  # comma-separated, country code, no "+": who gets the seller-team WhatsApp alerts
    kipps_callback_token: str = ""  # secret path segment for Kipps -> backend calls

    # Webhook secrets
    shopify_webhook_secret: str = ""
    courier_webhook_secret: str = ""

    # Templates (names can change if Meta rejects a version)
    # Base name; the language is appended (order_update_en / order_update_hi). Kipps tells templates apart by name
    # only, so each language has its own name (see BUGS.md #6).
    template_order_update: str = "order_update"
    template_reminder: str = "cod_reminder"  # base name; the language is appended

    # Business rules
    store_median_amount: float = 800.0
    handoff_amount: float = 5000.0
    rto_cost_rupees: int = 300  # estimated loss per returned COD parcel (two-way shipping + handling)
    max_delivery_attempts: int = 3
    confirm_deadline_minutes: int = 120  # unconfirmed after this: high risk -> on hold, otherwise ship
    confirm_reminder_minutes: int = 30  # unconfirmed after this: WhatsApp reminder (+ call if high risk)
    worker_poll_seconds: float = 2.0
    retention_days: int = 90

    @property
    def kipps_live(self) -> bool:
        """True when real Kipps calls can be made; otherwise outbound calls are recorded only (demo mode)."""
        return bool(self.kipps_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
