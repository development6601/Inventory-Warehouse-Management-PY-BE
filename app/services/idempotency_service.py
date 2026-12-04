"""Optional Idempotency-Key handling for stock mutation writes.

When the client sends ``Idempotency-Key``:
- first request claims the key, runs the mutation, stores the response
- same key + same body → replay stored response (no second stock change)
- same key + different body → 409 Conflict
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.idempotency_key import IdempotencyKey
from app.models.mixins import utc_now

TTL = timedelta(hours=72)
MIN_KEY_LEN = 8
MAX_KEY_LEN = 128

ROUTE_STOCK_IN = "stock-in"
ROUTE_STOCK_OUT = "stock-out"
ROUTE_ADJUST = "adjust"
ROUTE_TRANSFER = "transfer"


@dataclass(frozen=True)
class IdempotencyReplay:
    status_code: int
    body: dict[str, Any]


@dataclass(frozen=True)
class IdempotencyContext:
    """Claimed key row to finalize after a successful mutation."""

    row_id: UUID
    key: str
    route: str
    request_hash: str


@dataclass(frozen=True)
class IdempotencyBegin:
    """Result of begin(): either replay immediately or a context to finalize."""

    replay: IdempotencyReplay | None = None
    context: IdempotencyContext | None = None


def normalize_key(raw: str | None) -> str | None:
    if raw is None:
        return None
    key = raw.strip()
    if not key:
        return None
    if len(key) < MIN_KEY_LEN or len(key) > MAX_KEY_LEN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Idempotency-Key must be between {MIN_KEY_LEN} and "
                f"{MAX_KEY_LEN} characters."
            ),
        )
    return key


def hash_request(body: dict[str, Any]) -> str:
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _is_expired(row: IdempotencyKey) -> bool:
    created = row.created_at
    if created.tzinfo is None:
        # defensive: treat naive as UTC-comparable via utc_now naive fallback
        return utc_now().replace(tzinfo=None) - created > TTL
    return utc_now() - created > TTL


def _get_row(db: Session, user_id: UUID, key: str) -> IdempotencyKey | None:
    return db.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.user_id == user_id,
            IdempotencyKey.key == key,
        )
    )


def _conflict_different_body() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Idempotency-Key was already used with a different request body.",
    )


def _conflict_in_progress() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Idempotency-Key is already being processed. Retry shortly.",
    )


def _resolve_existing(
    row: IdempotencyKey,
    route: str,
    request_hash: str,
) -> IdempotencyReplay:
    if row.route != route:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Idempotency-Key was already used on a different stock endpoint."
            ),
        )
    if row.request_hash != request_hash:
        raise _conflict_different_body()
    if row.response_status == 0:
        raise _conflict_in_progress()
    return IdempotencyReplay(status_code=row.response_status, body=dict(row.response_body))


def begin(
    db: Session,
    *,
    user_id: UUID,
    key: str | None,
    route: str,
    body: dict[str, Any],
) -> IdempotencyBegin:
    """Claim an idempotency key or return a replay.

    No key → empty begin (caller runs mutation normally).
    """
    normalized = normalize_key(key)
    if normalized is None:
        return IdempotencyBegin()

    request_hash = hash_request(body)
    existing = _get_row(db, user_id, normalized)
    if existing is not None:
        if _is_expired(existing):
            db.delete(existing)
            db.flush()
        else:
            return IdempotencyBegin(replay=_resolve_existing(existing, route, request_hash))

    row = IdempotencyKey(
        user_id=user_id,
        key=normalized,
        route=route,
        request_hash=request_hash,
        response_status=0,
        response_body={},
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        existing = _get_row(db, user_id, normalized)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key conflict. Please retry with a new key.",
            ) from None
        return IdempotencyBegin(replay=_resolve_existing(existing, route, request_hash))

    return IdempotencyBegin(
        context=IdempotencyContext(
            row_id=row.id,
            key=normalized,
            route=route,
            request_hash=request_hash,
        )
    )


def finalize(
    db: Session,
    context: IdempotencyContext | None,
    *,
    status_code: int,
    response_body: dict[str, Any],
) -> None:
    """Attach the successful response to the claimed key (same transaction)."""
    if context is None:
        return
    row = db.get(IdempotencyKey, context.row_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Idempotency claim was lost before finalize.",
        )
    row.response_status = status_code
    row.response_body = response_body
    db.add(row)
