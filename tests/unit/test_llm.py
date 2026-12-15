import pytest

from app.ai.llm import AnthropicLLM, LLMError, estimate_cost, to_anthropic


def test_system_messages_become_system_param():
    system, msgs = to_anthropic([{"role": "system", "content": "RULES"},
                                 {"role": "user", "content": "hi"}])
    assert system == "RULES" and msgs == [{"role": "user", "content": "hi"}]


def test_history_starting_with_assistant_gets_user_turn_first():
    _, msgs = to_anthropic([{"role": "system", "content": "S"},
                            {"role": "assistant", "content": "earlier reply"},
                            {"role": "user", "content": "and that one?"}])
    assert msgs[0]["role"] == "user" and msgs[1]["role"] == "assistant"


def test_cost_estimate_uses_claude_prices():
    assert estimate_cost("claude-opus-5-5", 1_000_000, 1_000_000) == pytest.approx(24.0)
    assert estimate_cost("claude-haiku-5-5", 1_000_000, 0) == pytest.approx(0.10)


async def test_missing_key_raises_without_network():
    with pytest.raises(LLMError):
        await AnthropicLLM().chat_json([{"role": "user", "content": "x"}], purpose="t")


def test_fallback_only_for_supported_models():
    from app.ai.llm import FALLBACK_MODELS

    assert "claude-opus-5-5" in FALLBACK_MODELS and "claude-haiku-5-5" not in FALLBACK_MODELS
