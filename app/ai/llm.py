"""Thin async wrapper around the Anthropic (Claude) Messages API.

- JSON replies via structured outputs (`output_config.format` + a JSON schema per call)
- `output_config.effort` per call (default ANTHROPIC_EFFORT)
- server-side refusal fallback where the model supports it (not Haiku 5.5)
- retries: the SDK retries 429/5xx/timeouts itself (max_retries=2, exponential backoff)
- token usage written to the `ai_usage` collection and accumulated in memory (for cost reports)

Callers pass OpenAI-style message lists ({"role": "system"|"user"|"assistant"}); leading
system messages become the `system` parameter.

Swap the implementation in tests with `set_llm(FakeLLM())`.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from contextvars import ContextVar
from typing import Any, Protocol

from app.config import settings

log = logging.getLogger("labbot.llm")

# USD per 1M tokens (input, output) - estimate only, used for cost reports.
PRICING = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that accept the server-side refusal fallback. Haiku 5.5 does not (a refusal there -> LLMError).
FALLBACK_MODELS = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")


def price_for(model: str) -> tuple[float, float]:
    for key in sorted(PRICING, key=len, reverse=True):
        if model.startswith(key):
            return PRICING[key]
    return PRICING["claude-opus-5-5"]


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    pin, pout = price_for(model)
    return prompt_tokens / 1e6 * pin + completion_tokens / 1e6 * pout


class LLMError(RuntimeError):
    pass


class LLMProtocol(Protocol):
    async def chat_json(self, messages: list[dict], *, purpose: str, model: str | None = None,
                        phone: str | None = None, max_tokens: int = 16000, effort: str | None = None,
                        schema: dict | None = None, cache: bool = False, timeout: float | None = None) -> dict: ...


# model -> [billable-equivalent input tokens, output tokens, calls]
USAGE_TOTALS: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])


# tokens used by the reply being prepared now: {"input", "output", "cached", "calls"} (see start_turn)
_TURN: ContextVar[dict[str, int] | None] = ContextVar("turn_tokens", default=None)


def start_turn() -> dict[str, int]:
    """Start counting the tokens of one reply. Calls made in child tasks add to the same dict."""
    t = {"input": 0, "output": 0, "cached": 0, "calls": 0}
    _TURN.set(t)
    return t


def _log_usage(phone: str | None, purpose: str, model: str, pt: int, ct: int, *, raw_in: int | None = None,
               cached: int = 0) -> None:
    """pt = billable-equivalent input (cost); raw_in = every input token, cached or not (the per-reply log)."""
    turn = _TURN.get()
    if turn is not None:
        turn["input"] += pt if raw_in is None else raw_in
        turn["output"] += ct
        turn["cached"] += cached
        turn["calls"] += 1
    USAGE_TOTALS[model][0] += pt
    USAGE_TOTALS[model][1] += ct
    USAGE_TOTALS[model][2] += 1
    try:
        from app import db

        db.insert("ai_usage", {"phone": phone, "purpose": purpose, "model": model,
                                "prompt_tokens": pt, "completion_tokens": ct})
    except Exception:  # pragma: no cover
        log.exception("usage log failed")


def parse_json_loose(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start:end + 1])
        raise


def to_anthropic(messages: list[dict]) -> tuple[str, list[dict]]:
    """Split OpenAI-style messages into (system, messages). The first message must be a user turn."""
    system_parts: list[str] = []
    out: list[dict] = []
    for m in messages:
        if m["role"] == "system" and not out:
            system_parts.append(m["content"])
        elif m["role"] == "system":  # late system text: fold into the next user turn as operator note
            out.append({"role": "user", "content": f"[operator note] {m['content']}"})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    if out and out[0]["role"] != "user":  # truncated history can start with an assistant turn
        out.insert(0, {"role": "user", "content": "(earlier conversation)"})
    if not out:
        out = [{"role": "user", "content": "(no message)"}]
    return "\n\n".join(system_parts), out


THINKING_HEADROOM = 1500


def _thinking_off(model: str, effort: str) -> dict | None:
    """How to turn thinking off for this model; None if it can't be (Opus 5.5, Fable)."""
    if effort in ("xhigh", "max") or model.startswith(("claude-opus-5-5", "claude-fable", "claude-mythos")):
        return None
    return {"type": "between_tools" if model.startswith("claude-sonnet-5-5") else "disabled"}


class AnthropicLLM:
    def __init__(self) -> None:
        self._client = None

    def _get_client(self):
        if not settings.anthropic_api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set")
        if self._client is None:
            import anthropic

            self._client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key,
                                                    timeout=settings.llm_timeout_s, max_retries=2)
        return self._client

    async def chat_json(self, messages: list[dict], *, purpose: str, model: str | None = None,
                        phone: str | None = None, max_tokens: int = 16000, effort: str | None = None,
                        schema: dict | None = None, cache: bool = False, timeout: float | None = None) -> dict:
        import anthropic

        model = model or settings.llm_model
        client = self._get_client()
        system, msgs = to_anthropic(messages)
        output_config: dict[str, Any] = {"effort": effort or settings.llm_effort}
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        kwargs: dict[str, Any] = dict(model=model, max_tokens=max_tokens, messages=msgs,
                                      output_config=output_config)
        if max_tokens <= 1000:  # thinking counts towards max_tokens: a small cap would cut the reply off
            off = _thinking_off(model, output_config["effort"])
            if off:
                kwargs["thinking"] = off
            else:
                kwargs["max_tokens"] = max_tokens + THINKING_HEADROOM
        # "between_tools" is refused by the models a fallback would switch to: a refusal then uses our own template
        if model in FALLBACK_MODELS and kwargs.get("thinking", {}).get("type") != "between_tools":
            kwargs.update(betas=[FALLBACK_BETA], fallbacks="default")
        if system:
            # cached: the same system prompt for every patient; the patient's data is in the user turn
            kwargs["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}] \
                if cache else system
        if timeout:
            kwargs["timeout"] = timeout

        try:
            resp = await client.beta.messages.create(**kwargs)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
            raise LLMError(f"auth: {e.message[:200]}") from e
        except anthropic.NotFoundError as e:
            raise LLMError(f"model or endpoint not found: {e.message[:200]}") from e
        except anthropic.BadRequestError as e:
            raise LLMError(f"bad request: {e.message[:300]}") from e
        except anthropic.RateLimitError as e:
            raise LLMError("rate limited after retries") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"API error {e.status_code}: {e.message[:200]}") from e
        except anthropic.APIConnectionError as e:  # includes APITimeoutError
            raise LLMError(f"connection/timeout: {type(e).__name__}") from e

        u = resp.usage
        cache_w = getattr(u, "cache_creation_input_tokens", 0) or 0
        cache_r = getattr(u, "cache_read_input_tokens", 0) or 0
        billable_in = int((u.input_tokens or 0) + 1.25 * cache_w + 0.1 * cache_r)
        _log_usage(phone, purpose, model, billable_in, u.output_tokens or 0,
                   raw_in=(u.input_tokens or 0) + cache_w + cache_r, cached=cache_r)

        if resp.stop_reason == "refusal":
            raise LLMError("model declined the request (refusal)")
        if resp.stop_reason == "max_tokens":
            raise LLMError("reply cut off at max_tokens")
        text = "".join(b.text for b in resp.content if b.type == "text")
        try:
            data = parse_json_loose(text)
        except (json.JSONDecodeError, ValueError) as e:
            raise LLMError(f"invalid JSON from model: {text[:120]!r}") from e
        if not isinstance(data, dict):
            raise LLMError("model returned non-object JSON")
        return data


_llm: LLMProtocol = AnthropicLLM()


class BreakerLLM:
    """Wraps any LLM: fails fast (LLMError) while the provider is down, so replies fall back to
    templates built from the report instead of waiting on timeouts."""

    def __init__(self, inner: LLMProtocol) -> None:
        from app.infra.breaker import CircuitBreaker
        self.inner = inner
        self.breaker = CircuitBreaker(failures=4, cooldown_s=30)

    async def chat_json(self, messages: list[dict], **kw: Any) -> dict:
        if self.breaker.is_open:
            raise LLMError("circuit open: AI temporarily unavailable")
        try:
            out = await self.inner.chat_json(messages, **kw)
        except LLMError as e:
            if not str(e).startswith(("bad request", "invalid JSON", "model declined", "reply cut off")):
                self.breaker.failure()  # outages / timeouts / rate limits, not content problems
            raise
        self.breaker.success()
        return out


_wrapped: BreakerLLM | None = None


def get_llm() -> LLMProtocol:
    global _wrapped
    if _wrapped is None or _wrapped.inner is not _llm:
        _wrapped = BreakerLLM(_llm)
    return _wrapped


def set_llm(impl: LLMProtocol) -> None:
    global _llm
    _llm = impl
