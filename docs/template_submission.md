# Submitting the `report_ready_v1` template (Meta Business Manager)

The bot sends the report PDF **inside** this template, so it can go out the moment the report is ready, even if
the patient has never written to us. Until Meta approves it, the bot keeps using the template in `.env`
(today: `hello_world`, where the PDF waits until the patient writes).

Template definition (source of truth): `templates/report_ready_v1.json` (English `en` + Hindi `hi`).

| Part | Content |
|---|---|
| Category | **Utility** (transactional only: no offers, discounts or "book now" wording, or Meta may move it to Marketing) |
| Header | **Document** (the report PDF) |
| Body | `Hi {{1}}, your My Smart Lab report for sample collected on {{2}} is ready. 📄`<br>`Report ID: {{3}}`<br>`Tap below if you have any questions about your results.` |
| Variables | {{1}} first name only · {{2}} sample date, e.g. `14 Dec 2026` · {{3}} report ID. No test values (privacy) |
| Footer | `My Smart Lab` |
| Buttons | Quick reply: `Explain my report`, `Talk to the lab` (Hindi: `रिपोर्ट समझाइए`, `लैब से बात करें`) |

## Option A: by hand (about 10 minutes + Meta review)

1. Open **business.facebook.com → WhatsApp Manager → Account tools → Message templates → Create template**.
2. Category **Utility**, name `report_ready_v1`, language **English**.
3. Header: **Media → Document**. Upload `templates/sample_report.pdf` as the example (it contains no patient data).
4. Body: paste the body above exactly. Click **Add sample** and give: `Asha`, `14 Dec 2026`, `MSL-102938`.
5. Footer: `My Smart Lab`.
6. Buttons: **Quick reply** → `Explain my report`; add another **Quick reply** → `Talk to the lab`.
7. Submit. Then **Add language → Hindi (hi)** on the same template and repeat with the Hindi texts from
   `templates/report_ready_v1.json`.
8. Wait for status **Active / Approved** (usually minutes, at most 24 h). If it is rejected or put in
   *Marketing*, remove any wording that sounds promotional and resubmit as `report_ready_v2`.

## Option B: with the script

```bash
python -m scripts.submit_templates            # dry run: prints the exact API calls, sends nothing
python -m scripts.submit_templates --submit   # asks you to type SUBMIT, then uploads the sample PDF and submits both languages
```
Needs in `.env`: `WHATSAPP_TOKEN` (System User token with `whatsapp_business_management`),
`WHATSAPP_BUSINESS_ACCOUNT_ID` (WABA ID) and `WHATSAPP_APP_ID` (for the sample upload).

## After approval: switch the bot over

In `.env`:
```
REPORT_READY_TEMPLATE=report_ready_v1
TEMPLATE_LANGUAGE=en
TEMPLATE_LANGUAGE_HI=hi
REPORT_TEMPLATE_DOCUMENT=true
# optional: an approved text-only template used if report_ready_v1 is ever paused/rejected
REPORT_FALLBACK_TEMPLATE=
TEMPLATE_PARAMS=name,date
```
Restart the bot. The startup log must no longer show "has no PDF header".

Test with one allowed number first (`WHATSAPP_MODE=live`, `LIVE_ALLOWED_NUMBERS=<your number>`): upload a report
on the console with **"Patient agreed to receive reports on WhatsApp"** ticked. You should get the template with
the PDF attached; tap **Explain my report** and you get the summary card.

## If Meta pauses or rejects the template later

- The bot alerts staff (`handoffs` type `template_failed`, visible in /admin) for every report it could not send.
- With `REPORT_FALLBACK_TEMPLATE` set, it sends that template instead and the PDF follows in chat when the
  patient writes.
- Fix the template in WhatsApp Manager (quality rating, wording), or submit `report_ready_v2` and change
  `REPORT_READY_TEMPLATE`.

## Optional: a text-only fallback template

Used only if `report_ready_v1` is paused or rejected (`REPORT_FALLBACK_TEMPLATE`). It has no PDF; the PDF and
summary follow in chat once the patient taps a button or replies. Submit it as a separate **Utility** template,
e.g. `report_notice_v1`, English (`en`) and Hindi (`hi`):

```
Hi {{1}}, your My Smart Lab report from {{2}} is ready. Tap below to receive it here.
```
```
नमस्ते {{1}}, My Smart Lab में आपकी रिपोर्ट ({{2}}) तैयार है। रिपोर्ट यहीं पाने के लिए नीचे टैप करें।
```
Quick-reply buttons: `Get my report` / `मेरी रिपोर्ट` and `Talk to the lab` / `लैब से बात करें`. Sample values:
`Rahul`, `9 Dec`. Keep it free of links and promotions; a variable must not start or end the body.

```
REPORT_FALLBACK_TEMPLATE=report_notice_v1
TEMPLATE_PARAMS=name,date        # what fills {{1}}, {{2}}: name | tests | date
```

## Before going live

1. `WHATSAPP_MODE=dry_run`: the outbox shows the exact template request that would go to Meta.
2. `WHATSAPP_MODE=live` with only your own number in `LIVE_ALLOWED_NUMBERS`.
3. Use a System User access token: Meta's temporary tokens expire after 24 hours.
