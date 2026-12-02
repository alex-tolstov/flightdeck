"""Approximate token cost estimation for local transcript usage.

When a user runs on a subscription (Claude Code, Antigravity) or uses a provider
without a direct token-billing API (Google AI Studio), local transcripts have
exact token counts but no USD figure. This table provides defensive approximate
estimates (USD per 1M tokens: input, output, cache_read, cache_write).
"""

from __future__ import annotations

from flightdeck.models import ModelUse

# (prefix_lower, input_per_1m, output_per_1m, cache_read_per_1m, cache_write_per_1m)
_RATES: tuple[tuple[str, float, float, float, float], ...] = (
    # Anthropic Claude
    ("claude-opus", 15.0, 75.0, 1.5, 18.75),
    ("claude-sonnet", 3.0, 15.0, 0.3, 3.75),
    ("claude-fable", 3.0, 15.0, 0.3, 3.75),
    ("claude-haiku", 0.8, 4.0, 0.08, 1.0),
    # Google Gemini 4 & 2.5/3.x
    ("gemini-4-carbon", 4.0, 20.0, 0.4, 4.0),
    ("gemini-4-neon", 3.0, 15.0, 0.3, 3.0),
    ("gemini-4-argon", 4.0, 20.0, 0.4, 4.0),
    ("gemini-4-hydrogen", 1.5, 7.5, 0.15, 1.5),
    ("gemini-2.5-pro", 1.25, 10.0, 0.31, 1.25),
    ("gemini-2.5-flash", 0.15, 0.6, 0.04, 0.15),
    ("gemini", 1.5, 7.5, 0.15, 1.5),
    # OpenAI / Codex
    ("gpt-5", 2.5, 10.0, 0.25, 2.5),
    ("gpt-4o", 2.5, 10.0, 1.25, 2.5),
    ("o3", 2.0, 8.0, 0.5, 2.0),
    ("o4", 1.1, 4.4, 0.28, 1.1),
    ("codex", 1.5, 6.0, 0.375, 1.5),
    # Moonshot / Kimi
    ("kimi", 0.6, 2.5, 0.15, 0.6),
    ("moonshot", 0.6, 2.5, 0.15, 0.6),
)


def estimate_tokens_cost_usd(
    model: str | None,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float | None:
    if not model:
        return None
    lowered = model.lower()
    for prefix, r_in, r_out, r_cr, r_cw in _RATES:
        if lowered.startswith(prefix):
            total = (
                input_tokens * r_in
                + output_tokens * r_out
                + cache_read_tokens * r_cr
                + cache_write_tokens * r_cw
            ) / 1_000_000.0
            return round(total, 4)
    return None


def estimate_models_cost_usd(models: list[ModelUse]) -> float | None:
    total = 0.0
    matched = False
    for m in models:
        est = estimate_tokens_cost_usd(
            m.model,
            input_tokens=m.input_tokens,
            output_tokens=m.output_tokens,
            cache_read_tokens=m.cache_read_tokens,
            cache_write_tokens=m.cache_write_tokens,
        )
        if est is not None:
            total += est
            matched = True
    return round(total, 2) if matched else None
