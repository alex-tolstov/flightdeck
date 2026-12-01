from __future__ import annotations

from pathlib import Path

from flightdeck.config import Settings


def test_load_reads_dotenv_and_prefers_process_env(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / ".env").write_text(
        "# comment\n"
        "ANTHROPIC_ADMIN_KEY=sk-ant-admin-from-dotenv\n"
        "export MOONSHOT_API_KEY='sk-moon-quoted'\n"
        "FLIGHTDECK_INGEST_TOKEN=token-from-dotenv\n",
        encoding="utf-8",
    )
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "connectors:\n"
        "  - type: anthropic\n"
        "    admin_key: ${ANTHROPIC_ADMIN_KEY}\n"
        "  - type: moonshot\n"
        "    api_key: ${MOONSHOT_API_KEY}\n",
        encoding="utf-8",
    )

    monkeypatch.delenv("ANTHROPIC_ADMIN_KEY", raising=False)
    monkeypatch.delenv("FLIGHTDECK_INGEST_TOKEN", raising=False)
    monkeypatch.setenv("MOONSHOT_API_KEY", "sk-moon-from-env")

    settings = Settings.load(cfg)
    assert settings.server.ingest_token == "token-from-dotenv"
    assert settings.connectors[0].options["admin_key"] == "sk-ant-admin-from-dotenv"
    assert settings.connectors[1].options["api_key"] == "sk-moon-from-env"
