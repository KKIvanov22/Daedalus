"""Redis connection lifecycle for volatile, shared security state."""

from functools import lru_cache

from redis import Redis
from redis.exceptions import RedisError

from server.core.config import settings


@lru_cache(maxsize=1)
def get_redis_client() -> Redis:
    return Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
        health_check_interval=30,
    )


def check_redis_connection() -> None:
    try:
        if not get_redis_client().ping():
            raise RuntimeError("Redis ping returned false")
    except RedisError as error:
        raise RuntimeError("Redis is unavailable; configure REDIS_URL and start Redis before the API.") from error


def close_redis_connection() -> None:
    client = get_redis_client()
    client.close()
    get_redis_client.cache_clear()
