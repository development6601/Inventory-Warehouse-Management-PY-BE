"""Redis cache helper for read-heavy API responses (F3).

If REDIS_URL is unset or Redis is unreachable, all helpers no-op / miss so the
API still serves from Postgres. Local Task-1 verification expects Redis running.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID

from app.core.config import settings

logger = logging.getLogger(__name__)

_client = None
_client_failed = False

# Key prefixes / TTLs (seconds)
PREFIX_STORE_WAREHOUSES = "store:warehouses:v1"
PREFIX_STORE_CATALOG = "store:catalog:v1"
PREFIX_UNITS = "meta:units:v1"
PREFIX_REPORT_SUMMARY = "reports:summary:v1"

TTL_STORE_WAREHOUSES = 60
TTL_STORE_CATALOG = 60
TTL_UNITS = 300
TTL_REPORT_SUMMARY = 60


def _get_client():
    """Lazy Redis client; None when disabled or connection failed."""
    global _client, _client_failed
    if _client_failed:
        return None
    if _client is not None:
        return _client
    url = (settings.redis_url or "").strip()
    if not url:
        _client_failed = True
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
        _client = client
        return _client
    except Exception as exc:  # noqa: BLE001 — degrade gracefully
        logger.warning("Redis unavailable (%s); caching disabled.", exc)
        _client_failed = True
        return None


def cache_get(key: str) -> Any | None:
    """Return deserialized JSON value, or None on miss / error."""
    client = _get_client()
    if client is None:
        return None
    try:
        raw = client.get(key)
        if raw is None:
            return None
        return json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache_get failed for %s: %s", key, exc)
        return None


def cache_set(key: str, value: Any, ttl_seconds: int) -> None:
    """Store JSON-serializable value with TTL. No-op if Redis down."""
    client = _get_client()
    if client is None:
        return
    try:
        payload = json.dumps(value, default=str)
        client.setex(key, max(int(ttl_seconds), 1), payload)
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache_set failed for %s: %s", key, exc)


def cache_delete(key: str) -> None:
    client = _get_client()
    if client is None:
        return
    try:
        client.delete(key)
    except Exception as exc:  # noqa: BLE001
        logger.warning("cache_delete failed for %s: %s", key, exc)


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
