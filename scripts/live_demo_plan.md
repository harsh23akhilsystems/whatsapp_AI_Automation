# Live demo plan: 5 real WhatsApp sends

Only **outgoing message sends** use the budget. Free: your incoming replies (webhook), status updates
(sent/delivered/read), read receipts (blue ticks), media uploads, webhook verification, and anything in
`mock` / `dry_run`.

| # | Send | Triggered by |
|---|------|--------------|
| 1 | Template "report ready" (`REPORT_READY_TEMPLATE`) | ingesting the report |
| 2 | Report PDF (document message) | your first reply on WhatsApp (opens the 24-hour window) |
| 3 | AI answer to question 1 | the same first reply |
| 4 | AI answer to question 2 | your second message |
| 5 | Spare, for one retry | |

> ⚠️ **Make your first reply a real question**, e.g. *"Is my sugar normal?"*. Any reply, even "Hi",
> releases the PDF **and** gets an AI answer. A "Hi" would spend send #3 on a greeting.

## Before you start (costs 0 sends)

1. Do the Meta setup in the README (app, test number, token, app secret, webhook via ngrok).
   With Meta's test number, add **your own phone** to the recipient list in the Meta dashboard first.
2. In `.env` (still `WHATSAPP_MODE=mock`):
   - `LIVE_ALLOWED_NUMBERS=91XXXXXXXXXX` (your number, no `+`)
   - `LIVE_MESSAGE_BUDGET=5`
   - `ANTHROPIC_API_KEY`, `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`
3. Run the dry run and read the payloads it prints:
   ```bash
   python scripts/dry_run_check.py --phone 91XXXXXXXXXX
   ```
   Every config line should say `OK`. You should see three requests: TEMPLATE, DOCUMENT (upload + send),
   and TEXT.
4. Optional: run the whole flow with `WHATSAPP_MODE=dry_run` and the real webhook through ngrok. Send
   yourself a WhatsApp message from your phone to the test number and confirm the server logs
   `DRY_RUN ... validated OK`. Incoming messages are free.
5. A token from the "API Setup" page expires after about 24 hours. Generate a fresh one right before
   the demo.

## Demo

1. Set `WHATSAPP_MODE=live` in `.env` and restart:
   `uvicorn app.main:app --port 8001`. The log should say `LIVE MODE ... (budget 5)`.
2. Check the budget: `curl -H "X-API-Key: $ADMIN_API_KEY" localhost:8001/admin/status` should show
   `remaining: 5`.
3. **Send 1 (template):**
   ```bash
   curl -X POST localhost:8001/reports/ingest -H "X-API-Key: $LAB_API_KEY" \
     -F phone=91XXXXXXXXXX -F patient_name="Your Name" -F report_id=DEMO-1 -F report_date=2026-12-10 \
     -F pdf_file=@tests/fixtures/reports/diabetes_report.pdf
   ```
   You should get `"delivery_status": "template:sent,document:pending"`, and the template arrives on
   your phone.
4. **Sends 2 and 3:** on your phone, reply `Is my sugar normal?`. The PDF arrives, then the answer.
5. **Send 4:** ask `What does HbA1c mean?` (or `HbA1c ka matlab kya hai?` to show Hinglish).
6. **Send 5** is your spare. After it, the server refuses to send and logs the refusal. Any further
   reply is built as `dry_run` and is **not** sent.

## If something fails

- **Template not received:** check `/admin/status` → `last_errors`.
  - A rejected send (HTTP 4xx from Meta) is **refunded** to the budget automatically.
  - Common causes: an expired token (401), your number not in the test-number recipient list (131030),
    or a wrong template name or language.
- **Template received but no PDF or answer after you reply:** the webhook isn't reaching the server.
  Check that ngrok is running, the webhook URL is set and the `messages` field is subscribed. Also
  check that `WHATSAPP_APP_SECRET` matches, or signatures are rejected with 403.
- **Timeouts are not refunded**, because Meta may still have delivered the message. That is what the
  spare send is for.
- To see the budget counter: `mongosh Whatsapp_AI_Automation --eval 'db.counters.findOne({_id:"live_budget"})'` (or open the `counters` collection in MongoDB Compass).
