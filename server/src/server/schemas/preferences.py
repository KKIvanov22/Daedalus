"""Typed account preference updates."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class UpdatePreferencesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    theme: Literal["light", "dark"] | None = None
    save_mode: Literal["auto", "manual"] | None = None
    grid_nm: int | None = Field(default=None, strict=True, ge=1_000, le=10_000_000)
    route_angle: Literal["45", "90"] | None = None
