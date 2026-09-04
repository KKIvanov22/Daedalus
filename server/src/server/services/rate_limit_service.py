"""Reusable, database-backed fixed-window rate limiting."""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import case, delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from server.core.config import settings
from server.models import RateLimitBucket


@dataclass(frozen=True)
class RateLimitResult:
    remaining: int
    retry_after_seconds: int


class RateLimitExceeded(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = retry_after_seconds


class RateLimiter:
    """Atomically enforce limits in PostgreSQL, safe across API workers."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def check(self, *, namespace: str, subject: str, limit: int, window_seconds: int) -> RateLimitResult:
        now = datetime.now(timezone.utc)
        epoch = int(now.timestamp())
        window_epoch = epoch - (epoch % window_seconds)
        window_start = datetime.fromtimestamp(window_epoch, timezone.utc)
        retry_after = max(1, window_seconds - (epoch % window_seconds))
        bucket_key = self._bucket_key(namespace, subject)

        count = RateLimitBucket.request_count
        started = RateLimitBucket.window_started_at
        statement = (
            insert(RateLimitBucket)
            .values(bucket_key=bucket_key, window_started_at=window_start, request_count=1)
            .on_conflict_do_update(
                index_elements=[RateLimitBucket.bucket_key],
                set_={
                    "window_started_at": case((started < window_start, window_start), else_=started),
                    "request_count": case((started < window_start, 1), else_=count + 1),
                },
                where=(started < window_start) | (count < limit),
            )
            .returning(RateLimitBucket.request_count)
        )
        request_count = self.db.execute(statement).scalar_one_or_none()
        if request_count is None:
            self.db.rollback()
            raise RateLimitExceeded(retry_after)
        self.db.commit()
        return RateLimitResult(remaining=max(0, limit - request_count), retry_after_seconds=retry_after)

    def purge_before(self, cutoff: datetime) -> int:
        """Remove expired bucket state from a scheduled maintenance job."""
        result = self.db.execute(delete(RateLimitBucket).where(RateLimitBucket.window_started_at < cutoff))
        self.db.commit()
        return result.rowcount

    @staticmethod
    def _bucket_key(namespace: str, subject: str) -> str:
        material = f"{namespace}:{subject}".encode()
        return hmac.new(settings.rate_limit_key_secret.encode(), material, hashlib.sha256).hexdigest()
