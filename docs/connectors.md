# Connectors

A connector turns one source into `IngestBatch` objects. There are two ways to
write one.

## 1. A Python class

A sketch of a balance connector (check the provider's API docs for the exact
endpoint and fields):

```python
from flightdeck.connectors import Connector, ConnectorError
from flightdeck.models import Balance, IngestBatch


class OpenRouterConnector(Connector):
    type = "openrouter"          # used as `type:` in config.yaml
    default_interval = 300.0     # seconds between polls

    async def poll(self) -> IngestBatch:
        resp = await self.http.get(
            "https://openrouter.ai/api/v1/credits",
            headers={"Authorization": f"Bearer {self.require('api_key')}"},
        )
        if resp.status_code >= 400:
            raise ConnectorError(f"HTTP {resp.status_code}")
        data = resp.json()["data"]
        remaining = data["total_credits"] - data["total_usage"]
        return IngestBatch(balances=[Balance(provider="openrouter", source=self.name,
                                             amount=remaining)])
```

Register it in your package's `pyproject.toml`:

```toml
[project.entry-points."flightdeck.connectors"]
openrouter = "my_package.openrouter:OpenRouterConnector"
```

Then `pip install` your package next to Flightdeck and add it to `config.yaml`:

```yaml
connectors:
  - type: openrouter
    api_key: ${OPENROUTER_API_KEY}
```

Every key besides `type`, `name`, `enabled` and `interval` reaches the
connector as `self.options`.

* **Pull**: implement `poll()`. Raise `ConnectorError` for failures; the runner
  records them, shows the source as failing and retries with backoff.
* **Push**: implement `router()` to return a FastAPI `APIRouter`. It is mounted
  at `/api/connectors/<name>/` behind the ingest token; call `await
  self.emit(batch)` from your handlers.
* Both at once is fine (the Claude Code connector does it).

Use `self.http`, a shared `httpx.AsyncClient`; tests can inject a mock one.
Name runs `<self.name>:<native id>` so two instances never collide.

## 2. Any process, any language: POST /api/ingest

```bash
curl -X POST http://127.0.0.1:8787/api/ingest \
  -H 'content-type: application/json' \
  -H 'X-Flightdeck-Source: my-exporter' \
  -H "Authorization: Bearer $FLIGHTDECK_INGEST_TOKEN" \
  -d '{
    "runs": [{"id": "codex:42", "source": "codex", "harness": "Codex",
              "state": "working", "message": "Running tests",
              "models": [{"model": "gpt-x", "provider": "openai",
                          "input_tokens": 1200, "output_tokens": 300}]}],
    "events": [{"source": "codex", "kind": "run.note", "text": "Tests started"}],
    "usage": [{"provider": "openai", "model": "gpt-x", "source": "codex",
               "bucket_start": "2026-11-25T10:00:00Z", "bucket_width": "1h",
               "input_tokens": 1200, "output_tokens": 300}]
  }'
```

The schema is in the OpenAPI document at `/docs` (`IngestBatch`). A run patch
for a run the hub has not seen must include `source`.

## Built-in connectors

| type | mode | needs |
|---|---|---|
| `claude_code` | pull + push | read access to `~/.claude/projects`; hooks optional |
| `anthropic` | pull | Admin API key (`sk-ant-admin...`) |
| `moonshot` | pull | API key for the balance; admin key (`billing:read`) for usage |
| `demo` | pull | nothing; fake data |

Notes on the provider APIs:

* **Anthropic**: tokens come from the legacy `usage_report/messages` endpoint,
  which updates within minutes; cost comes from the beta `analytics/cost`
  endpoint, which refreshes within hours. Individual Console accounts must
  create an organization before they can get an Admin key.
* **Moonshot**: the usage endpoint aligns buckets to Asia/Shanghai time. The
  balance is in USD on platform.kimi.ai and in CNY on the China platform.
