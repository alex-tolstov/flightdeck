"""Configuration: a YAML file plus environment overrides.

``${VAR}`` and ``${VAR:-default}`` inside the YAML are expanded from the
environment, so secrets never need to live in the file itself.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _parse_dotenv(path: Path) -> dict[str, str]:
    """Parse simple KEY=VALUE lines from a .env file without external deps."""
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        out[key] = val
    return out


def _expand(value: Any, env: dict[str, str]) -> Any:
    if isinstance(value, str):
        return _ENV_PATTERN.sub(lambda m: env.get(m.group(1), m.group(2) or ""), value)
    if isinstance(value, list):
        return [_expand(v, env) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v, env) for k, v in value.items()}
    return value


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8787
    database_url: str = "sqlite+aiosqlite:///./flightdeck.db"
    # When set, POST /api/ingest, /api/report and hook endpoints require
    # "Authorization: Bearer <token>". Always set it when the hub is not on localhost.
    ingest_token: str | None = None
    # Built frontend to serve at "/", if present.
    web_dir: str | None = "web/dist"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    event_retention_days: int = 14
    # Where "today" starts for usage totals, e.g. "Europe/Helsinki".
    timezone: str = "UTC"
    # Additional local root directories allowed when serving registered run artifacts.
    artifact_roots: list[str] = Field(
        default_factory=lambda: [
            "~/.gemini/antigravity-cli/brain",
            "~/.gemini/antigravity/brain",
            "/tmp",
        ]
    )


class ConnectorConfig(BaseModel):
    """One connector instance. Unknown keys are passed to the connector as options."""

    model_config = ConfigDict(extra="allow")

    type: str
    name: str | None = None
    enabled: bool = True
    interval: float | None = None  # seconds between polls, for pull connectors

    @property
    def options(self) -> dict[str, Any]:
        return dict(self.model_extra or {})

    @property
    def instance_name(self) -> str:
        return self.name or self.type


class AlertsConfig(BaseModel):
    usage_limit_ratio: float = 0.8  # caution when a spend limit is 80% used
    low_balance: float | None = None  # caution under this prepaid balance
    stale_run_minutes: int = 30  # a "working" run with no updates turns stale
    quota_warn_pct: float = 20.0  # amber highlight on topbar when remaining < 20%
    quota_critical_pct: float = 10.0  # red highlight + annunciator alert when remaining < 10%


class QuotasConfig(BaseModel):
    default_hidden: list[str] = Field(default_factory=list)
    default_mode: Literal["remaining", "used"] = "remaining"


class Settings(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    connectors: list[ConnectorConfig] = Field(default_factory=list)
    alerts: AlertsConfig = Field(default_factory=AlertsConfig)
    quotas: QuotasConfig = Field(default_factory=QuotasConfig)

    @classmethod
    def load(
        cls, path: str | os.PathLike[str] | None = None, *, load_dotenv: bool = True
    ) -> Settings:
        path = path or os.environ.get("FLIGHTDECK_CONFIG")
        env: dict[str, str] = {}
        if load_dotenv:
            dotenv_candidates = [Path(".env")]
            if path:
                cfg_env = Path(path).resolve().parent / ".env"
                if cfg_env != Path(".env").resolve():
                    dotenv_candidates.append(cfg_env)
            for candidate in dotenv_candidates:
                env.update(_parse_dotenv(candidate))
        # Real process environment variables always take precedence over .env.
        env.update(os.environ)

        data: dict[str, Any] = {}
        if path:
            raw = Path(path).read_text(encoding="utf-8")
            data = _expand(yaml.safe_load(raw) or {}, env)
        settings = cls.model_validate(data)
        if url := env.get("FLIGHTDECK_DATABASE_URL"):
            settings.server.database_url = url
        if token := env.get("FLIGHTDECK_INGEST_TOKEN"):
            settings.server.ingest_token = token
        return settings
