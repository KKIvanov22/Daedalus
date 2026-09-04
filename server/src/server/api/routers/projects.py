"""Authenticated, owner-scoped project endpoints."""

import uuid

from fastapi import APIRouter, HTTPException, Response, status

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.models import Project
from server.schemas.project import ProjectCreateRequest, ProjectResponse, ProjectUpdateRequest
from server.services.project_service import ProjectService
from server.services.rate_limit_service import RateLimitExceeded, RateLimiter
from server.core.config import settings

router = APIRouter(prefix="/projects", tags=["projects"])


def owned_project_or_404(project_id: uuid.UUID, current_user: CurrentUser, db: DbSession) -> Project:
    project = ProjectService(db).get_for_owner(project_id, current_user.user_id)
    if project is None:
        # Do not disclose whether a resource belonging to another user exists.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreateRequest,
    response: Response,
    current_user: CurrentUser,
    db: DbSession,
    rate_limiter: RateLimiterDependency,
) -> Project:
    try:
        limit = rate_limiter.check(
            namespace="projects:create",
            subject=str(current_user.user_id),
            limit=settings.project_create_rate_limit,
            window_seconds=settings.project_create_rate_window_seconds,
        )
    except RateLimitExceeded as error:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Project creation rate limit exceeded",
            headers={"Retry-After": str(error.retry_after_seconds)},
        ) from error
    response.headers["X-RateLimit-Limit"] = str(settings.project_create_rate_limit)
    response.headers["X-RateLimit-Remaining"] = str(limit.remaining)
    response.headers["RateLimit-Reset"] = str(limit.retry_after_seconds)
    return ProjectService(db).create(current_user.user_id, payload)


@router.get("", response_model=list[ProjectResponse])
def list_projects(current_user: CurrentUser, db: DbSession) -> list[Project]:
    return ProjectService(db).list_for_owner(current_user.user_id)


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(project_id: uuid.UUID, current_user: CurrentUser, db: DbSession) -> Project:
    return owned_project_or_404(project_id, current_user, db)


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(project_id: uuid.UUID, payload: ProjectUpdateRequest, current_user: CurrentUser, db: DbSession) -> Project:
    return ProjectService(db).update(owned_project_or_404(project_id, current_user, db), payload)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: uuid.UUID, current_user: CurrentUser, db: DbSession) -> None:
    ProjectService(db).delete(owned_project_or_404(project_id, current_user, db))
