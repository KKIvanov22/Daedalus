"""Immutable project-scoped component and footprint catalog persistence."""
from __future__ import annotations

import uuid
from typing import Generic, TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from server.models import (
    ProjectComponentDefinition,
    ProjectComponentDefinitionVersion,
    ProjectFootprintDefinition,
    ProjectFootprintDefinitionVersion,
)
from server.schemas.pcb_catalog import (
    ComponentDefinitionPayload,
    FootprintDefinitionPayload,
)


class CatalogNotFoundError(ValueError):
    pass


Definition = TypeVar("Definition", ProjectComponentDefinition, ProjectFootprintDefinition)
Version = TypeVar("Version", ProjectComponentDefinitionVersion, ProjectFootprintDefinitionVersion)


class PcbCatalogService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def create_component(self, project_id: uuid.UUID, name: str, payload: ComponentDefinitionPayload) -> ProjectComponentDefinitionVersion:
        definition = ProjectComponentDefinition(project_id=project_id, name=name)
        version = ProjectComponentDefinitionVersion(definition=definition, version=1, canonical_payload=payload.model_dump(mode="json"))
        self.db.add_all((definition, version)); self.db.commit(); self.db.refresh(version)
        return version

    def create_footprint(self, project_id: uuid.UUID, name: str, payload: FootprintDefinitionPayload) -> ProjectFootprintDefinitionVersion:
        definition = ProjectFootprintDefinition(project_id=project_id, name=name)
        version = ProjectFootprintDefinitionVersion(definition=definition, version=1, canonical_payload=payload.model_dump(mode="json"))
        self.db.add_all((definition, version)); self.db.commit(); self.db.refresh(version)
        return version

    def add_component_version(self, project_id: uuid.UUID, definition_id: uuid.UUID, payload: ComponentDefinitionPayload) -> ProjectComponentDefinitionVersion:
        definition = self.db.scalar(select(ProjectComponentDefinition).where(ProjectComponentDefinition.component_definition_id == definition_id, ProjectComponentDefinition.project_id == project_id).with_for_update())
        if definition is None:
            raise CatalogNotFoundError("Component definition not found")
        next_version = self._next_version(ProjectComponentDefinitionVersion, "component_definition_id", definition_id)
        version = ProjectComponentDefinitionVersion(component_definition_id=definition_id, version=next_version, canonical_payload=payload.model_dump(mode="json"))
        self.db.add(version); self.db.commit(); self.db.refresh(version)
        return version

    def add_footprint_version(self, project_id: uuid.UUID, definition_id: uuid.UUID, payload: FootprintDefinitionPayload) -> ProjectFootprintDefinitionVersion:
        definition = self.db.scalar(select(ProjectFootprintDefinition).where(ProjectFootprintDefinition.footprint_definition_id == definition_id, ProjectFootprintDefinition.project_id == project_id).with_for_update())
        if definition is None:
            raise CatalogNotFoundError("Footprint definition not found")
        next_version = self._next_version(ProjectFootprintDefinitionVersion, "footprint_definition_id", definition_id)
        version = ProjectFootprintDefinitionVersion(footprint_definition_id=definition_id, version=next_version, canonical_payload=payload.model_dump(mode="json"))
        self.db.add(version); self.db.commit(); self.db.refresh(version)
        return version

    def component_versions(self, project_id: uuid.UUID) -> list[ProjectComponentDefinitionVersion]:
        return list(self.db.scalars(select(ProjectComponentDefinitionVersion).join(ProjectComponentDefinitionVersion.definition).where(ProjectComponentDefinition.project_id == project_id).options(selectinload(ProjectComponentDefinitionVersion.definition)).order_by(ProjectComponentDefinition.name.asc(), ProjectComponentDefinitionVersion.version.desc())))

    def footprint_versions(self, project_id: uuid.UUID) -> list[ProjectFootprintDefinitionVersion]:
        return list(self.db.scalars(select(ProjectFootprintDefinitionVersion).join(ProjectFootprintDefinitionVersion.definition).where(ProjectFootprintDefinition.project_id == project_id).options(selectinload(ProjectFootprintDefinitionVersion.definition)).order_by(ProjectFootprintDefinition.name.asc(), ProjectFootprintDefinitionVersion.version.desc())))

    def component_version(self, project_id: uuid.UUID, version_id: uuid.UUID) -> ProjectComponentDefinitionVersion:
        version = self.db.scalar(select(ProjectComponentDefinitionVersion).join(ProjectComponentDefinitionVersion.definition).where(ProjectComponentDefinitionVersion.component_definition_version_id == version_id, ProjectComponentDefinition.project_id == project_id).options(selectinload(ProjectComponentDefinitionVersion.definition)))
        if version is None:
            raise CatalogNotFoundError("Component definition version not found")
        return version

    def footprint_version(self, project_id: uuid.UUID, version_id: uuid.UUID) -> ProjectFootprintDefinitionVersion:
        version = self.db.scalar(select(ProjectFootprintDefinitionVersion).join(ProjectFootprintDefinitionVersion.definition).where(ProjectFootprintDefinitionVersion.footprint_definition_version_id == version_id, ProjectFootprintDefinition.project_id == project_id).options(selectinload(ProjectFootprintDefinitionVersion.definition)))
        if version is None:
            raise CatalogNotFoundError("Footprint definition version not found")
        return version

    def _next_version(self, version_type: type[Version], foreign_key: str, definition_id: uuid.UUID) -> int:
        versions = self.db.scalars(select(version_type.version).where(getattr(version_type, foreign_key) == definition_id).order_by(version_type.version.desc()).limit(1))
        current = next(iter(versions), 0)
        return current + 1
