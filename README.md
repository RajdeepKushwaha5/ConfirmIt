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


## Live run: proof it works

Real runs on 23 Dec 2026 against Kipps and WhatsApp, recorded in the [demo video](https://youtu.be/f08_GhZX8mA).
Times are IST. In this run the buyer starts the chat with the "Confirm on WhatsApp" link after checkout (see
[Path to production](#path-to-production) for why).

| Order | What happened | Where it shows |
|---|---|---|
| CI-50941, ₹6,499 lehenga, COD | Risk **85 (high)** with four written reasons; Kipps contact written with 14 custom fields and tags | Store and Kipps Contacts, video 0:12 and 1:04 |
| CI-50941 | 4:39 pm: the buyer writes "मेरा ऑर्डर CI-50941 कन्फ़र्म करें"; the Kipps agent calls `order_action`, the backend asks for the last 4 digits, then confirms. The dashboard flips live | WhatsApp, video 1:23 |
| CI-50941 | 4:40 pm: courier failed attempt (simulator). The buyer asks where the order is; the agent explains and books a new date, **24 Dec**. Stage: rescue scheduled | WhatsApp, video 2:51 |
| CI-50941 | 4:42 pm: "the courier never called, I want a person". `order_action` (handoff), `assign_to_human_agent` and `notify_team_on_whatsapp` all succeed; the chat moves to the Kipps Inbox and the seller team gets a WhatsApp alert | Kipps Inbox, video 3:32 |
| CI-29377, ₹2,398, COD | 4:54 pm: the Hindi Kipps voice agent reads the order; the buyer says "haan"; `record_decision` confirms it, then `end_call`. The transcript is stored on the order | `/call` page, video 1:50 |

| Hindi confirmation on WhatsApp | Rescue: a new delivery date in the same chat |
|---|---|
| ![WhatsApp confirmation](docs/images/whatsapp-confirm.png) | ![WhatsApp rescue](docs/images/whatsapp-rescue.png) |

| Dispute handed to a person (Kipps Inbox, function calls) | Hindi voice call: confirmed by voice |
|---|---|
| ![Kipps Inbox handoff](docs/images/kipps-inbox-handoff.png) | ![Voice call confirmed](docs/images/voice-call-confirmed.png) |

## Judging criteria: where to find the evidence

| Criterion | Evidence |
|---|---|
| **Problem clarity** | [The problem](#the-problem) with Meesho's own IPO-filing numbers; video 0:12 to 0:43 |
| **Workflow depth and logic** | 14-stage state machine ([`app/core/stages.py`](app/core/stages.py)), timed reminder and deadline jobs ([`app/worker.py`](app/worker.py), [`app/services/deadline.py`](app/services/deadline.py)), campaigns as code ([`app/integrations/kipps_workflows.py`](app/integrations/kipps_workflows.py)); confirm, rescue and dispute on one order in the [live run](#live-run-proof-it-works) |
| **WhatsApp-native experience** | Hindi and English templates with quick-reply buttons ([`kipps/templates.md`](kipps/templates.md)); the agent answers in the buyer's language and books changes in the chat; one-tap "Confirm on WhatsApp" link ([`app/api/intake.py`](app/api/intake.py)); video 1:23 and 2:51 |
| **Technical feasibility** | Transactional outbox with retries, signed and idempotent webhooks, circuit breaker ([Engineering](#engineering)); 322 tests, 96% coverage, CI with lint, strict types and a secret scan; eight Kipps issues with workarounds in [BUGS.md](BUGS.md) |
| **Escalation design** | Ownership check before any change; dispute or "talk to a person" writes a summary, moves the order to "needs a person", calls Assign to Human Agent and alerts the seller team on WhatsApp ([`app/services/actions.py`](app/services/actions.py), [`kipps/whatsapp-agent.md`](kipps/whatsapp-agent.md)); high-risk orders go on hold at the deadline; video 3:32 |
| **Voice (bonus)** | Hindi Kipps voice agent with `record_decision`, WhatsApp Message and End Call ([`kipps/voice-agent.md`](kipps/voice-agent.md)); web embed on [`web/call.html`](web/call.html); call transcripts kept by [`app/api/kipps_callbacks.py`](app/api/kipps_callbacks.py); video 1:50 |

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


## Decisions and trade-offs

- **The backend times the follow-ups, not the campaign.** Kipps workflows have no wait step, so a reminder chained
  after "delivered" would go out seconds later. The backend schedules the reminder and the deadline as jobs and skips
  them when the buyer has already answered. Downside: the timing logic lives outside Kipps.
- **Ownership is proven with the last 4 digits.** Kipps does not pass the sender's number to API functions
  ([BUGS.md](BUGS.md) #2), so a backend cannot tell who wrote "confirm my order". ConfirmIt asks for the last 4 digits
  of the order's phone before changing anything. Downside: one extra message for the buyer.
- **A transactional outbox instead of calling Kipps directly.** Every Kipps call is a job written in the same
  transaction as the stage change, so nothing is sent for a change that failed and nothing is lost on a restart.
  Downside: a few seconds of delay and a worker to run.
- **Campaigns defined as code.** The graphs live in Python, are checked by Kipps' workflow API and saved by a script,
  so the setup is reviewable and repeatable. Downside: settings that only exist in the Kipps UI (template choice,
  numbers) have to be preserved on every save, which the script does.
- **SQLite now, Postgres by configuration.** SQLAlchemy keeps the code the same; SQLite makes the demo run with one
  command. Downside: one writer at a time, fine for a single store.
- **A buyer-first link while Meta billing is pending.** Meta delivers messages that a business starts only once a
  payment method is set. A "Confirm on WhatsApp" link lets the buyer start the chat, which needs no paid template, so
  the whole flow still runs on real WhatsApp.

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

### Configuration

Copy `.env.example` to `.env`. Without a Kipps key the app runs in demo mode: every Kipps call is recorded on the
dashboard instead of being sent, so nothing else is required to try it.

| Setting | Required | What it does |
|---|---|---|
| `KIPPS_API_KEY` | for live Kipps | Kipps developer key; empty means demo mode |
| `KIPPS_CALLBACK_TOKEN` | for live Kipps | Long random path segment Kipps uses to call `/kipps/<token>/action`, `/lookup`, `/call-ended` |
| `KIPPS_CONFIRM_WEBHOOK_URL`, `KIPPS_NDR_WEBHOOK_URL` | for campaign mode | API/Webhook trigger URLs of Campaigns A and B |
| `KIPPS_SEND_MODE` | optional | `campaign` (default) starts Campaigns A/B; `direct` makes the backend send the same templates itself |
| `KIPPS_AGENT_UUID`, `KIPPS_WHATSAPP_NUMBER` | for live Kipps | WhatsApp agent and sender number for one-off templates (the number is looked up if empty) |
| `STORE_WHATSAPP_NUMBER` | optional | Turns on the "Confirm on WhatsApp" link after checkout |
| `KIPPS_VOICE_AGENT_ID`, `KIPPS_CALL_WEBHOOK_URL` | optional | Hindi voice agent; Campaign C (calls) is off while the URL is empty |
| `SELLER_ALERT_NUMBERS` | optional | Seller team numbers for WhatsApp alerts |
| `SHOPIFY_WEBHOOK_SECRET`, `COURIER_WEBHOOK_SECRET` | for those webhooks | HMAC secrets for Shopify orders and courier events |
| `DATABASE_URL` | optional | SQLite by default; a Postgres URL in production |
| `DEMO_MODE` | optional | Courier simulator, demo controls and the browser call page; turn off in production |
| `CONFIRM_REMINDER_MINUTES`, `CONFIRM_DEADLINE_MINUTES` | optional | When the reminder goes out (30) and when an unconfirmed order is decided (120) |
| `STORE_MEDIAN_AMOUNT`, `HANDOFF_AMOUNT`, `RTO_COST_RUPEES`, `MAX_DELIVERY_ATTEMPTS` | optional | Risk and escalation thresholds, and the cost used for "RTO loss prevented" |

To add sample history to the dashboard: `uv run python -m scripts.seed_history` (28 orders with ids `DEMO-…`, run
through the real code; nothing is sent).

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

## Path to production

Everything above runs today. Going live is configuration, not new code:

- **Meta billing** on the store's WhatsApp Business account, so Meta delivers the messages ConfirmIt starts (the
  templates are already approved). Until then the buyer starts the chat through the "Confirm on WhatsApp" link, as in
  the demo.
- **A Kipps calling number** to switch on Campaign C, so the Hindi voice agent dials the buyer instead of running in
  the browser.
- **A real courier feed** in place of the simulator. The courier webhook is already signed and idempotent.
- **Postgres** in place of SQLite: set `DATABASE_URL`, same code.

## License

MIT
