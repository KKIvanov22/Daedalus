"""Authentication endpoints and reusable authorization dependencies."""

import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

import jwt
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import InvalidTokenError
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from server.database import SessionLocal
from server.models import RefreshToken, User

router = APIRouter(prefix="/auth", tags=["authentication"])
password_hash = PasswordHash.recommended()
bearer_scheme = HTTPBearer(auto_error=False)

JWT_SECRET_KEY = os.environ.get("JWT_SECRET_KEY")
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_MINUTES = int(os.environ.get("ACCESS_TOKEN_MINUTES", "15"))
REFRESH_TOKEN_DAYS = int(os.environ.get("REFRESH_TOKEN_DAYS", "30"))

if not JWT_SECRET_KEY:
    raise RuntimeError("JWT_SECRET_KEY is not set. Generate a long random value and add it to .env.")


class RegisterRequest(BaseModel):
    email: EmailStr
    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    email: EmailStr
    username: str
    display_name: str
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    access_token_expires_in: int
    user: UserResponse


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


DbSession = Annotated[Session, Depends(get_db)]


def _unauthorized(detail: str = "Invalid or expired credentials") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _encode_token(user_id: uuid.UUID, token_type: str, expires_at: datetime, token_id: uuid.UUID | None = None) -> str:
    payload = {"sub": str(user_id), "type": token_type, "exp": expires_at, "iat": datetime.now(timezone.utc)}
    if token_id:
        payload["jti"] = str(token_id)
    return jwt.encode(payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)


def _issue_tokens(user: User, db: Session) -> TokenResponse:
    now = datetime.now(timezone.utc)
    refresh_expires_at = now + timedelta(days=REFRESH_TOKEN_DAYS)
    token_id = uuid.uuid4()
    db.add(RefreshToken(token_id=token_id, user_id=user.user_id, expires_at=refresh_expires_at))
    db.flush()
    return TokenResponse(
        access_token=_encode_token(user.user_id, "access", now + timedelta(minutes=ACCESS_TOKEN_MINUTES)),
        refresh_token=_encode_token(user.user_id, "refresh", refresh_expires_at, token_id),
        access_token_expires_in=ACCESS_TOKEN_MINUTES * 60,
        user=UserResponse.model_validate(user),
    )


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)], db: DbSession
) -> User:
    if credentials is None:
        raise _unauthorized("Authentication is required")
    try:
        payload = jwt.decode(credentials.credentials, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
        if payload.get("type") != "access":
            raise _unauthorized()
        user_id = uuid.UUID(payload["sub"])
    except (InvalidTokenError, KeyError, ValueError):
        raise _unauthorized()
    user = db.get(User, user_id)
    if user is None:
        raise _unauthorized()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, db: DbSession) -> TokenResponse:
    user = User(
        email=str(payload.email).lower(),
        username=payload.username,
        display_name=payload.display_name.strip(),
        password_hash=password_hash.hash(payload.password),
    )
    db.add(user)
    try:
        db.flush()
        response = _issue_tokens(user, db)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email or username is already registered")
    return response


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: DbSession) -> TokenResponse:
    user = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if user is None or not password_hash.verify(payload.password, user.password_hash):
        raise _unauthorized("Incorrect email or password")
    response = _issue_tokens(user, db)
    db.commit()
    return response


@router.post("/refresh", response_model=TokenResponse)
def refresh(payload: RefreshRequest, db: DbSession) -> TokenResponse:
    try:
        claims = jwt.decode(payload.refresh_token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
        if claims.get("type") != "refresh":
            raise _unauthorized()
        token_id, user_id = uuid.UUID(claims["jti"]), uuid.UUID(claims["sub"])
    except (InvalidTokenError, KeyError, ValueError):
        raise _unauthorized("Invalid or expired refresh token")
    # Lock the row while rotating: the same refresh token can only succeed once,
    # even when two refresh requests arrive concurrently.
    stored_token = db.scalar(
        select(RefreshToken).where(RefreshToken.token_id == token_id).with_for_update()
    )
    now = datetime.now(timezone.utc)
    if stored_token is None or stored_token.user_id != user_id or stored_token.revoked_at or stored_token.expires_at <= now:
        raise _unauthorized("Invalid or expired refresh token")
    user = db.get(User, user_id)
    if user is None:
        raise _unauthorized()
    stored_token.revoked_at = now
    response = _issue_tokens(user, db)
    db.commit()
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(payload: RefreshRequest, db: DbSession) -> None:
    try:
        claims = jwt.decode(payload.refresh_token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
        token_id = uuid.UUID(claims["jti"])
        if claims.get("type") != "refresh":
            raise ValueError
    except (InvalidTokenError, KeyError, ValueError):
        return
    stored_token = db.get(RefreshToken, token_id)
    if stored_token and stored_token.revoked_at is None:
        stored_token.revoked_at = datetime.now(timezone.utc)
        db.commit()


@router.get("/me", response_model=UserResponse)
def me(current_user: CurrentUser) -> User:
    return current_user
