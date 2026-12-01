"""Guess which provider serves a model from its name.

Agent harnesses often route to several providers (Claude Code can talk to any
Anthropic-compatible endpoint, OpenCode to almost anything), so the provider
is inferred from the model id. Unknown names map to ``None``; extend the
table, or set ``model_providers`` in a connector's options.
"""

from __future__ import annotations

_PREFIXES: tuple[tuple[str, str], ...] = (
    ("claude", "anthropic"),
    ("anthropic/", "anthropic"),
    ("kimi", "moonshot"),
    ("moonshot", "moonshot"),
    ("moonshotai/", "moonshot"),
    ("gpt", "openai"),
    ("o1", "openai"),
    ("o3", "openai"),
    ("o4", "openai"),
    ("codex", "openai"),
    ("openai/", "openai"),
    ("gemini", "google"),
    ("google/", "google"),
    ("deepseek", "deepseek"),
    ("qwen", "qwen"),
    ("glm", "zhipu"),
    ("mistral", "mistral"),
    ("devstral", "mistral"),
    ("grok", "xai"),
)


def infer_provider(model: str | None, overrides: dict[str, str] | None = None) -> str | None:
    if not model:
        return None
    if overrides:
        for prefix, provider in overrides.items():
            if model.startswith(prefix):
                return provider
    lowered = model.lower()
    for prefix, provider in _PREFIXES:
        if lowered.startswith(prefix):
            return provider
    return None
