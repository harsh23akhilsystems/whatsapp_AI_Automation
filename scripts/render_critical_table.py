"""Writes docs/critical_values_for_pathologist.md from config/critical_values.yaml (run after any change)."""
from __future__ import annotations

import yaml

from app.config import BASE_DIR

SRC = BASE_DIR / "config" / "critical_values.yaml"
OUT = BASE_DIR / "docs" / "critical_values_for_pathologist.md"


def main() -> None:
    data = yaml.safe_load(SRC.read_text(encoding="utf-8"))
    rules = data.get("rules", []) if isinstance(data, dict) else data
    signed = (f"**Signed off by:** {data.get('reviewed_by')} on {data.get('reviewed_on')}"
              if isinstance(data, dict) and data.get("reviewed_by") else "**Signed off by:** _not yet signed off_")
    rows = "\n".join(f"| {r['name']} | {', '.join(r.get('units') or [])} | {r.get('low', '—')} | {r.get('high', '—')} "
                     f"| ☐ agree ☐ change to: ______ |" for r in rules)
    OUT.write_text(f"""# Critical ("panic") values: for the pathologist to review

{signed}

When a report has a value **below Low or above High**, the WhatsApp assistant:
1. tells the patient calmly to contact their doctor **today** (no diagnosis, no medicine advice);
2. alerts lab staff (admin page and, if set up, the team chat) and creates a **call-back task** due within
   `CRITICAL_CALLBACK_MINUTES` (default 60 minutes);
3. writes the event to the audit log.

A limit only applies when the report's unit is one of the listed units, so a value is never compared
against a limit in a different unit. Tests that aren't listed never trigger this protocol.

| Test | Units | Low (critical below) | High (critical above) | Pathologist |
|---|---|---|---|---|
{rows}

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
""", encoding="utf-8")
    print(f"wrote {OUT.relative_to(BASE_DIR)} ({len(rules)} limits)")


if __name__ == "__main__":
    main()
