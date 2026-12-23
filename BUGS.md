# Kipps.AI issues I ran into

Notes I kept while building ConfirmIt on my own Kipps account, with what I did to get around each one.

## 1. Updating a contact with POST ignores the tags

I created a contact with `POST /api/v1/contacts/contacts/` and tags `["cod", "risk-low"]`. Later I sent the same
POST for the same phone number with tags `["cod", "rescued"]` and a new `order_stage`.

The `order_stage` changed, but the tags stayed `["cod", "risk-low"]`, and there was no error. Since the same call
updates the other fields, I expected the tags to update too.

Workaround: after the POST I compare the tags and send a `PATCH /api/v1/contacts/contacts/{id}/` with the right
ones (`upsert_contact` in [app/integrations/kipps.py](app/integrations/kipps.py)).

## 2. `{{phone_number}}` is not filled in WhatsApp API functions

The docs (Voice Agent, Dynamic parameters) say placeholders also work in WhatsApp function parameters. I set an
API function URL to `https://<host>/action?phone={{phone_number}}` and messaged the agent on WhatsApp. My server got
`phone={{phone_number}}` as plain text. Putting it in a header (`X-Buyer-Phone`) gave the same result.

This matters because the backend has no way to know which WhatsApp user is asking, so it can't safely act on
"confirm my order".

Workaround: when no real number arrives, the bot asks the buyer for the last 4 digits of the order's phone number
and checks them first (`verified_order` in [app/api/kipps_callbacks.py](app/api/kipps_callbacks.py)).

## 3. Voice agent API doesn't apply `prompt` or `user_language`

I created a voice agent with `POST /speech/voicebot/`, sending a prompt and `"user_language": "hi"`. It returned
201, but with `"user_language": "en"`, and the prompt didn't show up in the dashboard (the greeting field had the
default "You are a helpful assistant."). An error would have been easier to deal with than a silent default.

Workaround: I set the instructions and the language in the dashboard.

## 4. Automatic replies are off for a new WhatsApp number

After connecting my number and attaching it to the WhatsApp AI agent, the agent didn't reply to anything. Chats
showed up in the Inbox as MANUAL. The fix was a switch in Inbox settings (WhatsApp Number Settings, "Automatic
response"), which was off. Nothing in the setup or the agent page mentions it.

## 5. Python's built-in `urllib` gets blocked

Requests from Python's `urllib.request` get `403 error code: 1010` from `backend.kipps.ai` on every API call. curl
and httpx work fine. It seems to be the default `Python-urllib` User-Agent being blocked; sending my own User-Agent
fixed it. The API docs don't mention this.

## 6. Same template name in two languages can't be told apart

I had `cod_confirm_v1` approved in both English and Hindi. In a workflow's WhatsApp Template step, the dropdown
lists it twice with no language, and both entries preview the Hindi text. The saved step only keeps the template
name, and the send-template API is documented with just `template_name`, so an English step would send the Hindi
message.

Workaround: I use a separate name per language (`cod_confirm_en`, `cod_confirm_hi`, and so on), set in
[app/integrations/kipps_workflows.py](app/integrations/kipps_workflows.py).

## 7. The documented send-template API fails with an API key

`POST /integrations/external/whatsapp/send-template/` is the endpoint in the API schema, with `parameters` as a list.
With an API key, a list gives `500 'list' object has no attribute 'items'`, and an object gives
`500 User is not authenticated.` What works is `POST /integrations/whatsapp-agent/send-template/` with the sending
`whatsapp_number` and the values grouped as `"parameters": {"body": [...]}`. That format isn't documented anywhere,
so I found it by trial and error.

Workaround: ConfirmIt uses the agent endpoint and looks up the connected number once (`send_template` in
[app/integrations/kipps.py](app/integrations/kipps.py)).

## 8. Campaign leads from the webhook trigger never start

On 23 Dec, every lead sent to a workflow campaign's API/Webhook trigger was accepted (`{"status": "accepted"}`) and
shows up in the campaign's audience, but stays "Not Started" (`/campaign/leads/{uuid}/workflow-status/` returns
`not_started` with no nodes) while the campaign is active. Restarting, pausing and resuming, saving the workflow from
the UI, and even a brand-new campaign with just a trigger and a router gave the same result. On 19 Dec the same setup
ran leads straight away.

Workaround: `KIPPS_SEND_MODE=direct` makes the backend send the campaign's first template itself through the
send-template API, with the same Contact values, so buyers still get the message and reply to the same AI agent.

## A few suggestions

- `GET /integrations/whatsapp-user/` returns the number's Meta access token, the connection `code` and the
  `whatsapp_webhook_token` in plain text. If an API key leaks, these leak with it, so masking them would help.
- Workflows have no wait or delay step, so a reminder can only follow a message seconds later. A "wait N minutes"
  step would let follow-ups live in the workflow instead of the backend.
- Calls from Kipps to my server (API functions and the voice end-of-call webhook) aren't signed, so I had to put a
  secret in the URL path. A signature header, like Shopify's HMAC header, would be better.
- The plans page says the first WhatsApp number is free for the first month, but my wallet shows a 999-credit
  "WhatsApp Recharge" on 18 Dec for my first number. I wasn't sure if the free month applied.
