from __future__ import annotations

from app.core import cache as redis_cache
from app.models.constants import UnitCode
from app.schemas.units import UnitItem, UnitListResponse


def list_units() -> UnitListResponse:
    cache_key = redis_cache.key_units()
    cached = redis_cache.cache_get(cache_key)
    if cached is not None:
        return UnitListResponse.model_validate(cached)

    items = [
        UnitItem(
            code=code,
            name=UnitCode.NAMES[code],
            abbreviation=UnitCode.ABBREVIATIONS[code],
            label=UnitCode.LABELS[code],
        )
        for code in UnitCode.ALL
    ]
    response = UnitListResponse(items=items, total=len(items))
    redis_cache.cache_set(
        cache_key,
        response.model_dump(mode="json"),
        redis_cache.TTL_UNITS,
    )
    return response
