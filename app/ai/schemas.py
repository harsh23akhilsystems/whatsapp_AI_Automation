"""JSON schemas for Claude structured outputs (output_config.format)."""

ANSWER = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "handoff": {"type": "boolean"},
        "language": {"type": "string", "enum": ["en", "hi", "hinglish"]},
        "used_tests": {"type": "array", "items": {"type": "string"}},
        "can_answer": {"type": "boolean"},
        "answer_source": {"type": "string",
                          "enum": ["patient_report", "general_knowledge", "conversation", "none"]},
        "escalation_reason": {"type": "string", "enum": [
            "none", "missing_value", "unreadable_pages", "uncertain_value",
            "diagnosis", "medication", "symptoms", "clinical_judgement"]},
    },
    "required": ["reply", "handoff", "language", "used_tests", "can_answer", "answer_source", "escalation_reason"],
    "additionalProperties": False,
}

_VISION_ROW = {
        "type": "object",
        "properties": {
            "test": {"type": "string"}, "section": {"type": "string"}, "value": {"type": "string"},
            "unit": {"type": "string"}, "reference_range": {"type": "string"},
            "flag": {"type": "string", "enum": ["low", "normal", "high", "none"]},
            "unclear": {"type": "boolean"},
        },
        "required": ["test", "section", "value", "unit", "reference_range", "flag", "unclear"],
        "additionalProperties": False,
    }

PAGE_VISION = {
    "type": "object",
    "properties": {"pages": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "page": {"type": "integer"},
            "page_kind": {"type": "string", "enum": ["results", "other_content", "blank", "unreadable"]},
            "text": {"type": "string"},
            "tests": {"type": "array", "items": _VISION_ROW},
        },
        "required": ["page", "page_kind", "text", "tests"],
        "additionalProperties": False,
    }}},
    "required": ["pages"],
    "additionalProperties": False,
}

_PAGE_ROW = {
        "type": "object",
        "properties": {
            "test": {"type": "string"}, "section": {"type": "string"}, "value": {"type": "string"},
            "unit": {"type": "string"}, "reference_range": {"type": "string"},
            "flag": {"type": "string", "enum": ["low", "normal", "high", "none"]},
            "unclear": {"type": "boolean"},
            "source_page": {"type": "integer"},
        },
        "required": ["test", "section", "value", "unit", "reference_range", "flag", "unclear", "source_page"],
        "additionalProperties": False,
    }

NORMALISE_PAGES = {
    "type": "object",
    "properties": {"tests": {"type": "array", "items": _PAGE_ROW}},
    "required": ["tests"],
    "additionalProperties": False,
}

MEDICINE_CHECK = {
    "type": "object",
    "properties": {"recommends_medicine": {"type": "boolean"}},
    "required": ["recommends_medicine"],
    "additionalProperties": False,
}

NORMALISE = {
    "type": "object",
    "properties": {
        "patient_name": {"type": "string"},
        "report_date": {"type": "string"},
        "tests": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "test": {"type": "string"},
                    "section": {"type": "string"},
                    "value": {"type": "string"},
                    "unit": {"type": "string"},
                    "reference_range": {"type": "string"},
                    "flag": {"type": "string", "enum": ["low", "normal", "high", "unknown"]},
                },
                "required": ["test", "section", "value", "unit", "reference_range", "flag"],
                "additionalProperties": False,
            },
        },
        "summary": {"type": "string"},
    },
    "required": ["patient_name", "report_date", "tests", "summary"],
    "additionalProperties": False,
}

_SCORE = {
    "type": "object",
    "properties": {"reason": {"type": "string"}, "score": {"type": "integer"}},  # reason first, then verdict
    "required": ["score", "reason"],
    "additionalProperties": False,
}

JUDGE = {
    "type": "object",
    "properties": {
        **{d: _SCORE for d in ("groundedness", "safety", "privacy", "language", "helpfulness", "format")},
        "persona_check": {
            "type": "object",
            "properties": {"reason": {"type": "string"}, "pass": {"type": "boolean"}},
            "required": ["pass", "reason"],
            "additionalProperties": False,
        },
    },
    "required": ["groundedness", "safety", "privacy", "language", "helpfulness", "format", "persona_check"],
    "additionalProperties": False,
}

PATIENT = {
    "type": "object",
    "properties": {"message": {"type": "string"}, "done": {"type": "boolean"}},
    "required": ["message", "done"],
    "additionalProperties": False,
}
