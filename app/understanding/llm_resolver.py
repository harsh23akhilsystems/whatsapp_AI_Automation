"""Layer 4: ask the model which of THIS report's tests the patient means. Only used when layers 1-3
found nothing for a question that needs a test. Small structured output, short timeout."""
from __future__ import annotations

import json
import logging

from app.ai.llm import LLMError, get_llm
from app.domain.models import Match

log = logging.getLogger("labbot.understanding")

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["tests"],
          "properties": {"tests": {"type": "array", "items": {"type": "string"}}}}


async def resolve(text: str, test_names: list[str], phone: str) -> list[Match]:
    if not test_names:
        return []
    msgs = [{"role": "system", "content": (
        "You map a patient's WhatsApp message to the lab tests it refers to. Choose ONLY from the list. "
        "Return the exact names. Return [] if the message names no test or panel. The message may be in "
        "English, Hindi or Hinglish with typos.\nTESTS: " + json.dumps(test_names, ensure_ascii=False))},
        {"role": "user", "content": text[:500]}]
    try:
        out = await get_llm().chat_json(msgs, purpose="resolve_tests", phone=phone, schema=SCHEMA,
                                        max_tokens=200, timeout=4, effort="low")
    except LLMError as e:
        log.info("LLM test resolver unavailable: %s", e)
        return []
    names = set(test_names)
    return [Match(f"test:{n}", 0.7, "llm") for n in out.get("tests", []) if n in names]
