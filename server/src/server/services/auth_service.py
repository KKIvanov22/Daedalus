"""Authentication use cases and refresh-token lifecycle."""

import uuid
from datetime import datetime, timezone

from jwt.exceptions import InvalidTokenError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.core.config import settings
from server.models import RefreshToken, User
from server.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from server.schemas.user import UserResponse
from server.services.token_service import TokenService


class DuplicateUserError(Exception):
    pass


class CredentialsError(Exception):
    pass


class RefreshTokenError(Exception):
    pass


class AuthService:
    def __init__(self, db: Session, tokens: TokenService) -> None:
        self.db = db
        self.tokens = tokens

    def register(self, payload: RegisterRequest) -> TokenResponse:
        user = User(
            email=str(payload.email).lower(), username=payload.username,
            display_name=payload.display_name.strip(), password_hash=self.tokens.hash_password(payload.password),
        )
        self.db.add(user)
        try:
            self.db.flush()
            response = self._issue_tokens(user)
            self.db.commit()
            return response
        except IntegrityError as error:
            self.db.rollback()
            raise DuplicateUserError from error

    def login(self, payload: LoginRequest) -> TokenResponse:
        user = self.db.scalar(select(User).where(User.email == str(payload.email).lower()))
        if user is None or not self.tokens.verify_password(payload.password, user.password_hash):
            raise CredentialsError
        response = self._issue_tokens(user)
        self.db.commit()
        return response

    def refresh(self, refresh_token: str) -> TokenResponse:
        try:
            claims = self.tokens.decode(refresh_token, expected_type="refresh")
            token_id, user_id = uuid.UUID(claims["jti"]), uuid.UUID(claims["sub"])
        except (InvalidTokenError, KeyError, ValueError) as error:
            raise RefreshTokenError from error
        stored_token = self.db.scalar(select(RefreshToken).where(RefreshToken.token_id == token_id).with_for_update())
        now = datetime.now(timezone.utc)
        if stored_token is None or stored_token.user_id != user_id or stored_token.revoked_at or stored_token.expires_at <= now:
            raise RefreshTokenError
        user = self.db.get(User, user_id)
        if user is None:
            raise RefreshTokenError
        stored_token.revoked_at = now
        response = self._issue_tokens(user)
        self.db.commit()
        return response

    def logout(self, refresh_token: str) -> None:
        try:
            claims = self.tokens.decode(refresh_token, expected_type="refresh")
            token_id = uuid.UUID(claims["jti"])
        except (InvalidTokenError, KeyError, ValueError):
            return
        stored_token = self.db.get(RefreshToken, token_id)
        if stored_token and stored_token.revoked_at is None:
            stored_token.revoked_at = datetime.now(timezone.utc)
            self.db.commit()

    def _issue_tokens(self, user: User) -> TokenResponse:
        token_id = uuid.uuid4()
        refresh_expires_at = self.tokens.refresh_expiry()
        self.db.add(RefreshToken(token_id=token_id, user_id=user.user_id, expires_at=refresh_expires_at))
        self.db.flush()
        return TokenResponse(
            access_token=self.tokens.create_access_token(user.user_id),
            refresh_token=self.tokens.create_refresh_token(user.user_id, token_id, refresh_expires_at),
            access_token_expires_in=settings.access_token_minutes * 60,
            user=UserResponse.model_validate(user),
        )
