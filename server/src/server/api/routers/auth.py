"""Authentication HTTP endpoints."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from server.api.dependencies import AuthServiceDependency, CurrentUser, DbSession, unauthorized
from server.models import UserPreferences
from server.schemas.preferences import UpdatePreferencesRequest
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


def _preferences_payload(preferences: UserPreferences | None) -> dict[str, str | int | None]:
    return {
        "theme": preferences.theme if preferences else None,
        "save_mode": preferences.save_mode if preferences else "auto",
        "grid_nm": preferences.grid_nm if preferences else 100_000,
        "route_angle": preferences.route_angle if preferences else "45",
    }


@router.get("/preferences")
def get_preferences(current_user: CurrentUser, db: DbSession):
    return _preferences_payload(db.get(UserPreferences, current_user.user_id))


@router.patch("/preferences")
def update_preferences(body: UpdatePreferencesRequest, current_user: CurrentUser, db: DbSession):
    if not body.model_fields_set:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Specify a preference to update")
    for field in ("save_mode", "grid_nm", "route_angle"):
        if field in body.model_fields_set and getattr(body, field) is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{field} cannot be null")
    changes = body.model_dump(exclude_unset=True)
    statement = insert(UserPreferences).values(user_id=current_user.user_id, **changes)
    statement = statement.on_conflict_do_update(
        index_elements=[UserPreferences.user_id],
        set_={**changes, "updated_at": func.now()},
    ).returning(
        UserPreferences.theme,
        UserPreferences.save_mode,
        UserPreferences.grid_nm,
        UserPreferences.route_angle,
    )
    updated = db.execute(statement).mappings().one()
    db.commit()
    return dict(updated)
