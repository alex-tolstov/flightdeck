"""Anthropic organisation usage and cost (platform.claude.com).

Needs an Admin API key (``sk-ant-admin...``); workspace API keys are refused.

* Tokens come from ``GET /v1/organizations/usage_report/messages``. It is the
  legacy endpoint, but its data appears within minutes, which suits a live
  dashboard better than the newer analytics endpoint (refreshed within hours).
* Cost comes from ``GET /v1/organizations/analytics/cost`` (beta): amounts are
  decimal strings in cents.

Both are reported as daily buckets per model.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from flightdeck.connectors.base import Connector, ConnectorError
from flightdeck.models import Balance, IngestBatch, Usage, utcnow

API = "https://api.anthropic.com"
ANALYTICS_BETA = "analytics-usage-cost-2026-08-24"


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _day(value: str) -> datetime:
    ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return ts.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


class AnthropicUsageConnector(Connector):
    """Options:

    ``admin_key``         Admin API key (use ``${ANTHROPIC_ADMIN_KEY}``)
    ``days``              how many days back to keep in sync (default 7, max 31)
    ``monthly_limit_usd`` your own monthly budget; adds a spend-limit gauge
    ``include_cost``      query the cost endpoint too (default true)
    ``anthropic_version`` value of the ``anthropic-version`` header
    ``base_url``          API base URL
    """

    type = "anthropic"
    default_interval = 300.0  # Anthropic asks for at most one poll per minute

    def _headers(self, *, beta: bool = False) -> dict[str, str]:
        key = str(self.require("admin_key")).strip()
        if key.startswith(("sk-ant-usr-", "sk-ant-api")):
            raise ConnectorError(
                "Anthropic Usage & Cost API requires an Admin API key (sk-ant-admin01-...); "
                f"got a standard user/workspace key ({key[:11]}...). "
                "Create an Admin key in platform.claude.com -> Settings -> Admin Keys "
                "(requires an Organization), or disable the anthropic connector."
            )
        headers = {
            "x-api-key": key,
            "anthropic-version": self.option("anthropic_version", "2023-06-01"),
        }
        if beta:
            headers["anthropic-beta"] = ANALYTICS_BETA
        return headers

    async def _get_pages(self, path: str, params: dict[str, Any], *, beta: bool = False
                         ) -> list[dict[str, Any]]:
        base = self.option("base_url", API).rstrip("/")
        rows: list[dict[str, Any]] = []
        page: str | None = None
        for _ in range(50):
            query = dict(params)
            if page:
                query["page"] = page
            resp = await self.http.get(f"{base}{path}", params=query,
                                       headers=self._headers(beta=beta))
            if resp.status_code >= 400:
                raise ConnectorError(f"{path}: HTTP {resp.status_code} {resp.text[:200]}")
            body = resp.json()
            rows.extend(body.get("data") or [])
            if not body.get("has_more"):
                break
            page = body.get("next_page")
        return rows

    async def poll(self) -> IngestBatch:
        now = utcnow()
        days = max(1, min(int(self.option("days", 7)), 31))
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        start = today - timedelta(days=days - 1)
        month_start = today.replace(day=1)

        tokens = await self._get_pages(
            "/v1/organizations/usage_report/messages",
            {"starting_at": _iso(start), "ending_at": _iso(now), "bucket_width": "1d",
             "group_by[]": "model", "limit": 31},
        )
        per_day: dict[tuple[datetime, str], Usage] = {}
        for bucket in tokens:
            day = _day(bucket["starting_at"])
            for r in bucket.get("results") or []:
                model = r.get("model") or "unknown"
                cache = r.get("cache_creation") or {}
                u = per_day.setdefault((day, model), Usage(
                    provider="anthropic", model=model, bucket_start=day, bucket_width="1d",
                    source=self.name))
                u.input_tokens += int(r.get("uncached_input_tokens") or 0)
                u.output_tokens += int(r.get("output_tokens") or 0)
                u.cache_read_tokens += int(r.get("cache_read_input_tokens") or 0)
                u.cache_write_tokens += int(cache.get("ephemeral_1h_input_tokens") or 0) + int(
                    cache.get("ephemeral_5m_input_tokens") or 0)

        batch = IngestBatch()
        if self.option("include_cost", True):
            cost_start = min(start, month_start)
            costs = await self._get_pages(
                "/v1/organizations/analytics/cost",
                {"starting_at": _iso(cost_start), "ending_at": _iso(now),
                 "time_bucket_width": "1d", "group_by[]": "model", "order_by": "time",
                 "limit": 1000},
                beta=True,
            )
            month_total = 0.0
            cost_by_day: dict[tuple[datetime, str], float] = defaultdict(float)
            for row in costs:
                cost = row.get("cost") or {}
                usd = float(cost.get("amount") or 0) / 100.0
                day = _day(row["starting_at"])
                model = (row.get("group") or {}).get("model") or "other"
                cost_by_day[(day, model)] += usd
                if day >= month_start:
                    month_total += usd
            for (day, model), usd in cost_by_day.items():
                if day < start:
                    continue
                u = per_day.setdefault((day, model), Usage(
                    provider="anthropic", model=model, bucket_start=day, bucket_width="1d",
                    source=self.name))
                u.cost_usd = usd
            if limit := self.option("monthly_limit_usd"):
                batch.balances.append(Balance(provider="anthropic", source=self.name,
                                              kind="limit", amount=round(month_total, 2),
                                              limit=float(limit)))
        batch.usage = list(per_day.values())
        return batch
