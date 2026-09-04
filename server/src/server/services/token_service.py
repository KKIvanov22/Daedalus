"""Password hashing and JWT creation/verification."""

import uuid
from datetime import datetime, timedelta, timezone

import jwt
from jwt.exceptions import InvalidTokenError
from pwdlib import PasswordHash

from server.core.config import settings


class TokenService:
    _password_hash = PasswordHash.recommended()

    def hash_password(self, password: str) -> str:
        return self._password_hash.hash(password)

    def verify_password(self, password: str, hashed_password: str) -> bool:
        return self._password_hash.verify(password, hashed_password)

    def create_access_token(self, user_id: uuid.UUID) -> str:
        return self._encode(user_id, "access", datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_minutes))

    def create_refresh_token(self, user_id: uuid.UUID, token_id: uuid.UUID, expires_at: datetime) -> str:
        return self._encode(user_id, "refresh", expires_at, token_id)

    def refresh_expiry(self) -> datetime:
        return datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days)

    def decode(self, token: str, expected_type: str) -> dict:
        claims = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
        if claims.get("type") != expected_type:
            raise InvalidTokenError("Unexpected token type")
        return claims

    def _encode(self, user_id: uuid.UUID, token_type: str, expires_at: datetime, token_id: uuid.UUID | None = None) -> str:
        claims = {"sub": str(user_id), "type": token_type, "exp": expires_at, "iat": datetime.now(timezone.utc)}
        if token_id:
            claims["jti"] = str(token_id)
        return jwt.encode(claims, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
