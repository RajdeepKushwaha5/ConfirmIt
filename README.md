# ConfirmIt

**A proactive WhatsApp + Hindi voice agent on [Kipps.AI](https://kipps.ai) that stops cash-on-delivery (COD) orders
from coming back.** It confirms every COD order before it ships, rescues failed deliveries before the courier gives
up, and hands a person the full story only when it must. Every order is a Kipps Contact moving through a visible
pipeline, and the result is measured in rupees. Track: **Customer Support**.

**Demo video (4:41):** https://youtu.be/f08_GhZX8mA

![Seller dashboard](docs/images/dashboard.png)

## The problem

In India, a COD order that is refused or undeliverable travels back to the seller ("RTO", return to origin). The
seller pays shipping both ways, the stock is blocked for weeks, and the sale is lost.

- **COD orders come back far more often than prepaid ones.** Meesho's prospectus reports 22.3% of COD orders
  undelivered vs 2.7% of prepaid; ClickPost reports COD RTO of 37.5% vs 5.3% prepaid.
- **Each return costs ₹180–490.**
- **It starts at two moments:** before shipping (fake, impulse and wrong-address orders ship unchecked) and after a
  failed delivery attempt (nobody talks to the buyer before the courier gives up after about 3 tries).

Big brands pay call centres for this. Small sellers do nothing, and order bots only answer "where is my order?" when
the buyer asks, which is too late.

## What ConfirmIt does

| Moment | What happens |
|---|---|
| **COD order placed** | Risk is scored with a written reason for every point. The buyer gets a WhatsApp template in English or Hindi: **[Confirm order] [Change address] [Cancel order]**. |
| **No reply** | If the order is *still* awaiting confirmation after 30 minutes, a reminder goes out in the buyer's language. For a high-risk order the backend also starts the call campaign: an **automated Hindi call** reads the order back and records confirm / cancel. An unanswered call alerts the seller's team. |
| **Deadline passes** | High risk: **on hold** + seller alert. Low risk: ships with a "you can still cancel" note. |
| **Delivery fails** | The courier's failure event starts the rescue campaign: **[Choose new date] [Fix address] [I didn't get a call]**. A new date books a re-attempt; a disputed attempt goes to a person with a summary; the 3rd failure is logged as a return. |
| **Free questions** | "Where is my order?", "can I pay by UPI?", a Hindi voice note: the WhatsApp AI agent answers from our order data (after an ownership check) and from the store's policy knowledge base. |
| **Handoff** | Asking for a person, anger, a delivery dispute or a 2nd failed delivery hands the chat to a human, with a summary already on the Contact. |

The dashboard's headline is **RTO loss prevented (estimated)** = (orders cancelled before shipping + failed
deliveries rescued and then delivered) × the configured cost of one return (₹300 by default).

## Architecture

![Architecture](docs/images/architecture.svg)

**Division of work.** Kipps owns every conversation: templates, buttons, AI replies, calls, inbox, handoff. The
backend owns the facts and the clock: order state, risk, timers, retries, idempotency, integrations. **The Kipps
Contact is the shared state:** the backend writes `order_stage` on every change, so the AI agent and the team always
see where the order stands. Kipps workflows have no wait step, so a campaign never sends a second message right after
the first; the backend times the reminder and the call, and skips both for a buyer who already answered.

```mermaid
sequenceDiagram
  participant Store
  participant Backend as ConfirmIt backend
  participant Kipps
  participant Buyer
  Store->>Backend: COD order (consent ticked)
  Backend->>Backend: risk score, stage = awaiting_confirmation, queue jobs (outbox)
  Backend->>Kipps: upsert Contact (14 custom fields, tags)
  Backend->>Kipps: POST Campaign A webhook trigger
  Kipps->>Buyer: cod_confirm_en or cod_confirm_hi [Confirm] [Change address] [Cancel]
  Buyer->>Kipps: taps Confirm
  Kipps->>Backend: AI agent function order_action
  Backend->>Backend: ownership check, stage = confirmed, audit row
  Backend-->>Kipps: reply text (EN/HI)
  Backend->>Kipps: Contact order_stage = confirmed
  Note over Backend: reminder job at 30 min: order already confirmed → skipped, no reminder, no call
```

## How we used Kipps.AI

| Kipps feature | How ConfirmIt uses it |
|---|---|
| **Contacts API + 14 custom fields** | Every order is a Contact: `order_id`, `order_amount`, `items_summary`, `pincode`, `address_short`, `risk_score`, `risk_reasons`, `order_stage` (single-select of 14 stages), `language`, `stage_updated_at`, `last_event`, `ndr_reason`, `ndr_attempt`, `handoff_summary`. Tags: `cod`, `risk-low/medium/high`, `high-value`, `ndr-open`, `rescued`, `fake-attempt`, `second-failure`. Updated on every stage change. |
| **Workflow campaign A: COD confirmation** | API/Webhook trigger (field mapping) → Router *language* → Template *confirm (EN/HI)*; a failed send → **WhatsApp notification** to the seller team. |
| **Workflow campaign B: delivery rescue** | Webhook trigger → Router *language* → Template *rescue options (EN/HI)*; a failed send → team alert. |
| **Workflow campaign C: Hindi call** | Webhook trigger → **Phone call** (Hindi voice agent); no answer, voicemail or a cut call → team alert. Started by the backend for an unconfirmed high-risk order. Needs a calling number in Kipps, so it is off until `KIPPS_CALL_WEBHOOK_URL` is set. |
| **Workflows as code** | All three graphs are defined in [`app/integrations/kipps_workflows.py`](app/integrations/kipps_workflows.py), validated by Kipps' `workflow/check` endpoint, and saved by [`scripts/kipps_setup.py`](scripts/kipps_setup.py). Re-running keeps settings chosen in the UI (templates, numbers). Unit tests check every edge uses a real Kipps output and every node is reachable. |
| **WhatsApp templates** (Utility, EN + HI) | `cod_confirm`, `cod_reminder`, `ndr_rescue`, `order_update` in `_en` and `_hi`, plus `seller_alert_en`, with quick-reply buttons ([texts](kipps/templates.md)). One name per language, because Kipps picks templates by name only ([BUGS.md](BUGS.md) #6). Workflow steps fill `{{1}}`, `{{2}}` … from Contact fields. |
| **WhatsApp AI agent** | Bilingual instructions for every button and question; voice notes on; **API functions** `order_action` and `get_order_status` call our backend; built-in **Assign to Human Agent** for handoff, **Tag Contact** (`wants-prepaid` when a buyer asks to pay online) and **Send WhatsApp Notification** to the seller's team ([setup](kipps/whatsapp-agent.md)). |
| **Knowledge base** | "Desi Threads store policies" (COD, UPI, delivery times, failed deliveries, returns) attached to the agent ([text](kipps/knowledge-base.md)). |
| **Hindi voice agent** | Welcome message and instructions use `{{first_name}}`, `{{order_id}}`, `{{order_amount}}`, `{{items_summary}}`, `{{address_short}}` from the Contact; Hindi speech recognition; an **API function `record_decision`** that writes the buyer's yes / no to our backend during the call (`/action?channel=voice`, checked against the last 4 digits of the phone); **WhatsApp Message** function that sends the outcome in writing during the call, **End Call**; end-of-call webhook → `/kipps/{token}/call-ended`, which keeps the call's summary and transcript on the order (shown on the dashboard) ([setup](kipps/voice-agent.md)). |
| **Voice web embed** | The same agent embedded on ConfirmIt's `/call` page with the order passed as placeholders, so the Hindi call can be shown without a calling number. The dashboard's order detail links to it. |
| **Send-template API** | Timed and one-off messages in the buyer's language: the reminder (`cod_reminder_*`) and status updates (`order_update_*`: shipped, out for delivery). With `KIPPS_SEND_MODE=direct` the backend also sends the first confirmation and rescue templates itself, in case Kipps' campaign runner is not processing webhook leads ([BUGS.md](BUGS.md) #8). |
| **Inbox** | Handed-off chats arrive in manual mode with the AI-written summary on the Contact. |

| Campaign A in Kipps | Campaign B in Kipps |
|---|---|
| ![Campaign A](docs/kipps/campaign-a-workflow.png) | ![Campaign B](docs/kipps/campaign-b-workflow.png) |

**Found while building:** eight reproducible Kipps issues with workarounds, in [BUGS.md](BUGS.md).

## Engineering

- **Order state machine.** 14 stages, an explicit table of allowed moves; an illegal move is refused. Every move writes
  an audit row (from, to, cause, actor) and queues a Contact update.
- **Transactional outbox.** Kipps calls are rows in a jobs table written in the same transaction as the state change:
  nothing is sent unless the change committed, nothing is lost on a restart. Jobs retry up to 5 times with backoff,
  then alert the seller.
- **Resilient Kipps client.** Retries 429/5xx with exponential backoff and jitter, a circuit breaker for outages,
  phones masked in every log line, and workarounds for the API quirks in [BUGS.md](BUGS.md).
- **Idempotency.** Every inbound event has a unique key (`order:<id>`, `courier:<event_id>`); duplicate webhooks are
  no-ops.
- **Security.** Shopify-format HMAC (`X-Shopify-Hmac-SHA256`) and a signed courier webhook. Kipps → backend calls need
  a long secret path token **and** proof of ownership: the buyer's phone, or the last 4 digits of the order's phone
  when Kipps cannot pass the phone. Secrets only in the environment.
- **Privacy.** Consent is an unticked checkbox at checkout, stored with a timestamp; no consent, no messages. Phones are
  masked in logs and on the dashboard (`+91******4459`). Only order fields go to Kipps (the short address, not the
  full one). The voice agent never asks for payment details or OTPs.
- **Explainable risk.** Points with a written reason each: first order, value above 2× the store median, pincode return
  rate, incomplete address, repeated COD orders in 24 h, a name different from past orders.
- **Tests.** pytest with 96% line coverage: every allowed and forbidden stage move, the risk rules, signatures, the
  Kipps client (retries, breaker, documented request bodies, the tag workaround), the worker, both workflow graphs and
  the API end to end. CI runs ruff, mypy (strict), the tests with an 80% floor, a secret scan and a Docker build.

```
app/
  core/          pure rules: stages, risk, phone, signatures, pincodes (no I/O)
  services/      use cases: orders, actions, courier events, deadline, metrics (one transaction each)
  integrations/  Kipps client, payloads, workflows-as-code
  api/           thin FastAPI routers: intake, Kipps callbacks, dashboard
  worker.py      durable job runner
web/             store, courier simulator, seller dashboard (no build step)
kipps/           template texts, knowledge base text
scripts/         kipps_setup.py: custom fields, campaigns, workflows from code
tests/           unit, contract and end-to-end tests
```

## Run it

```bash
cp .env.example .env          # add KIPPS_API_KEY etc.; without a key Kipps calls are recorded, not sent
uv sync
uv run uvicorn app.main:create_app --factory --reload
```

Or with Docker: `docker compose up --build`. Open <http://localhost:8000> (store), `/courier` (courier simulator) and
`/dashboard` (seller dashboard) and `/call` (the Hindi voice agent in the browser, demo mode). Kipps must reach the callbacks over HTTPS: deploy the image or run a tunnel
(`cloudflared tunnel --url http://localhost:8000`).

Kipps setup from code:

```bash
uv run python -m scripts.kipps_setup fields
uv run python -m scripts.kipps_setup campaign ConfirmIt-B-delivery-rescue
uv run python -m scripts.kipps_setup workflow A <campaign-a-uuid>
uv run python -m scripts.kipps_setup workflow B <campaign-b-uuid> --sender-from <campaign-a-uuid>
uv run python -m scripts.kipps_setup workflow C <campaign-c-uuid>   # once a calling number is connected
```

Sample history for a demo: `uv run python -m scripts.seed_history` adds 28 orders (ids `DEMO-…`, phones
+91 90000 …) that go through the real order, buyer and courier code; their Kipps jobs are marked done, so nothing is
sent.

Checks: `uv run pytest --cov=app` · `uv run ruff check .` · `uv run mypy`

| Endpoint | Caller |
|---|---|
| `POST /api/store/orders` | demo store checkout |
| `POST /webhooks/shopify/orders` | Shopify `orders/create` (HMAC) |
| `POST /webhooks/courier` | courier tracking (HMAC) |
| `POST /kipps/{token}/action` | Kipps WhatsApp agent: the buyer's choice |
| `POST /kipps/{token}/lookup` | Kipps WhatsApp agent: order status |
| `POST /kipps/{token}/call-ended` | Kipps voice agent: end-of-call webhook |
| `GET /api/dashboard`, `/api/orders`, `/api/orders/{id}` | seller dashboard |

## What a real launch also needs

- Meta billing on the store's WhatsApp Business account. The templates are approved, but Meta delivers messages that
  ConfirmIt starts (confirmation, reminder, rescue offer) only once a payment method is set. In the demo the buyer
  messages first through the "Confirm on WhatsApp" link after checkout, which needs no template.
- A real courier integration in place of the simulator (the courier webhook is already signed and idempotent).
- A calling number in Kipps for Campaign C (Kipps sells Indian numbers at 500 credits a month), calls only from
  registered caller IDs, and WhatsApp business verification for higher messaging limits.
- Postgres in place of SQLite (same code; set `DATABASE_URL`).

## License

MIT
