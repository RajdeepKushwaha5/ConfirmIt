# Kipps.AI issues found while building ConfirmIt

Everything below was seen during normal use of our own account (no probing). Each entry has steps to reproduce,
what we expected, what happened, and how ConfirmIt works around it. Dates are IST.

## 1. Contacts API: updating an existing contact with POST ignores `tags`

**Seen:** 19 Dec 2026, `POST /api/v1/contacts/contacts/`

1. `POST /api/v1/contacts/contacts/` with `{"phone_number": "+919000000001", "tags": ["cod", "risk-low"], "custom_fields": {"order_stage": "awaiting_confirmation"}}` → 201, contact created with both tags.
2. `POST` again with the same phone, `"tags": ["cod", "rescued"]` and `"custom_fields": {"order_stage": "rescue_scheduled"}` → 200.
3. `GET /api/v1/contacts/view-details/+919000000001/`.

**Expected:** tags `["cod", "rescued"]` (the docs say updates to an existing phone number are merged).
**Actual:** `order_stage` is updated, but tags are still `["cod", "risk-low"]`: tags are neither added nor removed,
with no error.
**Workaround in ConfirmIt:** after the POST, compare the returned tags and `PATCH /api/v1/contacts/contacts/{id}/`
with the wanted tags ([`app/integrations/kipps.py`](app/integrations/kipps.py), `upsert_contact`).

## 2. WhatsApp AI agent API functions send `{{phone_number}}` literally

**Seen:** 19 Dec 2026, 22:51 and 23:05

The docs (Voice Agent → Dynamic parameters → "Other places placeholders work") say: *"WhatsApp function parameters.
A text value in a WhatsApp function can use placeholders, filled from the same sources."*

1. In a WhatsApp AI agent, add an API Function with URL `https://<host>/action?phone={{phone_number}}`.
2. Message the agent from WhatsApp so it calls the function.
3. Our server received the query parameter `phone={{phone_number}}` (unfilled).
4. Same result with a header `X-Buyer-Phone: {{phone_number}}`.

**Expected:** the WhatsApp user's number. **Actual:** the literal placeholder, and the function body carries no
phone either, so the backend cannot tell which WhatsApp user is asking.
**Impact:** a backend cannot safely act on "confirm my order X" without knowing who sent it.
**Workaround in ConfirmIt:** if no real phone arrives, the backend asks the buyer for the last 4 digits of the
order's phone and checks them before changing anything (`verified_order` in
[`app/api/kipps_callbacks.py`](app/api/kipps_callbacks.py)). A filled `{{phone_number}}` (or a documented
session field) would remove that extra step.

## 3. Voice agent API: `prompt` and `user_language` are not applied

**Seen:** 19 Dec 2026, `POST /speech/voicebot/`

1. `POST /speech/voicebot/` with `name`, a multi-line `prompt`, `"user_language": "hi"`, `"first_message_choice": "bot"`.
2. Response 201, but `"user_language": "en"`.
3. Open the agent in the dashboard: Agent Instructions show the default "You are a helpful assistant.", not the posted
   prompt.

**Expected:** the posted prompt and language on the active version (or a 400 naming the accepted language codes).
**Actual:** both silently replaced by defaults.
**Workaround:** set the instructions and language in the dashboard.

## 4. Changing a voice agent's language clears the speech provider and disables Save without a reason

Speech Settings → User Language: English → Hindi. Provider and Model become empty, "Please select a provider" appears
under them, and **Save Configuration** turns grey. Nothing says the provider must be chosen again for the new
language. Re-selecting Deepgram / Nova 2 enables Save.

## 5. A new WhatsApp number starts with automatic replies off, and setup never says so

1. Connect a number (Integration → WhatsApp Business) and attach it to a WhatsApp AI agent (WhatsApp Settings).
2. Message the number. The conversation lands in the Inbox as **MANUAL** and the agent never replies.
3. The cause is Inbox → settings (gear) → *WhatsApp Number Settings* → "Automatic response disabled" for the number.

**Expected:** an attached agent replies, or the setup flow / agent page says automatic replies are off.
**Actual:** silence; only the Inbox settings page shows the switch.

## 6. Python's standard HTTP client is blocked by `backend.kipps.ai`

`urllib.request` with its default `User-Agent` (`Python-urllib/3.x`) gets **403 "error code: 1010"** (Cloudflare
browser-signature block) on every API call, including `POST /api/v1/contacts/custom-fields/`. curl and httpx work.
The Developer API docs don't mention it. **Workaround:** send an explicit `User-Agent` (ConfirmIt sends
`ConfirmIt/0.1`).

## 7. Templates with the same name in two languages cannot be told apart

**Seen:** 20 Dec 2026. Meta allows one template name in several languages, and the Template tab accepts it: we had
`cod_confirm_v1` approved in English (id …669) and Hindi (id …288).

1. Workflow → WhatsApp Template step → Select WhatsApp Template. The list shows `cod_confirm_v1` twice with no
   language.
2. Pick either entry: the preview is the Hindi text both times.
3. The saved step stores only `templateName: "cod_confirm_v1"` (no language or template id), and
   `POST /integrations/external/whatsapp/send-template/` also takes only `template_name`.

**Expected:** a language (or template id) per step and per API call. **Actual:** an "English" step would send the
Hindi template. **Workaround in ConfirmIt:** one name per language (`cod_confirm_en`, `cod_confirm_hi`, …), set in
[`app/integrations/kipps_workflows.py`](app/integrations/kipps_workflows.py).

## Suggestions (not bugs)

- **Secrets in an API response.** `GET /integrations/whatsapp-user/` returns, for each number, long-lived values
  such as the Meta connection `code` and a `whatsapp_webhook_token` in plain text. A developer API key that only
  needs to read numbers should not receive them; masking them would limit the damage of a leaked key.

- **Signed callbacks.** Inbound calls to the campaign webhook need an `Api-Key` (good). Calls *from* Kipps to a
  customer's server (API functions, voice end-of-call webhook) carry no signature, so receivers must hide a secret in
  the URL path, as ConfirmIt does. An HMAC header like Shopify's `X-Shopify-Hmac-SHA256` would close that gap.
- **Billing clarity.** The WhatsApp Business card shows a "Free 30-day trial" badge, and the plans docs say "the first
  number is free for the first month", but the plan picker that follows lists only paid Monthly / Annual options. It
  is unclear whether a trial applies (our wallet shows a 999-credit "WhatsApp Recharge" on 18 Dec).
