"""CI / pre-deploy check: is the clinical content signed off by the pathologist?

    python -m scripts.check_signoff            # prints warnings, exit 0 (a build warning, not a failure)
    python -m scripts.check_signoff --strict   # exit 1 if not signed off (use for the go-live deploy)
"""
from __future__ import annotations

import sys

from app.safety.signoff import problems


def main() -> int:
    found = problems()
    for p in found:
        print(f"::warning title=Pathologist sign-off::{p}")
    if not found:
        print("clinical content signed off")
    return 1 if found and "--strict" in sys.argv else 0


if __name__ == "__main__":
    raise SystemExit(main())
