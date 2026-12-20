# WhatsApp templates (submit in Kipps → Templates)

All are category **Utility**, no promotion, no links. Every language has **its own template name**
(`cod_confirm_en`, `cod_confirm_hi`, …): Kipps workflow steps and its send-template API pick a template by name only,
so one name in two languages cannot be told apart (see [BUGS.md](../BUGS.md) #6). Names in use:
`cod_confirm_en/hi`, `cod_reminder_en/hi`, `ndr_rescue_en/hi`, `order_update_en/hi`, `seller_alert_en`.

Body variables are positional (`{{1}}`, `{{2}}` …). Map them in the WhatsApp Template node to the contact's
custom fields listed under each template. Meta asks for a sample value per variable; use the ones given.

Rules followed (Meta): no variable at the very start or end, no two variables side by side, enough fixed text
per variable, quick-reply buttons ≤ 25 characters (we keep ≤ 20 for the Kipps flow nodes).

---

## 1. `cod_confirm_en` / `cod_confirm_hi`: confirm a new COD order

**Variables:** {{1}} `first_name` · {{2}} `order_id` · {{3}} `order_amount` · {{4}} `items_summary` ·
{{5}} `address_short`
**Samples:** Priya · CI-1042 · 799 · 1 x Cotton Kurta (M) · Sector 21, Noida 201301

**English body**
```
Hi {{1}}, thank you for your order {{2}} of ₹{{3}} for {{4}}.

Delivery address: {{5}}
Payment: cash on delivery

Please confirm your order so we can ship it.
```
**Footer:** `ConfirmIt order updates`
**Quick-reply buttons:** `Confirm order` · `Change address` · `Cancel order`

**Hindi body**
```
नमस्ते {{1}}, आपके ऑर्डर {{2}} (₹{{3}}, {{4}}) के लिए धन्यवाद।

डिलीवरी पता: {{5}}
भुगतान: कैश ऑन डिलीवरी

कृपया ऑर्डर की पुष्टि करें ताकि हम इसे भेज सकें।
```
**Footer:** `ConfirmIt ऑर्डर अपडेट`
**Quick-reply buttons:** `पुष्टि करें` · `पता बदलें` · `ऑर्डर रद्द करें`

---

## 2. `cod_reminder_en` / `cod_reminder_hi`: reminder when there is no reply

**Variables:** {{1}} `first_name` · {{2}} `order_id` · {{3}} `order_amount`
**Samples:** Priya · CI-1042 · 799

**English body**
```
Hi {{1}}, your order {{2}} of ₹{{3}} is waiting for your confirmation.

We will ship it only after you confirm.
```
**Footer:** `ConfirmIt order updates`
**Quick-reply buttons:** `Confirm order` · `Change address` · `Cancel order`

**Hindi body**
```
नमस्ते {{1}}, आपका ऑर्डर {{2}} (₹{{3}}) आपकी पुष्टि का इंतज़ार कर रहा है।

पुष्टि मिलने के बाद ही हम इसे भेजेंगे।
```
**Footer:** `ConfirmIt ऑर्डर अपडेट`
**Quick-reply buttons:** `पुष्टि करें` · `पता बदलें` · `ऑर्डर रद्द करें`

---

## 3. `ndr_rescue_en` / `ndr_rescue_hi`: the courier could not deliver

**Variables:** {{1}} `first_name` · {{2}} `order_id` · {{3}} `ndr_reason`
**Samples:** Priya · CI-1042 · customer not available

**English body**
```
Hi {{1}}, the courier could not deliver your order {{2}} today.

Reason given by the courier: {{3}}

Please choose what to do next so we can try again.
```
**Footer:** `ConfirmIt order updates`
**Quick-reply buttons:** `Choose new date` · `Fix address` · `I didn't get a call`

**Hindi body**
```
नमस्ते {{1}}, कूरियर आज आपका ऑर्डर {{2}} डिलीवर नहीं कर पाया।

कूरियर ने कारण बताया: {{3}}

कृपया आगे का विकल्प चुनें ताकि हम फिर से डिलीवरी कर सकें।
```
**Footer:** `ConfirmIt ऑर्डर अपडेट`
**Quick-reply buttons:** `नई तारीख चुनें` · `पता ठीक करें` · `मुझे कॉल नहीं आया`

---

## 4. `order_update_en` / `order_update_hi`: status updates (shipped, out for delivery, delivery day)

**Variables:** {{1}} `first_name` · {{2}} `order_id` · {{3}} `status_text`
**Samples:** Priya · CI-1042 · out for delivery today

**English body**
```
Hi {{1}}, here is an update on your order {{2}}: it is {{3}}.

Reply to this message if you have any question about your order.
```
**Footer:** `ConfirmIt order updates`
**Buttons:** none

**Hindi body**
```
नमस्ते {{1}}, आपके ऑर्डर {{2}} की जानकारी: यह {{3}} है।

ऑर्डर के बारे में कोई सवाल हो तो इसी मैसेज का जवाब दें।
```
**Footer:** `ConfirmIt ऑर्डर अपडेट`
**Buttons:** none
**Hindi sample for {{3}}:** `आज डिलीवरी के लिए निकल चुका`

---

## 5. Seller-team alerts (WhatsApp Notification step)

The "Alert seller team" steps use **Kipps' own approved template `account_event_alert_v1`**, sent from the
Kipps.AI number, so alerts work before Meta approves the store's number or templates. Its `{{1}}` is
`ConfirmIt order {{order_id}}` and its `{{2}}` is `{{last_event}}` (both from the Contact). Recipients come from
`SELLER_ALERT_NUMBERS` in `.env` and are set by `scripts/kipps_setup.py`.

`seller_alert_en` below is our own version, for sending alerts from the store's connected number instead.

### `seller_alert_en`

**Variables:** {{1}} `order_id` · {{2}} `last_event`
**Samples:** CI-1042 · high-risk COD order unconfirmed, now on hold

```
ConfirmIt alert for order {{1}}: {{2}}.

Please review it on the seller dashboard.
```
**Footer:** `ConfirmIt seller alerts`
**Buttons:** none

---

## If a template is rejected

- Re-categorised as Marketing: remove any word that sounds like an offer. These have none.
- "Too many variables for the length": add one more fixed sentence (Meta checks the ratio).
- Resubmit under a new name and update `TEMPLATE_PARAMS` / `template_step` in `app/integrations/kipps_workflows.py`
  (and `TEMPLATE_ORDER_UPDATE` for status updates), then rerun `scripts/kipps_setup.py`.
