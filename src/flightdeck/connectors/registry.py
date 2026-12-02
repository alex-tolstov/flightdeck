"""Find connector classes: built-ins plus anything installed under the
``flightdeck.connectors`` entry point group."""

from __future__ import annotations

from importlib.metadata import entry_points

from flightdeck.connectors.base import Connector


def _builtins() -> dict[str, type[Connector]]:
    from flightdeck.connectors.anthropic import AnthropicUsageConnector
    from flightdeck.connectors.antigravity import AntigravityConnector
    from flightdeck.connectors.claude_code import ClaudeCodeConnector
    from flightdeck.connectors.codex import CodexConnector
    from flightdeck.connectors.demo import DemoConnector
    from flightdeck.connectors.gemini_cli import GeminiCLIConnector
    from flightdeck.connectors.moonshot import MoonshotConnector

    classes = [
        AnthropicUsageConnector,
        AntigravityConnector,
        ClaudeCodeConnector,
        CodexConnector,
        DemoConnector,
        GeminiCLIConnector,
        MoonshotConnector,
    ]
    return {cls.type: cls for cls in classes}


def available_connectors() -> dict[str, type[Connector]]:
    found = _builtins()
    for ep in entry_points(group="flightdeck.connectors"):
        if ep.name in found:
            continue
        cls = ep.load()
        if not (isinstance(cls, type) and issubclass(cls, Connector)):
            raise TypeError(f"entry point {ep.name!r} does not point to a Connector subclass")
        found[ep.name] = cls
    return found
