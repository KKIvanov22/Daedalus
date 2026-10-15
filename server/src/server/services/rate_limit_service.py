"""Reusable, Redis-backed fixed-window rate limiting."""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timezone

from redis import Redis

from server.core.config import settings


@dataclass(frozen=True)
class RateLimitResult:
    remaining: int
    retry_after_seconds: int


class RateLimitExceeded(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds


class RateLimiter:
    """Atomically enforce fixed windows in Redis, safe across API workers."""

    _increment_script = """
        local count = redis.call('INCRBY', KEYS[1], ARGV[2])
        if count == tonumber(ARGV[2]) then redis.call('EXPIREAT', KEYS[1], ARGV[1]) end
        return count
    """

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    def check(self, *, namespace: str, subject: str, limit: int, window_seconds: int, cost: int = 1) -> RateLimitResult:
        if cost < 1:
            raise ValueError("Rate-limit cost must be positive")
        now = datetime.now(timezone.utc)
        epoch = int(now.timestamp())
        window_epoch = epoch - (epoch % window_seconds)
        retry_after = max(1, window_seconds - (epoch % window_seconds))
        bucket_key = f"pcb:rate-limit:{window_epoch}:{self._bucket_key(namespace, subject)}"
        request_count = int(self.redis.eval(self._increment_script, 1, bucket_key, str(window_epoch + window_seconds), str(cost)))
        if request_count > limit:
            raise RateLimitExceeded(retry_after)
        return RateLimitResult(remaining=max(0, limit - request_count), retry_after_seconds=retry_after)

    @staticmethod
    def _bucket_key(namespace: str, subject: str) -> str:
        material = f"{namespace}:{subject}".encode()
        return hmac.new(settings.rate_limit_key_secret.encode(), material, hashlib.sha256).hexdigest()
