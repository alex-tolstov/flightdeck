import json
from datetime import timedelta

import httpx
import pytest

from flightdeck.connectors.anthropic import AnthropicUsageConnector
from flightdeck.connectors.base import ConnectorError
from flightdeck.connectors.moonshot import MoonshotConnector
from flightdeck.models import utcnow
from flightdeck.providers import infer_provider


async def _noop(batch):
    return None


def test_infer_provider():
    assert infer_provider("claude-opus-5-5") == "anthropic"
    assert infer_provider("kimi-k2") == "moonshot"
    assert infer_provider("moonshotai/kimi-k2") == "moonshot"
    assert infer_provider("llama-local") is None
    assert infer_provider("llama-local", {"llama": "ollama"}) == "ollama"


async def test_anthropic_usage_and_cost():
    calls = []
    today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = today - timedelta(days=1)
    d1 = yesterday.strftime("%Y-%m-%dT00:00:00Z")
    d2 = today.strftime("%Y-%m-%dT00:00:00Z")
    d3 = (today + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.headers["x-api-key"] == "sk-ant-admin-test"
        if request.url.path.endswith("/usage_report/messages"):
            assert request.url.params["bucket_width"] == "1d"
            page = request.url.params.get("page")
            day = d1 if page is None else d2
            return httpx.Response(200, json={
                "data": [{"starting_at": day, "ending_at": day, "results": [{
                    "model": "claude-opus-5-5", "uncached_input_tokens": 100,
                    "output_tokens": 20, "cache_read_input_tokens": 300,
                    "cache_creation": {"ephemeral_1h_input_tokens": 5,
                                       "ephemeral_5m_input_tokens": 7}}]}],
                "has_more": page is None, "next_page": "p2" if page is None else None})
        assert request.url.path.endswith("/analytics/cost")
        assert request.headers["anthropic-beta"].startswith("analytics-usage-cost")
        return httpx.Response(200, json={"data": [
            {"starting_at": d2, "ending_at": d3,
             "group": {"model": "claude-opus-5-5"},
             "cost": {"currency": "USD", "amount": "1250.000000", "list_amount": "1500"}}],
            "has_more": False})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c = AnthropicUsageConnector("anthropic", {"admin_key": "sk-ant-admin-test",
                                              "monthly_limit_usd": 100}, emit=_noop, http=http)
    batch = await c.poll()
    by_day = {u.bucket_start.date(): u for u in batch.usage}
    assert by_day[yesterday.date()].input_tokens == 100
    assert by_day[yesterday.date()].cache_write_tokens == 12
    assert by_day[today.date()].cost_usd == pytest.approx(12.5)
    limit = batch.balances[0]
    assert (limit.kind, limit.limit) == ("limit", 100.0)
    assert len(calls) == 3  # two usage pages and one cost page


async def test_anthropic_requires_admin_key():
    c = AnthropicUsageConnector("anthropic", {}, emit=_noop,
                                http=httpx.AsyncClient(transport=httpx.MockTransport(
                                    lambda r: httpx.Response(500))))
    with pytest.raises(ConnectorError, match="admin_key"):
        await c.poll()


async def test_anthropic_rejects_non_admin_key_prefix():
    c = AnthropicUsageConnector(
        "anthropic",
        {"admin_key": "sk-ant-usr-example"},
        emit=_noop,
        http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200))),
    )
    with pytest.raises(ConnectorError, match="sk-ant-admin01-"):
        await c.poll()


async def test_moonshot_balance_and_usage():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/users/me/balance":
            assert request.headers["authorization"] == "Bearer sk-user"
            return httpx.Response(200, json={"code": 0, "data": {
                "available_balance": 49.5, "voucher_balance": 46.5, "cash_balance": 3.0},
                "scode": "0x0", "status": True})
        assert request.url.path == "/v1/admin/organizations/usage/completions"
        assert request.headers["authorization"] == "Bearer sk-admin"
        params = request.url.params
        assert params["granularity"] == "1h" and int(params["end"]) > int(params["start"])
        rows = [{"bucket_time": "2026-11-25T08:00:00+08:00", "model_id": "kimi-k2",
                 "project_id": "p", "key": "k", "prompt_tokens": 1000, "completion_tokens": 50,
                 "cached_tokens": 600, "request_count": 4}]
        if "cursor" not in params:
            return httpx.Response(200, json={"data": rows, "has_more": True, "next": "c2"})
        return httpx.Response(200, json={"data": rows, "has_more": False, "next": None})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    c = MoonshotConnector("moonshot", {"api_key": "sk-user", "admin_key": "sk-admin"},
                          emit=_noop, http=http)
    batch = await c.poll()
    assert batch.balances[0].amount == 49.5 and batch.balances[0].currency == "USD"
    [u] = batch.usage  # both pages hit the same bucket and model
    assert (u.input_tokens, u.cache_read_tokens, u.output_tokens) == (800, 1200, 100)
    assert u.requests == 8
    assert u.bucket_start.hour == 0  # 08:00 in Shanghai is midnight UTC


async def test_moonshot_reports_api_errors():
    http = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(401, text=json.dumps({"error": {"message": "bad key"}}))))
    c = MoonshotConnector("moonshot", {"api_key": "x"}, emit=_noop, http=http)
    with pytest.raises(ConnectorError, match="HTTP 401"):
        await c.poll()
