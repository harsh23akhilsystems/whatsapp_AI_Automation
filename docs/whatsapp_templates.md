> **Superseded in phase 3** by [`template_submission.md`](template_submission.md): the report PDF now travels
> inside the `report_ready_v1` template. This page is kept for the text-only fallback template
> (`REPORT_FALLBACK_TEMPLATE`).

# WhatsApp "report ready" template

WhatsApp only lets a business start a conversation (or write after 24 hours of silence) with a
**pre-approved template**. The bot sends this template when a report is ready and the patient has not
messaged in the last 24 hours. The PDF and the summary follow automatically as soon as the patient taps
a button or replies.

`hello_world` (the default) is Meta's test template. It works only for testing and says nothing about
the report. Replace it before going live.

## 1. Create the template in Meta

WhatsApp Manager → Message templates → Create template.

| Field     | Value                                                     |
|-----------|-----------------------------------------------------------|
| Category  | **Utility** (a report notification is not marketing)      |
| Name      | `report_ready_v1`                                         |
| Languages | English (`en`), and Hindi (`hi`) as a second language     |

**Body (English)**

```
Hi {{1}}, your {{2}} report from {{3}} is ready at My Smart Lab. Tap below to receive it here.
```

Sample values for review: `Rahul`, `Thyroid, Vitamin D`, `9 Dec`.

**Body (Hindi)**

```
नमस्ते {{1}}, My Smart Lab में आपकी {{2}} रिपोर्ट ({{3}}) तैयार है। रिपोर्ट यहीं पाने के लिए नीचे टैप करें।
```

**Buttons:** add two Quick reply buttons:

- `Get my report` / `मेरी रिपोर्ट`
- `Talk to the lab` / `लैब से बात करें`

A tap opens the 24-hour window. The bot then sends the PDF and the summary card. "Talk to the lab" alerts staff.

Notes for approval:

- Keep it free of promotions and links.
- Variables must not start or end the body.
- Approval usually takes minutes to a few hours.

## 2. Configure the bot (`.env`)

```
REPORT_READY_TEMPLATE=report_ready_v1
TEMPLATE_LANGUAGE=en
TEMPLATE_LANGUAGE_HI=hi
TEMPLATE_PARAMS=name,tests,date
```

- `TEMPLATE_PARAMS` lists what fills `{{1}}`, `{{2}}`, `{{3}}`, in order:
  - `name`: the patient's first name
  - `tests`: up to 3 test groups from the report, e.g. "Thyroid, Vitamins"
  - `date`: the report date, e.g. "9 Dec"
- Leave `TEMPLATE_PARAMS` empty for a template without variables (like `hello_world`).
- The Hindi variant is used when the patient's last messages were in Hindi (Devanagari). Everyone else gets English.

Restart the bot after changing `.env`.

## 3. Check before going live

1. Run in `WHATSAPP_MODE=dry_run`: the outbox shows the exact template request that would be sent to Meta.
2. Then use `WHATSAPP_MODE=live` with only your own number in `LIVE_ALLOWED_NUMBERS`.
3. The access token must be valid. Meta's temporary tokens expire after 24 hours, so use a System User token.
