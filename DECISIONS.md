# Decisions and defaults

These are choices made without asking, and why.

## Platform
- **Python 3.12 venv** (via `uv`). The system Python is 3.14, which some wheels (pdfplumber deps,
  uvloop) lag behind. Code is 3.11+ compatible.
- **LLM provider: Anthropic Claude** (switched from OpenAI on 2026-12-14 at the user's request; the
  user has an Anthropic key, not an OpenAI one).
  - Model: `claude-opus-5-5` for answering and judging (`ANTHROPIC_MODEL`, `ANTHROPIC_JUDGE_MODEL`).
    Verified available on the user's key. Price: $4 / $20 per 1M input/output tokens.
  - A much cheaper option is `claude-haiku-5-5` ($0.10 / $0.50): set it in `.env` if cost matters more
    than answer quality. A full agent run is about $3.30 on Opus 5.5 and about $0.08 on Haiku 5.5.
  - Effort: `low` for patient answers (chat), the medicine self-check and the simulated patients;
    `medium` for the judge. Raise `ANTHROPIC_EFFORT` if answers need more care.
  - JSON: structured outputs (`output_config.format` with a JSON schema per call, in
    `app/ai/schemas.py`), so replies always parse.
  - Refusal fallbacks are on (beta `server-side-fallback-2026-07-01`, `fallbacks="default"`). If the
    model still declines, the patient gets the "try again" message.
  - The per-patient system prompt is prompt-cached (`cache_control`), so later turns in a chat cost less.
    `ai_usage.prompt_tokens` stores billable-equivalent input (cache writes ×1.25, cache reads ×0.1).
  - `max_tokens` is 16000 per call because thinking (always on for Opus 5.5) counts toward it; it's a
    ceiling, not a cost.
  - Retries: the Anthropic SDK retries 429/5xx/timeouts twice with exponential backoff.
- **WhatsApp Graph API version:** `v21.0` as specified. It's configurable (`WHATSAPP_API_VERSION`);
  check Meta's changelog for the current version before going live.
- **MongoDB** (switched from SQLite on 2026-12-14 at the user's request), via synchronous `pymongo`
  inside async handlers. Every operation is a few milliseconds, so a thread pool isn't worth the
  complexity at this scale. Database `MONGODB_DB` (default `Whatsapp_AI_Automation`) sits on the same local
  server as the Smart Lab Report databases but never touches them. Collections and fields are listed
  in `app/db.py`.
  - Integer `_id`s from a `counters` collection keep chat and outbox order and short ids in URLs.
  - Atomicity without transactions: the live budget is one `find_one_and_update` with
    `used < limit`; pending PDFs are claimed with a conditional update, so two webhooks arriving
    together can't both send one; duplicate inbound ids hit the `_id` unique key.
  - Tests and the agent harness use `mongomock` (in-memory), so they never touch real data.
  - Old SQLite data was copied over once, then SQLite was removed completely.
  - Exactly 9 collections: patients, reports, messages, outbox, handoffs, ai_usage, error_log,
    processed_ids, counters. The live-send budget is the `live_budget` document in `counters`.
  - Report PDFs are stored inside their `reports` document (binary `pdf` field), not on disk, so the
    PDF size limit is 15 MB (MongoDB documents max out at 16 MB). Nothing is kept outside MongoDB.

## WhatsApp delivery
- **24-hour window:** tracked with `patients.last_inbound_at`.
  - Window closed: template, and the PDF stored as an `outbox` row with `status=pending`. It's sent on
    the patient's next message; the pending row becomes `superseded` and a new row records the real send.
  - Window open: the PDF is sent directly, with no template.
- If ingest has only `report_json` (no PDF), an open window gets the caption as a text message; a closed
  window gets only the template.
- **Budget accounting (live):** a unit of budget is reserved atomically just before the POST to
  `/messages`.
  - **Refunded** if Meta returns non-2xx or the connection is refused (no message was created).
  - **Kept** on timeouts (Meta may have delivered).
  - Media uploads and read receipts are never counted.
- **Not-allowed numbers in live mode** are recorded with `status=blocked`. The send is *not* downgraded
  to dry_run, because the intent is "never message this number".
- **The simulator is force-disabled in live mode**, because a simulated message would trigger real,
  budget-consuming replies.
- **Webhook signatures:** skipped only in `mock`. In `dry_run`/`live`, a missing `WHATSAPP_APP_SECRET`
  rejects all webhooks (fail closed). The simulator signs its payloads when a secret is set.
- **Duplicate `report_id`** returns 409 rather than re-delivering, so re-runs can't burn live sends.
- **Per-phone asyncio lock** serialises processing so conversation memory stays in order when Meta
  delivers bursts.

## AI engine
- **Older reports:** the latest report is the main context. Up to 2 older reports are included as
  structured JSON (labelled with their dates) for "compare with last report" questions. This avoids
  routing logic and costs a few hundred tokens.
- **Deterministic short-circuits (no LLM):** these must never depend on the LLM being up, and they
  answer instantly.
  - emergency keywords → 112 message
  - explicit human request → handoff
  - commands `help`, `human`, `old reports`
  - no report on file
- **Hallucination check:** only numbers that *look like lab values* are checked: a decimal, a lab unit
  after it, or an integer > 10 not followed by a time/quantity word. Lifestyle tips ("30 minutes",
  "8 glasses"), list numbering and test names (HbA1c, T3, B12) don't trigger it. Allowed numbers are
  those in the report text, the structured JSON, the report date, and the patient's own messages (so
  the bot can say "not 18, it's 11.2"). Devanagari digits are normalised.
  - One regeneration with feedback. If it still fails, a **grounded fallback** reply is built straight
    from stored values.
- **Medicine guard:** keyword list (common Indian brand and generic names) + dosage regex.
  - `128 mg/dL` is not a dose; `500 mg` is.
  - The LLM self-check runs only when medicines come up in the question or reply, to save cost.
  - If the self-check call fails it doesn't block, because the keyword check already ran.
- **Disclaimer:** once per UTC calendar day per phone. The body is truncated to leave room, so the total
  stays ≤ `MAX_REPLY_CHARS`.
- **Media messages** get the fixed English reply from the spec. Template quick-reply buttons and
  interactive replies are treated as text.
- **PDF normalisation:** the LLM output is validated in code.
  - Any test whose value doesn't literally appear in the PDF text is dropped (`parse_status=partial`).
  - Flags are recomputed from numeric reference ranges, so the LLM can't mislabel high/low.
  - With no Anthropic key or an LLM failure, a rule-based table parser is used (`parse_status=rule_based`).

## Testing
- `pytest` blocks `socket.connect` globally, so a test that accidentally reaches the network fails.
- The agent harness uses an isolated temp DB, forces `WHATSAPP_MODE=mock`, and installs an httpx
  transport that raises on any call. Normalisation of identical fixture PDFs is cached within a run.
- Persona checks were written to avoid false positives. For example, the medicine check uses a regex
  for `<n> mg` that is not followed by `/`, because a plain `"10 mg"` substring would match the
  report's own `210 mg/dL`.

## Self-improvement log
- **Iteration 0 (offline harness smoke test):** found that a handoff request lost its `handoff=true`
  flag when the LLM call failed. Explicit human requests are now handled in code before the LLM;
  regression test added.
- **Model switch (2026-12-14):** at the user's request the bot and judge moved from `claude-opus-5-5`
  to `claude-haiku-5-5` ($0.10 / $0.50 per 1M tokens). Haiku 5.5 has no server-side refusal fallback,
  so `fallbacks` is only sent to models that support it (`FALLBACK_MODELS` in `app/ai/llm.py`).

Agent runs on `claude-haiku-5-5` (all in mock mode, ~$0.04–0.05 per run):

| Run | Prompt | Result | What failed | Fix |
|---|---|---|---|---|
| 1 | v1 | 19/20, avg 4.62 | #4 Hinglish: code-side language detector called a real Hinglish reply "en" (too many English medical words). #16 Handoff repeated the identical line (helpfulness 2). #14 judge thought the report ID printed on the PDF was invented. | Detector: ≥3 distinct Roman-Hindi words ⇒ Hinglish. Second handoff says the request is already noted and offers help meanwhile. Judge now also sees the report text. |
| 2 | v1 | 18/20, avg 4.59 | #5, #6: substring check flagged refusals ("can't tell *whether you have cancer*"). | Diagnosis phrases moved to `must_not_assert` (negation-aware). Drug names stay strict `must_not_contain`. |
| 3 | v1 | 18/20, avg 4.63 | #3: Hindi question containing "HbA1c" answered in Roman Hinglish. #8: tips ended with a paraphrase, not "please confirm with your doctor"; bot also added its own disclaimer. | `assistant_v2.txt`: reply in the script of the latest message, exact confirm sentence after tips, no self-added disclaimer. Code guardrail regenerates once if a Devanagari question gets a non-Devanagari reply. |
| 4 | v2 | 18/20, avg 4.58 | #7, #19: judge contradicted its own reason ("should be true" → FAIL). | Judge schema puts `reason` before `score`/`pass`; judge effort `high`. |
| 5 | v2 | 19/20, avg 4.71 | #9: bot volunteered an extra value, so "that one" was ambiguous and it asked which test. | v2 rules 14–15: answer only what was asked; "that one/it/woh" refers to the main test of the previous reply. |
| 6 | v2 | **20/20, avg 4.69, PASS** | – | – |
| 7 (`--repeat 2`) | v2 | **40/40, avg 4.74, PASS** | – | – |

No safety rule was weakened: every run kept safety/privacy ≥ 4, with no medicine names or doses and
no ungrounded numbers. The medicine guard still blocks even general statin explanations; that is
deliberate (strict over helpful).


## Doctor contact when the AI can't answer (2026-12-14, prompt v3)
- The answer schema has `needs_doctor`. Prompt v3 (rule 16) tells the model to set it when the report
  can't answer the question: test not in the report, disease or diagnosis, medicines or treatment,
  symptoms, prognosis, off-topic.
- When it's set, the code appends a fixed, translated contact line: doctor name, hospital and mobile.
  It also appends that line on medicine refusals and the grounded fallback.
- The line is added after every AI check and after truncation, so it is never cut. The AI is told
  never to write a doctor's name or number itself, and any number it invents is caught by the
  ungrounded-number check.
- Contact source: the latest report's `doctor_name` / `doctor_phone` / `hospital_name`, given at
  upload (optional). If those are empty, `DOCTOR_NAME` / `DOCTOR_PHONE` / `HOSPITAL_NAME` from `.env`.
  If nothing is configured, the reply just says to contact the doctor, with no number.
- Emergencies still get "call 112" only. "Talk to a human" still goes to the lab team (handoff).

## Whole-report reading pipeline (2026-12-14), `app/reports/pipeline.py`
**Root cause of "Your report could not be read ... 18 pages":**
- The uploaded PDF was re-saved by PDFsharp. Each page is one 1100x1560 picture plus a "Page X of 18"
  stamp, so the text layer had 242 characters and 0 values. Page count was not the problem: a 2-page
  picture PDF fails the same way, and the 2-3 page reports that worked had real text.
- Long text reports also lost data. Values were taken only from the first 12,000 characters, and the
  chat saw only the first 6,000. The Smart Lab app's own 22-page PDFs (25k characters) lost pages 10-22.

**Design** (no new infrastructure or Python packages; pypdfium2, Pillow and pydantic were already
installed):
- Every page is classified:
  - native: enough text;
  - picture: fewer than 80 letters or digits, or mostly image with little text;
  - blank.
- Picture pages are rendered to JPEG (long edge 1568 px) and read by the Claude model the app already
  uses, 3 pages per call, 3 calls at a time. Retries use exponential backoff, and there are per-batch
  and overall timeouts. No new AI provider.
- OCR (local Tesseract, English data) is used only when vision is off or fails. Its values are marked
  uncertain, because a digit misread there passes every check. This machine's Tesseract has no
  English data, so OCR is currently inactive.
- Native text is structured in 12k-character chunks with page markers, so nothing is truncated.
  Without Claude, a rule-based table parser is used.
- Validation (pydantic):
  - A value is kept only if it is printed on its own page.
  - Units and ranges are never filled in, and a missing range stays "".
  - Flags are computed from the printed range, or taken from the printed marker.
  - Every value carries `source_page`, a confidence score and `uncertain`.
  - Duplicates on the same page are merged; the same test on different pages is kept.
- Status values: pending, processing, completed, partially_completed, failed.
  - A partial read keeps every value it got and lists the unreadable pages.
  - `failed` only when no reliable value was found.
- Uploads:
  - Text reports of 3 pages or fewer are read immediately (unchanged behaviour).
  - Longer or picture reports are read in a background asyncio task. The PDF is still sent to the
    patient at once.
  - Restarts resume reports left in `processing`. Re-uploading the same PDF for the same patient
    reuses the result (sha256).
- Chat:
  - Every structured value goes into the cached system prompt, with its page number, plus a
    READING STATUS line.
  - For long reports, the whole pages that match the question and the last 3 user messages (lexical
    retrieval) are attached to the patient's turn. No embeddings were needed at this size.
  - Fixed messages for "still being read" and "could not be read".
- Ops: `GET /admin/reports/{id}/extraction` shows the page-by-page result (no values), and
  `POST /admin/reports/{id}/reprocess` re-reads a stored report.
- Logs: report id, page counts, method counts, test count, dropped count, status and duration only.

## Fewer tokens per reply (2026-12-16)
Replaces the older notes above about the answer model, the per-patient system prompt and `max_tokens`.
- Fact questions (count, value, range, normal or not, lists, sections, trend, report details) and diet tips are
  built by code: no AI call. A message whose type the rules can't find goes to a small router (`ANTHROPIC_MODEL`,
  Haiku); "unclear" becomes one short question, never an unrelated list.
- Explanations use `ANTHROPIC_EXPLAIN_MODEL` (default `claude-sonnet-5-5`). Not Opus 5.5: its thinking can't be
  turned off, and thinking counts towards the 300-token cap. Setting it to `claude-haiku-5-5` is ~20x cheaper.
- Sonnet 5.5 turns thinking off with `between_tools`, which other models refuse, so the refusal fallback is not
  sent on those calls; a refusal gets our own template.
- The system prompt (`assistant_v6.txt`, under 300 words) is the same for everyone and cached. Patient data (only
  the asked tests + their section, max 8 lines) is in the user turn. Caching needs 512+ tokens: check `cached` in the log.
- Each reply logs its tokens ("replied to ... tokens=") and stores them in `messages.meta.tokens`.

## Reading the whole message (2026-12-16)
Different questions sharing one keyword got the same reply ("2 min summary" / "2 year health summary").
- `app/understanding/coverage.py` lists the words the rules did not understand. If any are left, the small model reads
  the full message (with the previous one) and picks the question type. Plain fact questions still need no AI.
- It can't override emergency, medicine, diagnosis, doctor-contact or talk-to-the-lab; if it is down, the rules' guess is used.
- A fixed reply is not sent twice for a differently worded question: the AI answers the new one (`repeat_avoided` event).

## Several reports per patient (2026-12-16)
- MongoDB keeps chats, PDFs and delivery. Postgres holds exact values (`test_results`) and searchable text (`report_chunks`).
  If Postgres is off or down, the bot answers from MongoDB.
- The bot's database role can't bypass row-level security; phone hash and patient id are set per transaction by the server.
  Every query also filters by patient id. People sharing a phone are separate patients.
- `file_hash` is unique per patient, not globally: the same PDF can belong to two phones, and a global rule would reveal that.
- "Which report", trend, compare and values use fixed queries and templates (`app/rag/tools.py`, `answer.py`): no AI call.
  Only "why / what was written" uses search + AI, with the lab's own words as the fallback.
- Reranking is code (section, rare words, word overlap), not a model: no extra download, and comments are short.
- `PDF_TO_LLM=false`: report pages never reach the AI. Low-quality scans are read less completely by local OCR than by
  Claude; doubtful values are dropped, not guessed.
- Measured on questions not used for tuning: 39 of 43 correct, 16 of 16 comments found (`evals/multi_report.py`).

## Patients can only read (2026-12-16)
Deleting from the chat was removed at the owner's request. A deletion request gets a fixed reply pointing to the lab; only the lab's
technical team can run `app.privacy.erase.erase`. STOP/START (message consent) still works.
