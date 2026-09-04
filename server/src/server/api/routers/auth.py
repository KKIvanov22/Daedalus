"""Authentication HTTP endpoints."""

from fastapi import APIRouter, HTTPException, status

from server.api.dependencies import AuthServiceDependency, CurrentUser, unauthorized
from server.schemas.auth import LoginRequest, RefreshRequest, RegisterRequest, TokenResponse
from server.schemas.user import UserResponse
from server.services.auth_service import CredentialsError, DuplicateUserError, RefreshTokenError

router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, auth_service: AuthServiceDependency) -> TokenResponse:
    try:
        return auth_service.register(payload)
    except DuplicateUserError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email or username is already registered")


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, auth_service: AuthServiceDependency) -> TokenResponse:
    try:
        return auth_service.login(payload)
    except CredentialsError:
        raise unauthorized("Incorrect email or password")


@router.post("/refresh", response_model=TokenResponse)
def refresh(payload: RefreshRequest, auth_service: AuthServiceDependency) -> TokenResponse:
    try:
        return auth_service.refresh(payload.refresh_token)
    except RefreshTokenError:
        raise unauthorized("Invalid or expired refresh token")


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(payload: RefreshRequest, auth_service: AuthServiceDependency) -> None:
    auth_service.logout(payload.refresh_token)


@router.get("/me", response_model=UserResponse)
def me(current_user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(current_user)
