from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from flightdeck.api import create_app
from flightdeck.config import ConnectorConfig, Settings

FIXTURES = Path(__file__).parent / "fixtures"


def make_settings(tmp_path: Path, **server) -> Settings:
    settings = Settings()
    settings.server.database_url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
    settings.server.web_dir = None
    for key, value in server.items():
        setattr(settings.server, key, value)
    empty = tmp_path / "projects"
    empty.mkdir(exist_ok=True)
    # A huge interval: tests drive polls themselves.
    settings.connectors = [ConnectorConfig(type="claude_code", interval=3600,
                                           projects_dir=str(empty))]
    return settings


@pytest.fixture
def client(tmp_path: Path):
    with TestClient(create_app(make_settings(tmp_path))) as c:
        yield c
