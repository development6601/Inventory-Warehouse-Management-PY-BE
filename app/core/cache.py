"""Redis cache helper for read-heavy API responses (F3).

If REDIS_URL is unset, caching stays disabled for the process (no reconnect
attempts). If Redis is unreachable or a command fails, helpers no-op / miss
and retry connecting after a short cooldown so the API still serves Postgres.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any
from uuid import UUID

from app.core.config import settings

logger = logging.getLogger(__name__)

_client = None
# True only when REDIS_URL is empty — never retry connecting.
_redis_disabled = False
# Monotonic timestamp of last connect/command failure; None when healthy.
_last_failure_at: float | None = None
_RETRY_COOLDOWN_SECONDS = 30.0

# Key prefixes / TTLs (seconds)
PREFIX_STORE_WAREHOUSES = "store:warehouses:v1"
PREFIX_STORE_CATALOG = "store:catalog:v1"
PREFIX_UNITS = "meta:units:v1"
PREFIX_REPORT_SUMMARY = "reports:summary:v1"

TTL_STORE_WAREHOUSES = 60
TTL_STORE_CATALOG = 60
TTL_UNITS = 300
TTL_REPORT_SUMMARY = 60


def _mark_redis_failure(exc: BaseException) -> None:
    """Drop the client and start the reconnect cooldown. Never raises."""
    global _client, _last_failure_at
    _client = None
    _last_failure_at = time.monotonic()
    # print so Render Live Tail always shows temporary Redis failures.
    print(
        f"Redis unavailable ({exc}); caching paused for "
        f"{int(_RETRY_COOLDOWN_SECONDS)} seconds.",
        flush=True,
    )
    logger.warning(
        "Redis unavailable (%s); caching paused for %s seconds.",
        exc,
        int(_RETRY_COOLDOWN_SECONDS),
    )


def _get_client():
    """Lazy Redis client; None when disabled, cooling down, or connect failed."""
    global _client, _redis_disabled, _last_failure_at
    if _redis_disabled:
        return None
    if _client is not None:
        return _client

    url = (settings.redis_url or "").strip()
    if not url:
        _redis_disabled = True
        return None

    if _last_failure_at is not None:
        elapsed = time.monotonic() - _last_failure_at
        if elapsed < _RETRY_COOLDOWN_SECONDS:
            return None

    try:
        import redis

        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
        )
        client.ping()
        # print (not logger.info): uvicorn access logs hide app INFO on Render.
        print("Redis connection successful.", flush=True)
        _client = client
        _last_failure_at = None
        return _client
    except Exception as exc:  # noqa: BLE001 — degrade gracefully
        _mark_redis_failure(exc)
        return None


def cache_get(key: str) -> Any | None:
    """Return deserialized JSON value, or None on miss / error."""
    client = _get_client()
    if client is None:
        return None
    try:
        raw = client.get(key)
        if raw is None:
            # Temporary Render proof (print shows in Live Tail; logger.info does not).
            print(f"CACHE MISS: {key}", flush=True)
            return None
        print(f"CACHE HIT: {key}", flush=True)
        return json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache_get failed for %s: %s", key, exc)
        _mark_redis_failure(exc)
        return None


def cache_set(key: str, value: Any, ttl_seconds: int) -> None:
    """Store JSON-serializable value with TTL. No-op if Redis down."""
    client = _get_client()
    if client is None:
        return
    try:
        payload = json.dumps(value, default=str)
        ttl = max(int(ttl_seconds), 1)
        client.setex(key, ttl, payload)
        print(f"CACHE SET: {key} (TTL: {ttl} seconds)", flush=True)
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache_set failed for %s: %s", key, exc)
        _mark_redis_failure(exc)


def cache_delete(key: str) -> None:
    client = _get_client()
    if client is None:
        return
    try:
        client.delete(key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache_delete failed for %s: %s", key, exc)
        _mark_redis_failure(exc)


def cache_delete_prefix(prefix: str) -> None:
    """Delete all keys starting with prefix (SCAN + DELETE)."""
    client = _get_client()
    if client is None:
        return
    pattern = f"{prefix}*"
    try:
        cursor = 0
        while True:
            cursor, keys = client.scan(cursor=cursor, match=pattern, count=200)
            if keys:
                client.delete(*keys)
            if cursor == 0:
                break
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache_delete_prefix failed for %s: %s", prefix, exc)
        _mark_redis_failure(exc)


# --- Key builders ---


def key_store_warehouses() -> str:
    return PREFIX_STORE_WAREHOUSES


def key_store_catalog(
    warehouse_id: UUID,
    *,
    page: int,
    page_size: int,
    q: str | None,
    category_id: UUID | None,
) -> str:
    q_part = (q or "").strip().lower()
    c_part = str(category_id) if category_id else ""
    return (
        f"{PREFIX_STORE_CATALOG}:{warehouse_id}:"
        f"p{page}:s{page_size}:q{q_part}:c{c_part}"
    )


def key_units() -> str:
    return PREFIX_UNITS


def key_report_summary() -> str:
    return PREFIX_REPORT_SUMMARY


# --- Domain invalidation ---


def invalidate_store_warehouses() -> None:
    cache_delete(key_store_warehouses())


def invalidate_catalog_warehouse(warehouse_id: UUID | str) -> None:
    cache_delete_prefix(f"{PREFIX_STORE_CATALOG}:{warehouse_id}:")


def invalidate_all_catalogs() -> None:
    cache_delete_prefix(f"{PREFIX_STORE_CATALOG}:")


def invalidate_report_summary() -> None:
    cache_delete(key_report_summary())


def invalidate_units() -> None:
    cache_delete(key_units())


def invalidate_after_stock_change(*warehouse_ids: UUID | str | None) -> None:
    """Clear catalogs for affected warehouses + dashboard summary."""
    for wid in warehouse_ids:
        if wid is not None:
            invalidate_catalog_warehouse(wid)
    invalidate_report_summary()


def invalidate_after_product_change() -> None:
    invalidate_all_catalogs()
    invalidate_report_summary()


def invalidate_after_warehouse_change(warehouse_id: UUID | str | None = None) -> None:
    invalidate_store_warehouses()
    invalidate_report_summary()
    if warehouse_id is not None:
        invalidate_catalog_warehouse(warehouse_id)
    else:
        invalidate_all_catalogs()
