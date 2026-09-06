"""FastAPI dependency registrations shared by routers."""

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import InvalidTokenError
from sqlalchemy.orm import Session

from server.database import SessionLocal
from server.models import User
from server.services.auth_service import AuthService
from server.services.token_service import TokenService
from server.services.rate_limit_service import RateLimiter
from server.services.redis_client import get_redis_client
from server.services.session_service import RefreshSessionStore

bearer_scheme = HTTPBearer(auto_error=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


DbSession = Annotated[Session, Depends(get_db)]


def get_auth_service(db: DbSession) -> AuthService:
    """Register the request-scoped authentication service."""
    return AuthService(db, TokenService(), RefreshSessionStore(get_redis_client()))


AuthServiceDependency = Annotated[AuthService, Depends(get_auth_service)]


def get_rate_limiter() -> RateLimiter:
    return RateLimiter(get_redis_client())


RateLimiterDependency = Annotated[RateLimiter, Depends(get_rate_limiter)]


def unauthorized(detail: str = "Invalid or expired credentials") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: DbSession,
) -> User:
    if credentials is None:
        raise unauthorized("Authentication is required")
    try:
        claims = TokenService().decode(credentials.credentials, expected_type="access")
        user_id = uuid.UUID(claims["sub"])
    except (InvalidTokenError, KeyError, ValueError):
        raise unauthorized()
    user = db.get(User, user_id)
    if user is None:
        raise unauthorized()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
