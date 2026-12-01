"""Moonshot AI / Kimi Open Platform: balance and, with an admin key, usage.

* Balance: ``GET /v1/users/me/balance`` with a normal API key. On
  platform.kimi.ai (api.moonshot.ai) amounts are in USD; on the mainland China
  platform (api.moonshot.cn) they are in CNY, so set ``currency``.
* Usage: ``GET /v1/admin/organizations/usage/completions`` with an Admin API
  key (``sk-admin-...``, scope ``billing:read``). Token and request counts per
  model; buckets are aligned to Asia/Shanghai time.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from flightdeck.connectors.base import Connector, ConnectorError
from flightdeck.models import Balance, IngestBatch, Usage, utcnow

API = "https://api.moonshot.ai"


class MoonshotConnector(Connector):
    """Options:

    ``api_key``     key for the balance endpoint (``${MOONSHOT_API_KEY}``)
    ``admin_key``   optional admin key for usage (``${MOONSHOT_ADMIN_KEY}``)
    ``base_url``    ``https://api.moonshot.ai`` (default) or ``https://api.moonshot.cn``
    ``currency``    currency of the balance, ``USD`` (default) or ``CNY``
    ``days``        days of usage to keep in sync (default 7)
    ``granularity`` usage bucket: ``1h`` (default) or ``1d``
    """

    type = "moonshot"
    default_interval = 300.0

    @property
    def base_url(self) -> str:
        return self.option("base_url", API).rstrip("/")

    async def poll(self) -> IngestBatch:
        batch = IngestBatch()
        if self.option("api_key"):
            batch.balances.append(await self._balance())
        if self.option("admin_key"):
            batch.usage = await self._usage()
        if not batch:
            raise ConnectorError(f"connector {self.name!r}: set api_key and/or admin_key")
        return batch

    async def _balance(self) -> Balance:
        resp = await self.http.get(f"{self.base_url}/v1/users/me/balance",
                                   headers={"Authorization": f"Bearer {self.option('api_key')}"})
        if resp.status_code >= 400:
            raise ConnectorError(f"balance: HTTP {resp.status_code} {resp.text[:200]}")
        body = resp.json()
        if body.get("code") not in (0, None) or "data" not in body:
            raise ConnectorError(f"balance: unexpected response {str(body)[:200]}")
        data = body["data"]
        return Balance(provider="moonshot", source=self.name, kind="prepaid",
                       amount=float(data.get("available_balance") or 0),
                       currency=self.option("currency", "USD"))

    async def _usage(self) -> list[Usage]:
        granularity = self.option("granularity", "1h")
        days = int(self.option("days", 7))
        if granularity == "1h":
            days = min(days, 31)
        end = utcnow()
        start = (end - timedelta(days=days)).replace(minute=0, second=0, microsecond=0)
        params: dict[str, Any] = {
            "start": int(start.timestamp() * 1000),
            "end": int(end.timestamp() * 1000),
            "granularity": granularity,
            "limit": 1000,
        }
        headers = {"Authorization": f"Bearer {self.option('admin_key')}"}
        totals: dict[tuple[datetime, str], Usage] = {}
        requests: dict[tuple[datetime, str], int] = defaultdict(int)
        cursor: str | None = None
        for _ in range(50):
            query = dict(params, **({"cursor": cursor} if cursor else {}))
            resp = await self.http.get(
                f"{self.base_url}/v1/admin/organizations/usage/completions",
                params=query, headers=headers)
            if resp.status_code >= 400:
                raise ConnectorError(f"usage: HTTP {resp.status_code} {resp.text[:200]}")
            body = resp.json()
            for row in body.get("data") or []:
                bucket = datetime.fromisoformat(row["bucket_time"].replace("Z", "+00:00"))
                bucket = bucket.astimezone(UTC)
                model = row.get("model_id") or "unknown"
                key = (bucket, model)
                u = totals.setdefault(key, Usage(provider="moonshot", model=model,
                                                 bucket_start=bucket, bucket_width=granularity,
                                                 source=self.name))
                prompt = int(row.get("prompt_tokens") or 0)
                cached = int(row.get("cached_tokens") or 0)
                u.input_tokens += max(prompt - cached, 0)  # prompt_tokens includes cache hits
                u.cache_read_tokens += cached
                u.output_tokens += int(row.get("completion_tokens") or 0)
                u.cache_write_tokens += int(row.get("cache_write_5m_tokens") or 0) + int(
                    row.get("cache_write_1h_tokens") or 0)
                requests[key] += int(row.get("request_count") or 0)
            if not body.get("has_more") or not body.get("next"):
                break
            cursor = body["next"]
        for key, u in totals.items():
            u.requests = requests[key]
        return list(totals.values())
