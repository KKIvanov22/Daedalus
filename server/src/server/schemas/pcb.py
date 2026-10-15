"""Public PCB mutation envelopes. Extra fields are rejected deliberately."""
from __future__ import annotations

import uuid
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from server.domain.commands import MAX_COMMIT_OPERATIONS, MAX_PREVIEW_OPERATIONS

class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

class CreateBoardRequest(_StrictModel):
    name: str = Field(min_length=1, max_length=160)
    template: str = "two_layer_rectangular"
    width_nm: int = Field(ge=1_000_000, le=1_000_000_000)
    height_nm: int = Field(ge=1_000_000, le=1_000_000_000)

    @field_validator("template")
    @classmethod
    def supported_template(cls, value: str) -> str:
        if value != "two_layer_rectangular": raise ValueError("Only two_layer_rectangular is currently supported")
        return value


class RenameBoardRequest(_StrictModel):
    name: str = Field(min_length=1, max_length=160)

class BoardOperation(_StrictModel):
    operation_id: uuid.UUID
    operation_version: int = Field(default=1, ge=1, le=1)
    type: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    payload: dict[str, Any]

class CommitBoardRequest(_StrictModel):
    base_revision_id: uuid.UUID
    client_commit_id: uuid.UUID
    operations: list[BoardOperation] = Field(min_length=1, max_length=MAX_COMMIT_OPERATIONS)


class PreviewBoardRequest(_StrictModel):
    base_revision_id: uuid.UUID
    operations: list[BoardOperation] = Field(max_length=MAX_PREVIEW_OPERATIONS)
