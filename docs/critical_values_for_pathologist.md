# Critical ("panic") values: for the pathologist to review

**Signed off by:** _not yet signed off_

When a report has a value **below Low or above High**, the WhatsApp assistant:
1. tells the patient calmly to contact their doctor **today** (no diagnosis, no medicine advice);
2. alerts lab staff (admin page and, if set up, the team chat) and creates a **call-back task** due within
   `CRITICAL_CALLBACK_MINUTES` (default 60 minutes);
3. writes the event to the audit log.

A limit only applies when the report's unit is one of the listed units, so a value is never compared
against a limit in a different unit. Tests that aren't listed never trigger this protocol.

| Test | Units | Low (critical below) | High (critical above) | Pathologist |
|---|---|---|---|---|
| Potassium | mmol/l, meq/l | 2.8 | 6.2 | ☐ agree ☐ change to: ______ |
| Sodium | mmol/l, meq/l | 120 | 160 | ☐ agree ☐ change to: ______ |
| Hemoglobin | g/dl | 7.0 | 20.0 | ☐ agree ☐ change to: ______ |
| Glucose | mg/dl | 50 | 400 | ☐ agree ☐ change to: ______ |
| Platelet count | /cumm, /ul, /µl, cells/cumm, /mm3 | 50000 | 1000000 | ☐ agree ☐ change to: ______ |
| Platelet count (thousands) | 10^3/ul, 10^3/µl, x10^3/ul, thou/ul, 10³/µl | 50 | 1000 | ☐ agree ☐ change to: ______ |

**Please also tell us:** any test that should be added (e.g. calcium, INR, troponin, bilirubin in newborns),
and any limits that differ for children.

## How to sign off
Edit `config/critical_values.yaml` (and the same two lines at the top of `app/knowledge/tests_kb.yaml`
after reviewing the patient explanations):
```yaml
reviewed_by: "Dr. <name>, <qualification>"
reviewed_on: "YYYY-MM-DD"
```
Then run `python -m scripts.render_critical_table` to refresh this page. Until both files are signed,
the bot logs a warning at every start and CI shows a "Pathologist sign-off" warning.
Re-review is due 12 months after `reviewed_on`.
