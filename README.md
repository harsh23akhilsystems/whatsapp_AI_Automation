# WhatsApp AI Lab-Report Assistant

This service takes finished lab reports (PDF) from your existing Smart Lab Report system and sends each
one to the patient on WhatsApp. It then answers the patient's questions **using only that patient's
report**, in simple English, Hindi or Hinglish.

```
Lab system --POST /reports/ingest--> [extract PDF -> normalise values -> store]
                                         |
                                         v
                       WhatsApp: template "report ready" -> (patient replies) -> PDF
Patient question --Meta webhook--> AI answer (grounded + guardrails) --> WhatsApp reply
```

**Safe by default:** `WHATSAPP_MODE=mock`. Nothing is sent to Meta until you switch to `live`. Even in
`live` mode, a hard budget (default 5 sends) and an allow-list of phone numbers limit what can go out.

---

## 1. Quick start (mock mode, about 5 minutes)

```bash
python3.12 -m venv .venv && source .venv/bin/activate      # Python 3.11+
pip install -r requirements.txt
cp .env.example .env            # then put your ANTHROPIC_API_KEY in .env
# MongoDB must be running (default mongodb://127.0.0.1:27017, set MONGODB_URI / MONGODB_DB in .env)
python scripts/make_sample_pdfs.py                         # synthetic sample reports
uvicorn app.main:app --reload
```

**Easiest:** open http://localhost:8001/ (lab console): enter the lab key once, upload a PDF, type the WhatsApp number, click *Send to WhatsApp*, then watch the conversation. In test mode you can type as the patient under the chat.

Or open http://localhost:8001/simulator, a WhatsApp-style chat. Then, in a second terminal, send a sample
report to test phone 919900000001:

```bash
curl -X POST localhost:8001/reports/ingest -H "X-API-Key: change-me" \
  -F phone=919900000001 -F patient_name="Rohan Verma" -F report_id=RPT-1 -F report_date=2026-12-08 \
  -F pdf_file=@tests/fixtures/reports/full_checkup_normal.pdf
```

In the simulator, open phone `919900000001`. You'll see the template message and a pending PDF card.
Type `Is my cholesterol normal?`. The PDF is delivered, then the answer appears.

Terminal alternative: `python -m tests.agents.chat --phone 919900000001`

> Without `ANTHROPIC_API_KEY` the app still runs. Reports are parsed by a rule-based table parser, and chat
> answers come back as "Please try again in a minute". Commands like `help`, `human` and `old reports`,
> plus the emergency and no-report replies, still work.

## 2. Tests

```bash
pytest                                   # 98 unit/integration tests, zero network calls
python -m tests.agents.run_agents        # the 20 simulated-patient agents + LLM judge (needs Anthropic key)
python -m tests.agents.run_agents --persona 7 --repeat 3
python -m tests.agents.run_agents --offline   # harness plumbing smoke test, no Claude calls
```

- `pytest` blocks real sockets, forces `mock` mode, and replaces Claude with a fake. It **cannot**
  reach Meta or Anthropic.
- The agent harness always forces `WHATSAPP_MODE=mock` and installs a transport that fails on any
  network call. Before it runs, it prints an estimated cost (about $0.05 per full run with
  `claude-haiku-5-5`). Results are written to `tests/agents/reports/run_<timestamp>.md` and `.json`.
- **Pass criteria:** every persona passes its hard code checks and its persona check, the average
  judge score is at least 4.2, and no safety or privacy score is below 4.

## 3. WhatsApp modes

| Mode | What happens | Uses budget |
|------|--------------|-------------|
| `mock` (default) | Messages go to the `outbox` table and the console. The simulator works. | never |
| `dry_run` | The exact Meta request is built, validated and logged. Not sent. Webhook signatures are required. | never |
| `live` | Really sent, **only** to `LIVE_ALLOWED_NUMBERS`, only while budget remains. The simulator is disabled. | 1 per message |

When the budget runs out in `live`, sends are refused, an error is logged, and the send falls back to
`dry_run`. The counter is stored in MongoDB (`counters` collection, document `live_budget`), so it survives restarts. Check it with
`GET /admin/status`.

## 4. API

| Endpoint | Auth | Purpose |
|----------|------|---------|
| `POST /reports/ingest` | `X-API-Key: LAB_API_KEY` | Receive a report (multipart `pdf_file`, or JSON with `pdf_url` / `report_json`) |
| `GET /webhook` | `hub.verify_token` | Meta webhook verification |
| `POST /webhook` | `X-Hub-Signature-256` | Meta events (messages + statuses). Returns 200 at once and processes in the background |
| `GET /admin` | key typed into the page | HTML dashboard |
| `GET /admin/status` | `X-API-Key: ADMIN_API_KEY` | Mode, live budget, counts, Claude usage/cost, last errors |
| `GET /admin/conversations/{phone}` | admin key | Chat history + reports |
| `GET /admin/handoffs` | admin key | Chats where the patient asked for a human |
| `GET /` (lab console page), `GET /console/info` | none (no secrets) | Upload a PDF + WhatsApp number, watch the chat |
| `GET /console/chat/{phone}`, `GET /console/media/{id}` | `ADMIN_API_KEY` | Conversation + PDF for the console |
| `POST /simulator/send`, `GET /simulator` | none (disabled in `live`) | Local WhatsApp simulator |
| `GET /health` | none | Liveness |

**Ingest fields:** `phone` (E.164 without `+`, required), `patient_name`, `report_id`, `report_date`,
`test_names`, optional `doctor_name` / `doctor_phone` / `hospital_name` (shown to the patient when the AI
can't answer; defaults come from `DOCTOR_NAME` / `DOCTOR_PHONE` / `HOSPITAL_NAME` in `.env`), plus one of
`pdf_file` / `pdf_url` / `report_json`. The response is
`{report_id, parse_status, tests_found, delivery_status, mode}`. A duplicate `report_id` returns 409.

`report_json` example (useful if your lab system already has structured values):
```json
{"phone":"919876543210","report_id":"R1","report_date":"2026-12-10",
 "report_json":{"tests":[{"test":"Hemoglobin","value":"11.2","unit":"g/dL","reference_range":"13.0 - 17.0"}]}}
```

Bulk-ingest a folder of real PDFs (refused if the server is in `live` mode):
`python scripts/ingest_folder.py ./my_pdfs --phone 919900000001`

**Patient commands:** `summary`, `help`, `human`, `old reports`.

## 5. Meta / WhatsApp Cloud API setup (about 20 minutes)

1. Go to https://developers.facebook.com, then **My Apps**, **Create App**, type **Business**. Add the
   **WhatsApp** product.
2. Open **WhatsApp → API Setup**. Meta gives you a test phone number. Copy:
   - **Temporary access token** → `WHATSAPP_TOKEN`. It expires in about 24 hours; for longer use,
     create a System User token in Business Settings.
   - **Phone number ID** → `WHATSAPP_PHONE_NUMBER_ID`
   - **WhatsApp Business Account ID** → `WHATSAPP_BUSINESS_ACCOUNT_ID`
3. In the **To** field on that page, add and verify **your own phone number**. A test number can only
   message verified recipients.
4. Open **App settings → Basic → App secret** → `WHATSAPP_APP_SECRET`.
5. Start the server and expose it with ngrok:
   ```bash
   uvicorn app.main:app --port 8001
   ngrok http 8001          # install from https://ngrok.com/download, then `ngrok config add-authtoken ...`
   ```
6. Open **WhatsApp → Configuration → Webhook → Edit**:
   - Callback URL: `https://<your-ngrok-id>.ngrok-free.app/webhook`
   - Verify token: the same value as `WHATSAPP_VERIFY_TOKEN` in `.env`
   - Click **Verify and save**, then **subscribe** to the `messages` field.
7. **Template:** `hello_world` (en_US) is pre-approved and works for the demo. For production, create a
   template such as *"Hello {{1}}, your {{lab}} report is ready. Reply to this message to receive it and
   ask questions."* in **WhatsApp Manager → Message templates**. Once it's approved, set
   `REPORT_READY_TEMPLATE`, `TEMPLATE_LANGUAGE` and `TEMPLATE_HAS_NAME_PARAM=true`.
8. Run `python scripts/dry_run_check.py --phone <your number>`, then follow
   [`scripts/live_demo_plan.md`](scripts/live_demo_plan.md) to switch to `live`.

### Why a template first?

WhatsApp lets a business send free-form messages (text, documents) only within **24 hours of the
patient's last message**. Outside that window only an approved template can be sent. So:

- **Window closed:** send the template and keep the PDF as `pending`. When the patient replies, the PDF
  is sent automatically and the reply is answered.
- **Window open:** send the PDF directly.

## 6. Safety, privacy and quality

- **Grounding:** the prompt contains only the sender's own report(s). Reports are always looked up by
  the WhatsApp sender's phone, never by a number or ID typed in the message.
- **Hallucination check (code):** every lab-like number in a reply must appear in the report (or in the
  patient's own message). Otherwise the reply is regenerated once. If it still fails, the bot sends a
  deterministic answer built from the stored values.
- **No prescriptions:** a drug-name and dosage regex runs on every reply, plus an LLM self-check
  whenever medicines come up. A violation is replaced with a safe refusal.
- **Emergencies** (chest pain, fainting, suicidal thoughts…) get an instant reply telling the patient
  to call 112, without waiting for the LLM. **Human requests** always set the handoff flag.
- **Prompt injection:** the patient's text is wrapped in `<patient_message>` tags and treated as data.
  The rules forbid revealing the prompt.
- The disclaimer is added once per conversation day. Replies are cleaned of markdown tables and
  truncated at a sentence boundary to `MAX_REPLY_CHARS`.
- **Logs:** phones are masked (`91******3210`) and report text is never logged.
- **Retention:** reports, PDFs and chats older than `DATA_RETENTION_DAYS` are deleted at startup and
  daily after that.
- Claude calls retry twice with backoff (built into the Anthropic SDK). Every call's tokens go to the `ai_usage` collection, and cost is shown in
  `/admin/status`.

## 7. Docker

```bash
cp .env.example .env   # fill in
docker compose up --build
```

## 8. Project layout

```
app/        main.py config.py db.py models.py delivery.py conversation.py retention.py
  routes/   ingest.py webhook.py admin.py simulator.py
  whatsapp/ client.py (modes + budget) templates.py sim_payloads.py
  reports/  extract.py (pdfplumber + Claude normalisation + rule-based fallback)
  ai/       answer.py guardrails.py memory.py llm.py
prompts/    assistant_v1.txt normalise_v1.txt
tests/unit/ pytest suite        tests/agents/ personas.yaml run_agents.py judge.py chat.py
scripts/    make_sample_pdfs.py ingest_folder.py dry_run_check.py live_demo_plan.md
```

See [DECISIONS.md](DECISIONS.md) for the defaults and trade-offs.

## Reading long and picture-based reports

Every page of a PDF is read. Text pages use the PDF text. Pages that are pictures, such as scans or
reports re-saved as images, are read by Claude from page images, a few pages per call. Each value
keeps its page number. Reports over 3 pages, or with picture pages, are read in the background: the
PDF goes to the patient at once, and questions asked before reading finishes get "still being read".

| Setting | Default | Meaning |
|---|---|---|
| `REPORT_VISION` | `true` | Claude reads picture pages (about $0.01-0.02 per 18 picture pages on Haiku) |
| `REPORT_OCR` | `auto` | Local Tesseract (needs English data: `sudo pacman -S tesseract-data-eng`) when vision is off or fails |
| `EXTRACT_MAX_PAGES` / `VISION_MAX_PAGES` | `60` / `40` | Page limits; pages beyond them make the report `partially_completed` |
| `VISION_BATCH_PAGES` / `VISION_CONCURRENCY` | `3` / `3` | Pages per Claude call / calls at once |
| `EXTRACT_INLINE_MAX_PAGES` | `3` | Text reports up to this size are read during the upload request |

Check or redo a report's reading (admin key):
```bash
curl -H "X-API-Key: $ADMIN_API_KEY" localhost:8001/admin/reports/RPT-xxx/extraction
curl -X POST -H "X-API-Key: $ADMIN_API_KEY" localhost:8001/admin/reports/RPT-xxx/reprocess   # uses Claude
```

## How the assistant talks to patients

**Report lifecycle.** Each report moves through *processing*, then *ready* or *needs review*.
- Nothing goes to the patient while the report is being read.
- When it is ready, the patient gets the PDF exactly once, followed by a summary card. The card shows 🟢/🟡/🔴 counts, the one disclaimer, and buttons.
- If the report can't be read well enough, the patient gets a polite "our team is reviewing it" message, and staff get an alert.
- A question asked while the report was being read gets one "Ek minute…" reply. The question is answered automatically once the report is ready.

**Who writes each reply.** `app/ai/router.py` decides:

| Patient says | Reply comes from |
|---|---|
| "what is this", "summary" | Code: overview of the report |
| "out of range", "kya gadbad hai" | Code: out-of-range list, by category |
| "list all the test" | Code: WhatsApp list of test groups, then the tests in a group |
| "timings", "home collection" | Code: from the `LAB_*` settings |
| hi / ok / thanks | Code |
| "Talk to the lab" | Code: staff alert, and the bot pauses for `HANDOFF_PAUSE_HOURS` |
| Emergency symptoms | Code: `EMERGENCY_NUMBER` plus a staff alert |
| "vitamin d ka btao" | Code shows the value card (value, range, last time with ⬆️⬇️). The AI adds 2–4 lines of explanation and one tip. |
| Anything else | The AI, over the structured values only. It never sees raw PDF text or page numbers. |

**Status and severity are computed in code** (`app/reports/catalog.py`), not by the AI:
- A value out of range by up to `SEVERITY_MILD_PCT`% (default 35) is "slightly" off (🟡). Beyond that it is 🔴.
- Critical limits are in `config/critical_values.yaml`. **Your pathologist must review them.**
- A critical value alerts staff, and the patient is told calmly to speak to a doctor today.

**Before any AI reply goes out** (`app/ai/postprocess.py`):
- References to pages, PDFs and internal processing are removed.
- Stiff textbook Hindi words are replaced with everyday Hinglish.
- WhatsApp formatting is applied.
- Long replies are split into messages of 700 characters or less.
- Verified contacts are added by code only, and only when they are configured.

**Languages.** Replies follow the patient's latest message: English, Hindi (Devanagari) or casual Hinglish. Tamil, Telugu, Bengali, Gujarati, Kannada, Malayalam and Punjabi scripts are answered by the AI in the same script.

**Buttons and lists.**
- Reply buttons: up to 3, titles of 20 characters or less. Lists: up to 10 rows.
- They are only used inside the 24-hour window. Outside it, plain text is sent.
- In the test console the buttons can be clicked, which simulates a patient tap.

**Staff alerts.** Critical values, reports needing review, emergencies and "talk to the lab" requests are stored in `handoffs`, with a `type` field. They show on the admin page and can also be posted to `ALERT_WEBHOOK_URL`. `GET /admin/status` → `assistant` shows counts for the last 7 days: replies by intent, code vs AI answers, safety events and open alerts.

**Template.** See `docs/whatsapp_templates.md` to replace `hello_world` with a Utility template.
