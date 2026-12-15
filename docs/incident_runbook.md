# Incident runbook

Where to look first: **/admin** (staff dashboard: Alerts, Deliveries, Quality), the app log, and the
`error_log` / `audit_log` collections. Phone numbers are masked in logs; open the chat from the dashboard.

## 1. A patient says "I didn't get my report"
1. Dashboard → **Deliveries** → find the report.
   - `not sent` + consent `unknown`/`out`: no WhatsApp opt-in on record. Confirm consent with the patient, re-upload
     with the consent box ticked (or the patient sends START), then **Reprocess** is not needed: send from the
     console again.
   - `failed`: read the error. `131026` = number not on WhatsApp / can't receive → give the PDF another way (the
     SMS link goes out automatically if an SMS provider is set up). `132xxx` = template problem → see §2.
   - `sent` for hours, never `delivered`: phone off / no internet. The bot retries once after
     `UNDELIVERED_RETRY_HOURS`, then raises "Report not delivered". Call the patient.
2. Never send the PDF to a different number than the one on the report.

## 2. Template paused or rejected by Meta (alert "Report template could not be sent")
1. WhatsApp Manager → Message templates → `report_ready_v1`: status and quality rating.
2. If `REPORT_FALLBACK_TEMPLATE` is set, patients get that instead and the PDF follows when they write. If not,
   nothing went out: list affected reports in **Deliveries** (status `failed`) and contact those patients.
3. Fix: resubmit as `report_ready_v2` (docs/template_submission.md), change `REPORT_READY_TEMPLATE`, restart.

## 3. Critical value alert / overdue call-back
1. **Alerts** → "Critical value" + "Call back" rows. Call the patient within `CRITICAL_CALLBACK_MINUTES`.
2. Advise them to contact their doctor today (do not diagnose or prescribe on the phone unless you are the doctor).
3. Click **Done** and write what happened ("called 14:05, seeing Dr X today"). This is kept in `audit_log`.
4. Unreachable after 2 tries → inform the referring doctor (details on the report) and note it.

## 4. Emergency alert
The patient already got the emergency message (112 / nearest hospital). Call them now. Close with a note.

## 5. "A patient message got no reply"
1. Open the chat. Answer the patient yourself (this pauses the bot for that chat; **Return to bot** when done).
2. Check `error_log` around that time: AI outage, MongoDB, WhatsApp send failure.
3. If many: §7.

## 6. The bot said something wrong or unsafe
1. **Review** tab → mark it `wrong` / `unsafe` with a note. Message the patient with the correct information.
2. Unsafe (medicine, diagnosis, wrong value, another person's data): take the chat over, escalate to the
   pathologist and the data-protection contact. For another person's data see §8.
3. Add the message to `evals/redteam.yaml` or `evals/build_questions.py`, fix, run `pytest tests/evals`, deploy.

## 7. Claude (AI) down or slow
The bot keeps answering from code (values, ranges, lists, overview); free-form questions get a safe "please ask
the lab / your doctor" with verified contacts. The circuit breaker re-tries automatically. Check
`ai_usage` stopped growing and the Anthropic status page. No action needed unless it lasts > 1 h: then tell staff
to watch the inbox.

## 8. Suspected personal-data breach (DPDP)
1. Contain: rotate `ADMIN_API_KEY`, `LAB_API_KEY`, `LINK_SECRET` (invalidates all report links), WhatsApp token.
2. Find scope in `audit_log` (`staff_viewed_chat`, `staff_opened_pdf`, `pdf_link_opened`) and the web server logs.
3. Inform the data-protection officer; DPDP requires notifying the Data Protection Board and affected people.
4. Write down timeline and actions.

## 9. "Delete my data" requests
Handled by the bot (patient confirms with a button). The lab's own medical record is not deleted by the bot. Requests
by phone/e-mail: use the same function (`app.privacy.erase.erase(phone, actor="staff")`) after verifying identity.

## 10. Rollback
Deploy the previous image/commit. MongoDB changes in phase 3 are additive (new fields, `audit_log`): no migration to
undo. Keep `DATA_ENCRYPTION_KEY` unchanged: PDFs stored while it was set need it to be read.
