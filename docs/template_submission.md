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
