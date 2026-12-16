"""Application configuration, loaded from environment / .env.

`settings` is a module-level singleton. Tests call `reload_settings()` after
changing environment variables.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

VALID_MODES = ("mock", "dry_run", "live")


def _env(name: str, default: str = "") -> str:
    val = os.getenv(name, default)
    # allow inline comments in .env values like "mock   # mock | dry_run | live"
    if val and " #" in val:
        val = val.split(" #", 1)[0]
    return val.strip()


def _int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    return _env(name, "true" if default else "false").lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    anthropic_api_key: str = ""
    llm_model: str = "claude-haiku-5-5"
    llm_explain_model: str = "claude-sonnet-5-5"   # bigger model: explanations and open questions only
    llm_judge_model: str = "claude-haiku-5-5"
    llm_effort: str = "low"
    llm_timeout_s: float = 90.0

    whatsapp_mode: str = "mock"
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_business_account_id: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_verify_token: str = "my-verify-token"
    whatsapp_api_version: str = "v21.0"
    whatsapp_graph_base: str = "https://graph.facebook.com"
    report_ready_template: str = "report_ready_v1"
    report_template_document: bool = True   # the template has a DOCUMENT header carrying the PDF
    report_fallback_template: str = ""      # approved text-only template used if the main one fails
    whatsapp_app_id: str = ""               # only for scripts/submit_templates.py
    undelivered_retry_hours: float = 6.0    # template not delivered after this -> retry once, then staff
    consent_required: bool = True           # proactive messages only to numbers that opted in
    office_hours: str = "09:00-19:00"
    office_days: str = "Mon-Sat"
    office_tz: str = "Asia/Kolkata"
    stt_provider: str = ""                  # speech-to-text for voice notes; empty = off
    media_vision: bool = False              # read photos of reports with Claude (paid call per photo)
    max_media_mb: float = 10.0
    reply_watchdog_minutes: float = 5.0     # inbound message without an outcome after this -> staff alert
    critical_callback_minutes: int = 60     # critical value -> staff must call the patient back within this
    review_sample_pct: float = 5.0          # share of AI replies put in the review queue at random
    data_encryption_key: str = ""           # Fernet key: stored PDFs encrypted at rest when set
    public_base_url: str = ""               # https://... where /r/<token> report links are served
    link_secret: str = ""                   # HMAC key for signed report links
    link_valid_hours: float = 72.0
    pdf_link_above_mb: float = 15.0         # bigger PDFs go as a signed link instead of a WhatsApp document
    rate_limit_per_min: int = 20            # inbound messages per number per minute (0 = off)
    verify_mode: str = "off"                # off | last4 | dob: identity check before report details
    verify_valid_days: int = 30
    template_language: str = "en"
    template_language_hi: str = "hi"    # language code of the Hindi variant (empty = English only)
    template_params: str = ""           # what fills {{1}},{{2}},..: e.g. "name,tests,date" ("" for hello_world)
    typing_indicator: bool = True
    handoff_pause_hours: float = 12.0   # "Talk to the lab" pauses the bot for this chat
    alert_webhook_url: str = ""         # optional Slack/Teams-style incoming webhook for staff alerts
    lab_timings: str = ""
    lab_address: str = ""
    lab_home_collection: str = ""
    max_message_chars: int = 700
    debounce_ms: int = 1200            # merge a burst of messages from one person into one turn
    max_debounce_ms: int = 2500
    worker_concurrency: int = 32       # turns running at once (across all patients)
    queue_inline: bool = False         # tests: the webhook waits for the turn to finish
    answer_max_tokens: int = 300
    answer_timeout_s: float = 12.0
    template_has_name_param: bool = False

    live_message_budget: int = 5
    live_allowed_numbers: list[str] = field(default_factory=list)

    lab_name: str = "My Smart Lab"
    # report reading (app/reports/pipeline.py)
    database_url: str = ""                  # Postgres (app role). Empty = multi-report search off, MongoDB only
    rag_hash_key: str = ""                  # HMAC key for phone hashes; never change it once reports are stored
    embed_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    embed_dim: int = 384
    embed_cache_dir: str = ""
    rag_min_score: float = 0.45             # cosine below this = "nothing relevant found"
    rag_context_tokens: int = 800           # rows + chunks + last messages sent to the AI
    pdf_to_llm: bool = False                # True: pages go to Claude for reading (better on poor scans)
    tessdata_dir: str = ""                  # Tesseract language files; data/tessdata is used if it exists
    report_vision: bool = True          # Claude reads picture-only pages
    report_ocr: str = "auto"            # auto: use local Tesseract (English) when vision is off/failed; off
    vision_model: str = ""              # "" = same as ANTHROPIC_MODEL
    native_min_chars: int = 80          # fewer letters/digits than this on a page -> treat as picture
    extract_max_pages: int = 60
    vision_max_pages: int = 40
    vision_batch_pages: int = 3
    vision_concurrency: int = 3
    vision_max_edge_px: int = 1568
    vision_timeout_s: float = 180.0
    extract_timeout_s: float = 600.0
    extract_retries: int = 2
    extract_chunk_chars: int = 12000
    extract_inline_max_pages: int = 3   # bigger or picture-based reports are read in the background
    severity_mild_pct: float = 35.0     # out of range by <= this % of the limit -> "slightly out" (yellow)
    doctor_name: str = ""
    doctor_phone: str = ""
    hospital_name: str = ""
    hospital_phone: str = ""
    hospital_address: str = ""          # default doctor's hospital address (only with DOCTOR_* set)
    lab_phone: str = ""                 # lab / support contact for report-reading problems
    emergency_number: str = ""          # shown in emergencies only when configured (e.g. 112)
    lab_api_key: str = "change-me"
    admin_api_key: str = "change-me"
    history_turns: int = 4
    max_reply_chars: int = 600
    data_retention_days: int = 30
    report_text_max_chars: int = 6000

    mongodb_uri: str = "mongodb://127.0.0.1:27017"
    mongodb_db: str = "Whatsapp_AI_Automation"
    mongodb_timeout_ms: int = 5000
    prompt_version: str = "v6"
    simulator_enabled: bool = True
    log_level: str = "INFO"

    @property
    def mode(self) -> str:
        return self.whatsapp_mode

    @property
    def llm_enabled(self) -> bool:
        return bool(self.anthropic_api_key)


def load_settings() -> Settings:
    load_dotenv(BASE_DIR / ".env", override=False)
    mode = _env("WHATSAPP_MODE", "mock").lower()
    if mode not in VALID_MODES:
        mode = "mock"
    allowed = [n.strip().lstrip("+") for n in _env("LIVE_ALLOWED_NUMBERS").split(",") if n.strip()]
    return Settings(
        anthropic_api_key=_env("ANTHROPIC_API_KEY"),
        llm_model=_env("ANTHROPIC_MODEL", "claude-haiku-5-5") or "claude-haiku-5-5",
        llm_explain_model=_env("ANTHROPIC_EXPLAIN_MODEL", "claude-sonnet-5-5") or "claude-sonnet-5-5",
        llm_judge_model=_env("ANTHROPIC_JUDGE_MODEL", "claude-haiku-5-5") or "claude-haiku-5-5",
        llm_effort=_env("ANTHROPIC_EFFORT", "low") or "low",
        llm_timeout_s=float(_env("ANTHROPIC_TIMEOUT_S", "90") or 90),
        whatsapp_mode=mode,
        whatsapp_token=_env("WHATSAPP_TOKEN"),
        whatsapp_phone_number_id=_env("WHATSAPP_PHONE_NUMBER_ID"),
        whatsapp_business_account_id=_env("WHATSAPP_BUSINESS_ACCOUNT_ID"),
        whatsapp_app_secret=_env("WHATSAPP_APP_SECRET"),
        whatsapp_verify_token=_env("WHATSAPP_VERIFY_TOKEN", "my-verify-token"),
        whatsapp_api_version=_env("WHATSAPP_API_VERSION", "v21.0"),
        whatsapp_graph_base=_env("WHATSAPP_GRAPH_BASE", "https://graph.facebook.com"),
        report_ready_template=_env("REPORT_READY_TEMPLATE", "report_ready_v1"),
        report_template_document=_bool("REPORT_TEMPLATE_DOCUMENT", _env("REPORT_READY_TEMPLATE", "report_ready_v1") != "hello_world"),
        report_fallback_template=_env("REPORT_FALLBACK_TEMPLATE", ""),
        whatsapp_app_id=_env("WHATSAPP_APP_ID", ""),
        undelivered_retry_hours=float(_env("UNDELIVERED_RETRY_HOURS", "6") or 6),
        consent_required=_bool("CONSENT_REQUIRED", True),
        office_hours=_env("OFFICE_HOURS", "09:00-19:00"),
        office_days=_env("OFFICE_DAYS", "Mon-Sat"),
        office_tz=_env("OFFICE_TZ", "Asia/Kolkata"),
        stt_provider=_env("STT_PROVIDER", "").lower(),
        media_vision=_bool("MEDIA_VISION", False),
        max_media_mb=float(_env("MAX_MEDIA_MB", "10") or 10),
        reply_watchdog_minutes=float(_env("REPLY_WATCHDOG_MINUTES", "5") or 5),
        critical_callback_minutes=int(_env("CRITICAL_CALLBACK_MINUTES", "60") or 60),
        review_sample_pct=float(_env("REVIEW_SAMPLE_PCT", "5") or 5),
        data_encryption_key=_env("DATA_ENCRYPTION_KEY", ""),
        public_base_url=_env("PUBLIC_BASE_URL", ""),
        link_secret=_env("LINK_SECRET", ""),
        link_valid_hours=float(_env("LINK_VALID_HOURS", "72") or 72),
        pdf_link_above_mb=float(_env("PDF_LINK_ABOVE_MB", "15") or 15),
        rate_limit_per_min=int(_env("RATE_LIMIT_PER_MIN", "20") or 20),
        verify_mode=_env("VERIFY_MODE", "off").lower(),
        verify_valid_days=int(_env("VERIFY_VALID_DAYS", "30") or 30),
        template_language=_env("TEMPLATE_LANGUAGE", "en"),
        template_language_hi=_env("TEMPLATE_LANGUAGE_HI", "hi"),
        template_params=_env("TEMPLATE_PARAMS", ""),
        typing_indicator=_env("TYPING_INDICATOR", "true").lower() in ("1", "true", "yes", "on"),
        handoff_pause_hours=float(_env("HANDOFF_PAUSE_HOURS", "12") or 12),
        alert_webhook_url=_env("ALERT_WEBHOOK_URL", ""),
        lab_timings=_env("LAB_TIMINGS", ""),
        lab_address=_env("LAB_ADDRESS", ""),
        lab_home_collection=_env("LAB_HOME_COLLECTION", ""),
        max_message_chars=_int("MAX_MESSAGE_CHARS", 700),
        debounce_ms=_int("DEBOUNCE_MS", 1200),
        max_debounce_ms=_int("MAX_DEBOUNCE_MS", 2500),
        worker_concurrency=_int("WORKER_CONCURRENCY", 32),
        queue_inline=_env("QUEUE_INLINE", "false").lower() in ("1", "true", "yes"),
        answer_max_tokens=_int("ANSWER_MAX_TOKENS", 300),
        answer_timeout_s=float(_env("ANSWER_TIMEOUT_S", "12") or 12),
        template_has_name_param=_bool("TEMPLATE_HAS_NAME_PARAM", False),
        live_message_budget=_int("LIVE_MESSAGE_BUDGET", 5),
        live_allowed_numbers=allowed,
        lab_name=_env("LAB_NAME", "My Smart Lab"),
        database_url=_env("DATABASE_URL", ""),
        rag_hash_key=_env("RAG_HASH_KEY", ""),
        embed_model=_env("EMBED_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"),
        embed_dim=_int("EMBED_DIM", 384),
        embed_cache_dir=_env("EMBED_CACHE_DIR", "") or str(BASE_DIR / "data" / "models"),
        rag_min_score=float(_env("RAG_MIN_SCORE", "0.45")),
        rag_context_tokens=_int("RAG_CONTEXT_TOKENS", 800),
        pdf_to_llm=_bool("PDF_TO_LLM", False),
        tessdata_dir=_env("TESSDATA_DIR", "") or (str(BASE_DIR / "data" / "tessdata")
                                                   if (BASE_DIR / "data" / "tessdata").is_dir() else ""),
        report_vision=_env("REPORT_VISION", "true").lower() in ("1", "true", "yes", "on"),
        report_ocr=_env("REPORT_OCR", "auto").lower(),
        vision_model=_env("REPORT_VISION_MODEL", ""),
        native_min_chars=_int("NATIVE_MIN_CHARS", 80),
        extract_max_pages=_int("EXTRACT_MAX_PAGES", 60),
        vision_max_pages=_int("VISION_MAX_PAGES", 40),
        vision_batch_pages=_int("VISION_BATCH_PAGES", 3),
        vision_concurrency=_int("VISION_CONCURRENCY", 3),
        vision_max_edge_px=_int("VISION_MAX_EDGE_PX", 1568),
        vision_timeout_s=float(_env("VISION_TIMEOUT_S", "180") or 180),
        extract_timeout_s=float(_env("EXTRACT_TIMEOUT_S", "600") or 600),
        extract_retries=_int("EXTRACT_RETRIES", 2),
        extract_chunk_chars=_int("EXTRACT_CHUNK_CHARS", 12000),
        extract_inline_max_pages=_int("EXTRACT_INLINE_MAX_PAGES", 3),
        severity_mild_pct=float(_env("SEVERITY_MILD_PCT", "35") or 35),
        doctor_name=_env("DOCTOR_NAME", ""),
        doctor_phone=_env("DOCTOR_PHONE", ""),
        hospital_name=_env("HOSPITAL_NAME", ""),
        hospital_phone=_env("HOSPITAL_PHONE", ""),
        hospital_address=_env("HOSPITAL_ADDRESS", ""),
        lab_phone=_env("LAB_PHONE", ""),
        emergency_number=_env("EMERGENCY_NUMBER", ""),
        lab_api_key=_env("LAB_API_KEY", "change-me"),
        admin_api_key=_env("ADMIN_API_KEY", "change-me"),
        history_turns=_int("HISTORY_TURNS", 4),
        max_reply_chars=_int("MAX_REPLY_CHARS", 600),
        data_retention_days=_int("DATA_RETENTION_DAYS", 30),
        report_text_max_chars=_int("REPORT_TEXT_MAX_CHARS", 6000),
        mongodb_uri=_env("MONGODB_URI", "mongodb://127.0.0.1:27017"),
        mongodb_db=_env("MONGODB_DB", "Whatsapp_AI_Automation"),
        mongodb_timeout_ms=int(_env("MONGODB_TIMEOUT_MS", "5000")),
        prompt_version=_env("PROMPT_VERSION", "v6"),
        # The simulator triggers real sends in live mode, so it is always off there.
        simulator_enabled=_bool("SIMULATOR_ENABLED", True) and mode != "live",
        log_level=_env("LOG_LEVEL", "INFO"),
    )


settings = load_settings()


def reload_settings() -> Settings:
    """Re-read the environment and update the shared settings object in place."""
    new = load_settings()
    settings.__dict__.update(new.__dict__)
    return settings
