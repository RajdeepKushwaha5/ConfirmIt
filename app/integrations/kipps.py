"""Kipps.AI client.

Endpoints (from https://backend.kipps.ai/api/schema/?format=json, checked 18 Dec 2026):
- POST /api/v1/contacts/contacts/            create or merge a contact by phone_number (tags, custom_fields)
- POST <campaign webhook URL>                 API/Webhook trigger: starts one workflow run for the lead
- POST /integrations/whatsapp-agent/send-template/      one template message (to, template_name, whatsapp_number,
                                              parameters {"body": [...]}); see send_template
- GET  /integrations/whatsapp-user/           the connected WhatsApp number(s)
- GET  /test/                                 credential check, no credits used
Auth: header "Authorization: Api-Key <key>".
"""

import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.core.phone import mask

log = logging.getLogger("confirmit.kipps")

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 0.5
BREAKER_THRESHOLD = 5
BREAKER_COOLDOWN_SECONDS = 30.0
TIMEOUT_SECONDS = 10.0


class KippsError(RuntimeError):
    """A Kipps call failed. retryable=False means sending it again will not help (4xx)."""

    def __init__(self, message: str, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class KippsPort(Protocol):
    def upsert_contact(self, contact: dict[str, Any]) -> dict[str, Any]: ...

    def trigger_campaign(self, webhook_url: str, lead: dict[str, Any]) -> dict[str, Any]: ...

    def send_template(self, to: str, template_name: str, parameters: list[str]) -> dict[str, Any]: ...


@dataclass
class CircuitBreaker:
    threshold: int = BREAKER_THRESHOLD
    cooldown: float = BREAKER_COOLDOWN_SECONDS
    clock: Callable[[], float] = time.monotonic
    failures: int = 0
    opened_at: float | None = None

    def allow(self) -> bool:
        if self.opened_at is None:
            return True
        if self.clock() - self.opened_at >= self.cooldown:
            self.opened_at, self.failures = None, 0  # half-open: let one call through
            return True
        return False

    def record(self, ok: bool) -> None:
        if ok:
            self.failures, self.opened_at = 0, None
            return
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = self.clock()


class HttpKipps:
    def __init__(
        self, api_key: str, base_url: str, agent_uuid: str = "", client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep, whatsapp_number: str = "",
    ) -> None:
        self._whatsapp_number = whatsapp_number
        self._client = client or httpx.Client(base_url=base_url, timeout=TIMEOUT_SECONDS)
        self._headers = {
            "Authorization": f"Api-Key {api_key}", "Content-Type": "application/json",
            "User-Agent": "ConfirmIt/0.1",  # Kipps' Cloudflare rejects some default library agents (error 1010)
        }
        self._agent_uuid = agent_uuid
        self._sleep = sleep
        self.breaker = CircuitBreaker()

    def check_credentials(self) -> bool:
        return bool(self._request("GET", "/test/", None, "credential check"))

    def upsert_contact(self, contact: dict[str, Any]) -> dict[str, Any]:
        """POST merges an existing contact's custom fields but ignores its tags (seen 19 Dec 2026),
        so when the stored tags differ from ours, PATCH them by contact id."""
        label = f"upsert contact {mask(str(contact.get('phone_number', '')))}"
        saved = self._request("POST", "/api/v1/contacts/contacts/", contact, label)
        wanted = set(contact.get("tags") or [])
        stored = {t.get("name") if isinstance(t, dict) else t for t in saved.get("tags") or []}
        if saved.get("id") and stored != wanted:
            saved = self._request("PATCH", f"/api/v1/contacts/contacts/{saved['id']}/",
                                  {"tags": sorted(wanted)}, f"{label} (tags)")
        return saved

    def trigger_campaign(self, webhook_url: str, lead: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", webhook_url, lead, f"trigger campaign for {mask(str(lead.get('phone', '')))}")

    def send_template(self, to: str, template_name: str, parameters: list[str]) -> dict[str, Any]:
        """Tested live 23 Dec 2026: the documented /integrations/external/... endpoint returns 500 for an
        API key, while the agent endpoint sends. It needs the sending number, and the body values grouped
        under "body" (a plain list fails)."""
        label = f"send {template_name} to {mask(to)}"
        body: dict[str, Any] = {"to": to, "template_name": template_name, "parameters": {"body": parameters},
                                "whatsapp_number": self._sender(label)}
        if self._agent_uuid:
            body["agent_uuid"] = self._agent_uuid
        return self._request("POST", "/integrations/whatsapp-agent/send-template/", body, label)

    def _sender(self, label: str) -> str:
        """The connected WhatsApp number that sends templates: from settings, else looked up once."""
        if not self._whatsapp_number:
            reply = self._request("GET", "/integrations/whatsapp-user/", None, "whatsapp number lookup")
            data = reply.get("data")
            numbers: list[Any] = data if isinstance(data, list) else []
            found = [str(n["whatsapp_number"]) for n in numbers if isinstance(n, dict) and n.get("whatsapp_number")]
            if not found:
                raise KippsError(f"{label}: no connected WhatsApp number in Kipps", retryable=False)
            self._whatsapp_number = found[0]
        return self._whatsapp_number

    def _request(self, method: str, url: str, body: dict[str, Any] | None, label: str) -> dict[str, Any]:
        if not self.breaker.allow():
            raise KippsError(f"{label}: circuit open after repeated failures", retryable=True)
        last: KippsError | None = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                result = self._once(method, url, body, label)
            except KippsError as exc:
                last = exc
                if not exc.retryable:
                    self.breaker.record(ok=True)  # Kipps answered; the request itself was wrong
                    raise
                log.warning("kipps %s failed (attempt %d/%d): %s", label, attempt, MAX_ATTEMPTS, exc)
                if attempt < MAX_ATTEMPTS:
                    self._sleep(BACKOFF_BASE_SECONDS * 2 ** (attempt - 1) + random.uniform(0, 0.25))  # noqa: S311
                continue
            self.breaker.record(ok=True)
            log.info("kipps %s ok", label)
            return result
        self.breaker.record(ok=False)
        raise last or KippsError(f"{label}: failed", retryable=True)

    def _once(self, method: str, url: str, body: dict[str, Any] | None, label: str) -> dict[str, Any]:
        try:
            response = self._client.request(method, url, json=body, headers=self._headers)
        except httpx.HTTPError as exc:
            raise KippsError(f"{label}: {type(exc).__name__}", retryable=True) from exc
        if response.status_code in RETRY_STATUSES:
            raise KippsError(f"{label}: HTTP {response.status_code}", retryable=True)
        if response.status_code >= 400:
            raise KippsError(f"{label}: HTTP {response.status_code} {response.text[:300]}", retryable=False)
        try:
            data = response.json()
        except ValueError:
            return {"raw": response.text[:500]}
        return data if isinstance(data, dict) else {"data": data}


@dataclass
class RecordingKipps:
    """Stand-in used in tests and in demo mode (no API key): records every call instead of sending it."""

    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    fail_next: int = 0

    def _record(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        if self.fail_next > 0:
            self.fail_next -= 1
            raise KippsError(f"{name}: simulated failure", retryable=True)
        self.calls.append((name, payload))
        return {"ok": True, "recorded": name}

    def upsert_contact(self, contact: dict[str, Any]) -> dict[str, Any]:
        return self._record("upsert_contact", contact)

    def trigger_campaign(self, webhook_url: str, lead: dict[str, Any]) -> dict[str, Any]:
        return self._record("trigger_campaign", {"webhook_url": webhook_url, **lead})

    def send_template(self, to: str, template_name: str, parameters: list[str]) -> dict[str, Any]:
        return self._record("send_template", {"to": to, "template_name": template_name, "parameters": parameters})
