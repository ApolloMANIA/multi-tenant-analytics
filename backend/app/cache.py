import json
from collections.abc import Callable
from functools import lru_cache
from typing import Any

import redis
from fastapi.encoders import jsonable_encoder

from app.config import get_settings

VERSION_KEY = "analytics:version"
TTL_SECONDS = 300


@lru_cache
def get_client() -> redis.Redis:
    return redis.Redis.from_url(
        get_settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
    )


def cached(scope: str, name: str, load: Callable[[], list[Any]]) -> list[Any]:
    """Return cached rows for a scope (a tenant id, or "platform"). Falls back to the DB without Redis."""
    client = get_client()
    try:
        # The version is read before the query, so rows loaded during a refresh land under the old key.
        key = f"analytics:{client.get(VERSION_KEY) or 0}:{scope}:{name}"
        hit = client.get(key)
        if hit is not None:
            return json.loads(hit)
    except redis.RedisError:
        return load()

    rows = jsonable_encoder(load())
    try:
        client.setex(key, TTL_SECONDS, json.dumps(rows))
    except redis.RedisError:
        pass
    return rows


def invalidate() -> None:
    try:
        get_client().incr(VERSION_KEY)
    except redis.RedisError:
        pass  # entries expire after TTL_SECONDS
