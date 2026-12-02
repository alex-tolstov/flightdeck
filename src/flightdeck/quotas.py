"""Pure parsers turning harness statusLine / local cache payloads into QuotaWindow models.

No I/O lives here so every edge case (proto3 zero-omission, epoch seconds vs ms,
fraction vs percentage, Fable/Opus/Sonnet model-scoped buckets) is unit-tested
without touching disk or network.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from flightdeck.models import QuotaWindow, utcnow


def _clamp_pct(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 1)


def _parse_datetime(value: Any) -> datetime | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts <= 0:
            return None
        if ts > 1e12:  # epoch milliseconds
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.isdigit():
            return _parse_datetime(int(raw))
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    return None


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().rstrip("%"))
        except ValueError:
            return None
    return None


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "quota"


# -- Claude Code ------------------------------------------------------------

_CLAUDE_KEY_META: dict[str, tuple[str, str, str, str | None]] = {
    # canonical_key: (id_suffix, label, window, scope)
    "five_hour": ("five_hour", "Claude 5h", "5h", None),
    "5h": ("five_hour", "Claude 5h", "5h", None),
    "session": ("five_hour", "Claude 5h", "5h", None),
    "seven_day": ("seven_day", "Claude Weekly", "7d", None),
    "7d": ("seven_day", "Claude Weekly", "7d", None),
    "weekly": ("seven_day", "Claude Weekly", "7d", None),
    "weekly_all": ("seven_day", "Claude Weekly", "7d", None),
    "seven_day_fable": ("fable", "Claude Fable", "Fable", "fable"),
    "fable": ("fable", "Claude Fable", "Fable", "fable"),
    "weekly_fable": ("fable", "Claude Fable", "Fable", "fable"),
    "seven_day_opus": ("opus", "Claude Opus", "Opus", "opus"),
    "opus": ("opus", "Claude Opus", "Opus", "opus"),
    "seven_day_sonnet": ("sonnet", "Claude Sonnet", "Sonnet", "sonnet"),
    "sonnet": ("sonnet", "Claude Sonnet", "Sonnet", "sonnet"),
    "seven_day_haiku": ("haiku", "Claude Haiku", "Haiku", "haiku"),
}

_CLAUDE_SKIP_KEYS = frozenset(
    {
        "fetchedAtMs",
        "fetchedAt",
        "updatedAt",
        "accountUuid",
        "utilization",
        "limits",
        "extra_usage",
        "spend",
        "seven_day_breakdown",
        "weekly_scoped_shares",
        "pace",
        "indicator",
        "message_limit",
        "usage_scopes",
        "member_dashboard_available",
        "usage_credits_settings_path",
    }
)


def _claude_bucket_meta(raw_key: str) -> tuple[str, str, str, str | None]:
    norm = _slug(raw_key)
    if norm in _CLAUDE_KEY_META:
        return _CLAUDE_KEY_META[norm]
    if "fable" in norm:
        return ("fable", "Claude Fable", "Fable", "fable")
    if "opus" in norm:
        return ("opus", "Claude Opus", "Opus", "opus")
    if "sonnet" in norm:
        return ("sonnet", "Claude Sonnet", "Sonnet", "sonnet")
    if "5h" in norm or "five_hour" in norm:
        return ("five_hour", "Claude 5h", "5h", None)
    if "7d" in norm or "seven_day" in norm or "weekly" in norm:
        return ("seven_day", "Claude Weekly", "7d", None)
    pretty = raw_key.replace("_", " ").replace("-", " ").strip().title()
    return (norm, f"Claude {pretty}", pretty[:10], norm)


def _extract_used_pct(
    entry: Any, *, fraction_when_unit_interval: bool
) -> tuple[float | None, datetime | None]:
    """Extract (used_pct_0_to_100, resets_at) from a Claude rate-limit bucket."""
    if isinstance(entry, (int, float, str)):
        val = _as_float(entry)
        if val is None:
            return None, None
        if fraction_when_unit_interval and 0.0 < val < 1.0:
            val *= 100.0
        return _clamp_pct(val), None

    if not isinstance(entry, dict):
        return None, None

    resets_at = (
        _parse_datetime(entry.get("resets_at"))
        or _parse_datetime(entry.get("resetsAt"))
        or _parse_datetime(entry.get("reset_at"))
        or _parse_datetime(entry.get("resetAt"))
    )

    for pct_key in ("used_percentage", "usedPercentage", "percent"):
        used_pct = _as_float(entry.get(pct_key))
        if used_pct is not None:
            return _clamp_pct(used_pct), resets_at

    rem_pct = _as_float(entry.get("remaining_percentage"))
    if rem_pct is None:
        rem_pct = _as_float(entry.get("remainingPercentage"))
    if rem_pct is not None:
        return _clamp_pct(100.0 - rem_pct), resets_at

    util = _as_float(entry.get("utilization"))
    if util is None:
        util = _as_float(entry.get("usage"))
    if util is not None:
        if 0.0 < util < 1.0:
            util *= 100.0
        return _clamp_pct(util), resets_at

    return None, resets_at


def _limit_item_key(item: dict[str, Any]) -> str | None:
    """Resolve the canonical key for an item inside Claude's ``limits[]`` array."""
    scope = item.get("scope")
    if isinstance(scope, dict):
        model = scope.get("model")
        if isinstance(model, dict):
            name = model.get("display_name") or model.get("displayName") or model.get("id")
            if isinstance(name, str) and name.strip():
                return name.strip()
        elif isinstance(model, str) and model.strip():
            return model.strip()
        surface = scope.get("surface")
        if isinstance(surface, str) and surface.strip():
            return surface.strip()
    elif isinstance(scope, str) and scope.strip():
        return scope.strip()

    for field in ("model", "name", "id", "kind"):
        val = item.get(field)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def parse_claude_statusline_quotas(
    payload: dict[str, Any],
    *,
    source: str = "claude_code",
    now: datetime | None = None,
) -> list[QuotaWindow]:
    """Parse ``rate_limits`` from a Claude Code ``statusLine`` stdin JSON payload."""
    now = now or utcnow()
    rate_limits = payload.get("rate_limits")
    if not isinstance(rate_limits, dict):
        return []

    out: dict[str, QuotaWindow] = {}

    def _add(raw_key: str, entry: Any) -> None:
        used_pct, resets_at = _extract_used_pct(entry, fraction_when_unit_interval=False)
        if used_pct is None:
            return
        id_suffix, label, window, scope = _claude_bucket_meta(raw_key)
        qid = f"{source}:{id_suffix}"
        out[qid] = QuotaWindow(
            id=qid,
            provider="anthropic",
            source=source,
            label=label,
            window=window,
            scope=scope,
            remaining_pct=_clamp_pct(100.0 - used_pct),
            used_pct=used_pct,
            resets_at=resets_at,
            updated_at=now,
        )

    for key, value in rate_limits.items():
        if value is None or key in _CLAUDE_SKIP_KEYS:
            continue
        _add(str(key), value)

    limits = rate_limits.get("limits")
    if isinstance(limits, list):
        for item in limits:
            if isinstance(item, dict):
                key = _limit_item_key(item)
                if key:
                    _add(key, item)

    return list(out.values())


def parse_claude_cached_quotas(
    claude_json: dict[str, Any],
    *,
    source: str = "claude_code",
    now: datetime | None = None,
) -> list[QuotaWindow]:
    """Parse ``cachedUsageUtilization`` from ``~/.claude.json`` defensively.

    Handles map shapes (``utilization: {five_hour: 0.34, seven_day: {utilization: 66}}``)
    and array shapes both at ``cachedUsageUtilization.limits`` and nested under
    ``cachedUsageUtilization.utilization.limits`` (where Claude Code stores model-scoped
    buckets like ``scope.model.display_name == "Fable"`` with ``percent``).
    Never reads or touches OAuth credential fields.
    """
    now = now or utcnow()
    cached = claude_json.get("cachedUsageUtilization")
    if not isinstance(cached, dict):
        return []

    fetched_at = (
        _parse_datetime(cached.get("fetchedAtMs"))
        or _parse_datetime(cached.get("fetchedAt"))
        or _parse_datetime(cached.get("updatedAt"))
        or now
    )

    out: dict[str, QuotaWindow] = {}

    def _add_bucket(raw_key: str, entry: Any, *, fraction_default: bool = True) -> None:
        used_pct, resets_at = _extract_used_pct(
            entry, fraction_when_unit_interval=fraction_default
        )
        if used_pct is None:
            return
        id_suffix, label, window, scope = _claude_bucket_meta(raw_key)
        qid = f"{source}:{id_suffix}"
        out[qid] = QuotaWindow(
            id=qid,
            provider="anthropic",
            source=source,
            label=label,
            window=window,
            scope=scope,
            remaining_pct=_clamp_pct(100.0 - used_pct),
            used_pct=used_pct,
            resets_at=resets_at,
            updated_at=fetched_at,
        )

    def _parse_limits_list(items: Any) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            key = _limit_item_key(item)
            if key:
                _add_bucket(key, item, fraction_default=True)

    util = cached.get("utilization")
    if isinstance(util, dict):
        for k, v in util.items():
            if v is None or k in _CLAUDE_SKIP_KEYS:
                continue
            _add_bucket(str(k), v, fraction_default=True)
        _parse_limits_list(util.get("limits"))

    _parse_limits_list(cached.get("limits"))

    # Some builds place five_hour / seven_day / seven_day_fable directly on cachedUsageUtilization.
    for k, v in cached.items():
        if k in _CLAUDE_SKIP_KEYS or v is None:
            continue
        if isinstance(v, (dict, int, float)):
            _add_bucket(str(k), v, fraction_default=True)

    return list(out.values())


# -- Antigravity CLI --------------------------------------------------------


def _antigravity_bucket_meta(bucket_id: str) -> tuple[str, str, str, str | None]:
    """Return (provider, label, window, scope) for an Antigravity quota bucket id."""
    low = bucket_id.lower()
    if "credit" in low:
        return ("google", "AI Credits", "Credits", "credits")

    if "claude" in low or "anthropic" in low:
        provider = "anthropic"
        prefix = "AGY Claude"
        scope = "antigravity-claude"
    elif "gpt" in low or "openai" in low:
        provider = "openai"
        prefix = "AGY GPT"
        scope = "antigravity-openai"
    else:
        provider = "google"
        prefix = "Gemini"
        scope = None

    if "5h" in low or "five" in low or "hour" in low:
        window = "5h"
        label = f"{prefix} 5h"
    elif "week" in low or "7d" in low:
        window = "7d"
        label = f"{prefix} Weekly"
    elif "day" in low or "24h" in low or "daily" in low:
        window = "24h"
        label = f"{prefix} Daily"
    elif "flash" in low:
        window = "Flash"
        label = f"{prefix} Flash"
        scope = "flash"
    elif "pro" in low:
        window = "Pro"
        label = f"{prefix} Pro"
        scope = "pro"
    else:
        short = re.sub(r"^(gemini|google|claude|anthropic)[-_]?", "", low).strip("-_")
        window = (short or bucket_id)[:10]
        label = f"{prefix} {window}"
    return (provider, label, window, scope)


def parse_antigravity_statusline_quotas(
    payload: dict[str, Any],
    *,
    source: str = "antigravity",
    now: datetime | None = None,
) -> list[QuotaWindow]:
    """Parse ``quota`` buckets from an Antigravity CLI ``statusLine`` stdin JSON payload.

    Handles proto3 zero-omission: when ``remaining_fraction`` is omitted on an active
    bucket that still has ``reset_in_seconds`` or ``reset_time``, it represents 0% left.
    """
    now = now or utcnow()
    quota_map = payload.get("quota")
    if not isinstance(quota_map, dict):
        quota_map = payload.get("quotas")
    out: dict[str, QuotaWindow] = {}

    if isinstance(quota_map, dict):
        for bucket_id, raw in quota_map.items():
            if not isinstance(raw, dict):
                continue
            if raw.get("disabled"):
                continue

            reset_in = _as_float(raw.get("reset_in_seconds"))
            if reset_in is None:
                reset_in = _as_float(raw.get("resetInSeconds"))
            resets_at = _parse_datetime(raw.get("reset_time")) or _parse_datetime(
                raw.get("resetTime")
            )
            if resets_at is None and reset_in is not None and reset_in > 0:
                resets_at = now + timedelta(seconds=reset_in)

            rem_frac = _as_float(raw.get("remaining_fraction"))
            if rem_frac is None:
                rem_frac = _as_float(raw.get("remainingFraction"))
            rem_amount = _as_float(raw.get("remaining_amount"))
            if rem_amount is None:
                rem_amount = _as_float(raw.get("remainingAmount"))
            limit_amount = _as_float(raw.get("limit_amount")) or _as_float(raw.get("total_amount"))

            remaining_pct: float | None = None
            if rem_frac is not None:
                pct = rem_frac * 100.0 if rem_frac <= 1.0 else rem_frac
                remaining_pct = _clamp_pct(pct)
            elif rem_amount is not None and limit_amount and limit_amount > 0:
                remaining_pct = _clamp_pct((rem_amount / limit_amount) * 100.0)
            elif rem_amount is None and (reset_in is not None or resets_at is not None):
                # Proto3 omits zero-valued float fields when a bucket is exhausted.
                remaining_pct = 0.0

            if remaining_pct is None and rem_amount is None:
                continue

            provider, label, window, scope = _antigravity_bucket_meta(str(bucket_id))
            qid = f"{source}:{_slug(str(bucket_id))}"
            out[qid] = QuotaWindow(
                id=qid,
                provider=provider,
                source=source,
                label=label,
                window=window,
                scope=scope,
                remaining_pct=remaining_pct,
                used_pct=_clamp_pct(100.0 - remaining_pct) if remaining_pct is not None else None,
                remaining_amount=rem_amount,
                limit_amount=limit_amount,
                unit="credits" if "credit" in str(bucket_id).lower() else None,
                resets_at=resets_at,
                updated_at=now,
            )

    # Also capture top-level AI credits if emitted outside the quota map.
    credits_val = _as_float(payload.get("ai_credits"))
    if credits_val is None:
        credits_val = _as_float(payload.get("aiCredits"))
    if credits_val is not None:
        qid = f"{source}:credits"
        if qid not in out:
            out[qid] = QuotaWindow(
                id=qid,
                provider="google",
                source=source,
                label="AI Credits",
                window="Credits",
                scope="credits",
                remaining_amount=credits_val,
                unit="credits",
                updated_at=now,
            )

    return list(out.values())
