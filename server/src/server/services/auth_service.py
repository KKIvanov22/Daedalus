"""Authentication use cases and refresh-token lifecycle."""

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.core.config import settings
from server.models import User, CatalogSubmission
from server.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from server.schemas.user import UserResponse
from server.services.token_service import TokenService
from server.services.session_service import RefreshSessionError, RefreshSessionStore
from server.assistant.proposal_store import erase_owner_previews
from server.assistant.proposal_authorization import revoke_owner_approvals
from server.assistant.sessions import cancel_owner_turns


class DuplicateUserError(Exception):
    pass


class CredentialsError(Exception):
    pass


class RefreshTokenError(Exception):
    pass


class AuthService:
    def __init__(self, db: Session, tokens: TokenService, sessions: RefreshSessionStore) -> None:
        self.db = db
        self.tokens = tokens
        self.sessions = sessions

    def register(self, payload: RegisterRequest) -> TokenResponse:
        user = User(
            email=str(payload.email).lower(), username=payload.username,
            display_name=payload.display_name.strip(), password_hash=self.tokens.hash_password(payload.password),
        )
        self.db.add(user)
        try:
            self.db.flush()
            self.db.commit()
        except IntegrityError as error:
            self.db.rollback()
            raise DuplicateUserError from error
        return self._issue_tokens(user)

    def login(self, payload: LoginRequest) -> TokenResponse:
        user = self.db.scalar(select(User).where(User.email == str(payload.email).lower()))
        if user is None or not self.tokens.verify_password(payload.password, user.password_hash):
            raise CredentialsError
        return self._issue_tokens(user)

    def refresh(self, refresh_token: str) -> TokenResponse:
        try:
            next_token, user_id = self.sessions.rotate(refresh_token)
        except RefreshSessionError as error:
            raise RefreshTokenError from error
        user = self.db.get(User, user_id)
        if user is None:
            raise RefreshTokenError
        return self._issue_tokens(user, refresh_token=next_token)

    def logout(self, refresh_token: str) -> None:
        user_id=self.sessions.revoke(refresh_token)
        if user_id is not None:
            # Match catalog admission/execution lock order before erasing bodies.
            self.db.scalar(select(User.user_id).where(User.user_id==user_id).with_for_update())
            cancel_owner_turns(self.db,user_id)
            self.db.execute(delete(CatalogSubmission).where(CatalogSubmission.owner_user_id==user_id))
            now=self.db.scalar(select(func.clock_timestamp()))
            revoke_owner_approvals(self.db,user_id,now)
            erase_owner_previews(self.db,user_id,now)
            self.db.commit()

    def _issue_tokens(self, user: User, refresh_token: str | None = None) -> TokenResponse:
        return TokenResponse(
            access_token=self.tokens.create_access_token(user.user_id),
            refresh_token=refresh_token or self.sessions.create(user.user_id),
            access_token_expires_in=settings.access_token_minutes * 60,
            user=UserResponse.model_validate(user),
        )
