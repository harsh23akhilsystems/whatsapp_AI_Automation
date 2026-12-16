# Configuration reference

All settings are environment variables (put them in `.env`; never commit secrets). Defaults are safe for local
testing. **Bold** = must be set for go-live.

## WhatsApp

| Variable | Default | What it does |
|---|---|---|
| `WHATSAPP_MODE` | `mock` | `mock` (nothing leaves the machine), `dry_run` (prints exact API calls), `live` |
| **`WHATSAPP_TOKEN`** | – | System-user access token (needs `whatsapp_business_messaging`; `whatsapp_business_management` for the template script) |
| **`WHATSAPP_PHONE_NUMBER_ID`** | – | Sending number ID |
| **`WHATSAPP_APP_SECRET`** | – | Verifies `X-Hub-Signature-256` on every webhook; unsigned/invalid calls are rejected outside mock mode |
| **`WHATSAPP_VERIFY_TOKEN`** | `my-verify-token` | Webhook subscription check; change it |
| `WHATSAPP_BUSINESS_ACCOUNT_ID` | – | WABA ID (template submission script) |
| `WHATSAPP_APP_ID` | – | App ID (sample-PDF upload in the template script) |
| `WHATSAPP_API_VERSION` / `WHATSAPP_GRAPH_BASE` | `v21.0` / graph.facebook.com | Graph API |
| `LIVE_MESSAGE_BUDGET` / `LIVE_ALLOWED_NUMBERS` | – | Safety caps for testing live mode: total sends, and an allow-list |
| `TYPING_INDICATOR` | `true` | Shows "typing…" while an answer is prepared |

## Report delivery (phase 3)

| Variable | Default | What it does |
|---|---|---|
| **`REPORT_READY_TEMPLATE`** | `report_ready_v1` | Approved Utility template sent the moment a report is ready (docs/template_submission.md) |
| `REPORT_TEMPLATE_DOCUMENT` | `true` (false for hello_world) | The template has a DOCUMENT header carrying the PDF |
| `TEMPLATE_LANGUAGE` / `TEMPLATE_LANGUAGE_HI` | `en` / `hi` | Template language codes as approved |
| `REPORT_FALLBACK_TEMPLATE` | – | Approved text-only template sent if the main one is paused/rejected (staff are alerted anyway) |
| `TEMPLATE_PARAMS` / `TEMPLATE_HAS_NAME_PARAM` | – / false | Body variables of the fallback template, e.g. `name,date` |
| `UNDELIVERED_RETRY_HOURS` | `6` | Not delivered after this → one retry, then a staff alert |
| `PDF_LINK_ABOVE_MB` | `15` | Bigger PDFs go as a signed link instead of a WhatsApp document |
| **`CONSENT_REQUIRED`** | `true` | Reports are only sent to numbers with a recorded WhatsApp opt-in (console tick box / `whatsapp_opt_in` on upload). STOP opts out, START opts back in |

## Answers and safety

| Variable | Default | What it does |
|---|---|---|
| **`ANTHROPIC_API_KEY`** | – | Claude API key (answers that need AI; picture pages of reports) |
| `ANTHROPIC_MODEL` / `ANTHROPIC_JUDGE_MODEL` | `claude-haiku-5-5` | Small, fast model: question type, test names, report reading / medicine self-check model |
| `ANTHROPIC_EXPLAIN_MODEL` | `claude-sonnet-5-5` | Bigger model, used only for explanations and open questions |
| `ANTHROPIC_EFFORT` / `ANTHROPIC_TIMEOUT_S` | `low` / `90` | |
| `PROMPT_VERSION` | `v6` | `prompts/assistant_<v>.txt`; stored on every reply with the KB version |
| `HISTORY_TURNS`, `MAX_REPLY_CHARS`, `MAX_MESSAGE_CHARS`, `ANSWER_TIMEOUT_S`, `ANSWER_MAX_TOKENS` | | Answer size/time limits |
| `SEVERITY_MILD_PCT` | `35` | How far outside the range still counts as "slightly" high/low |
| `CRITICAL_CALLBACK_MINUTES` | `60` | A critical value creates a call-back task due within this; overdue → second alert |
| `REVIEW_SAMPLE_PCT` | `5` | Share of AI replies put in the review queue at random (critical/emergency/medicine/👎 always) |
| `EMERGENCY_NUMBER` | – | Shown in emergency replies (112 is always included) |
| `REPLY_WATCHDOG_MINUTES` | `5` | A patient message with no reply after this alerts staff |
| `OFFICE_HOURS` / `OFFICE_DAYS` / `OFFICE_TZ` | `09:00-19:00` / `Mon-Sat` / `Asia/Kolkata` | "Talk to the lab" outside these hours tells the patient when the team is back |
| `HANDOFF_PAUSE_HOURS` | `12` | How long the bot stays quiet after a staff member replies |
| `MEDIA_VISION` | `false` | Read photos of reports with Claude (paid per photo). PDFs from patients are read locally, free |
| `MAX_MEDIA_MB` | `10` | Largest patient file downloaded |
| `STT_PROVIDER` | – | Speech-to-text for voice notes (interface in app/providers/stt.py; off = "please type") |

Clinical content: `config/critical_values.yaml` (critical limits) and `app/knowledge/tests_kb.yaml` (explanations).
Both need `reviewed_by` / `reviewed_on` from the pathologist; until then the bot warns at start and CI warns.

## Privacy (DPDP)

| Variable | Default | What it does |
|---|---|---|
| **`DATA_ENCRYPTION_KEY`** | – | Fernet key; stored PDFs are encrypted at rest. Generate: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Keep a backup: without it encrypted PDFs cannot be read |
| `PUBLIC_BASE_URL` / **`LINK_SECRET`** | – | Signed, expiring report links `/r/<token>` (SMS fallback, large PDFs). Without them no links are made |
| `LINK_VALID_HOURS` | `72` | Link lifetime |
| `VERIFY_MODE` | `off` | `last4` (last 4 characters of the report ID) or `dob` (needs `patient_dob` from the lab) before report details |
| `VERIFY_VALID_DAYS` | `30` | How long a check is valid |
| `RATE_LIMIT_PER_MIN` | `20` | Inbound messages per number per minute (one polite notice beyond) |
| `DATA_RETENTION_DAYS` | see config | Old chat data is deleted daily |

MongoDB itself should run with disk encryption (encrypted volume or MongoDB encrypted storage engine): that is an
operations task outside this code.

## Lab details and contacts (never invented by the bot)

`LAB_NAME`, `LAB_PHONE`, `LAB_ADDRESS`, `LAB_TIMINGS`, `LAB_HOME_COLLECTION`, `DOCTOR_NAME`, `DOCTOR_PHONE`,
`HOSPITAL_NAME`, `HOSPITAL_PHONE`, `HOSPITAL_ADDRESS`: shown only when set; the doctor details sent with a report
take priority (docs in README).

## Running

`LAB_API_KEY`, `ADMIN_API_KEY` (**change both**), `MONGODB_URI`, `MONGODB_DB`, `MONGODB_TIMEOUT_MS`,
`WORKER_CONCURRENCY`, `DEBOUNCE_MS`, `MAX_DEBOUNCE_MS`, `QUEUE_INLINE`, `SIMULATOR_ENABLED` (**false in production**),
`ALERT_WEBHOOK_URL` (Slack/Teams/Google Chat incoming webhook for staff alerts), `LOG_LEVEL`.
Report reading: `REPORT_VISION`, `REPORT_VISION_MODEL`, `REPORT_OCR`, `VISION_*`, `EXTRACT_*`, `NATIVE_MIN_CHARS`,
`REPORT_TEXT_MAX_CHARS`.

## Several reports per patient (Postgres + pgvector)

| Setting | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | empty | The bot's restricted role. Empty = off, MongoDB only |
| `DATABASE_ADMIN_URL` | empty | Owner role, read only by `scripts/setup_rag.py` |
| `RAG_HASH_KEY` | empty | Key for phone hashes. Changing it makes stored reports unreachable |
| `EMBED_MODEL`, `EMBED_DIM` | MiniLM multilingual, `384` | Local model; stored with each chunk. Another size needs a new database |
| `RAG_MIN_SCORE` | `0.45` | Similarity below this counts as "not found" |
| `RAG_CONTEXT_TOKENS` | `800` | Rows + comments + last 3 messages sent to the AI |
| `PDF_TO_LLM` | `false` | `true` lets Claude read pictures of scanned pages |
