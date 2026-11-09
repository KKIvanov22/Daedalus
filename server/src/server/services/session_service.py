"""Opaque, rotating refresh sessions stored only as keyed token digests."""

import hashlib
import hmac
import secrets
import uuid

from redis import Redis

from server.core.config import settings


class RefreshSessionError(Exception):
    pass


class RefreshSessionStore:
    _prefix = "pcb:session:"
    _rotate_script = """
        if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
        redis.call('SET', KEYS[2], ARGV[1], 'EX', ARGV[2])
        redis.call('DEL', KEYS[1])
        return 1
    """

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    def create(self, user_id: uuid.UUID) -> str:
        token = secrets.token_urlsafe(48)
        self.redis.set(self._key(token), str(user_id), ex=self._ttl_seconds())
        return token

    def rotate(self, token: str) -> tuple[str, uuid.UUID]:
        old_key = self._key(token)
        new_token = secrets.token_urlsafe(48)
        new_key = self._key(new_token)
        user_id = self.redis.get(old_key)
        if user_id is None:
            raise RefreshSessionError
        try:
            parsed_user_id = uuid.UUID(user_id)
        except ValueError as error:
            self.redis.delete(old_key)
            raise RefreshSessionError from error
        rotated = self.redis.eval(
            self._rotate_script,
            2,
            old_key,
            new_key,
            user_id,
            str(self._ttl_seconds()),
        )
        if rotated != 1:
            raise RefreshSessionError
        return new_token, parsed_user_id

    def revoke(self, token: str) -> uuid.UUID | None:
        user_id=self.redis.getdel(self._key(token))
        if user_id is None:return None
        try:return uuid.UUID(user_id.decode() if isinstance(user_id,bytes) else user_id)
        except (ValueError,TypeError):return None

    @staticmethod
    def _ttl_seconds() -> int:
        return settings.refresh_token_days * 24 * 60 * 60

    @staticmethod
    def _key(token: str) -> str:
        digest = hmac.new(
            settings.session_token_hash_secret.encode(), token.encode(), hashlib.sha256
        ).hexdigest()
        return f"{RefreshSessionStore._prefix}{digest}"
