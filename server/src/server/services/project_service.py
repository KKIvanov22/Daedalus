"""Project persistence with ownership enforced in every query."""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from server.models import Project
from server.schemas.project import ProjectCreateRequest, ProjectUpdateRequest
from server.services.storage_cleanup_service import StorageCleanupService


class ProjectService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def create(self, owner_user_id: uuid.UUID, payload: ProjectCreateRequest) -> Project:
        project = Project(owner_user_id=owner_user_id, name=payload.name.strip(), description=payload.description.strip())
        self.db.add(project)
        self.db.commit()
        self.db.refresh(project)
        return project

    def list_for_owner(self, owner_user_id: uuid.UUID) -> list[Project]:
        return list(self.db.scalars(select(Project).where(Project.owner_user_id == owner_user_id).order_by(Project.created_at.desc())))

    def get_for_owner(self, project_id: uuid.UUID, owner_user_id: uuid.UUID) -> Project | None:
        return self.db.scalar(select(Project).where(Project.project_id == project_id, Project.owner_user_id == owner_user_id))

    def update(self, project: Project, payload: ProjectUpdateRequest) -> Project:
        if payload.name is not None:
            project.name = payload.name.strip()
        if payload.description is not None:
            project.description = payload.description.strip()
        self.db.commit()
        self.db.refresh(project)
        return project

    def delete(self, project: Project) -> None:
        # Persist cleanup before the FK cascade removes the project's file metadata.
        StorageCleanupService(self.db).enqueue_prefix(prefix=f"projects/{project.project_id}/")
        # PostgreSQL owns the aggregate cascades, including revision history and
        # analysis reservation cleanup; do not materialize/delete each child.
        self.db.execute(delete(Project).where(Project.project_id == project.project_id))
        self.db.commit()
