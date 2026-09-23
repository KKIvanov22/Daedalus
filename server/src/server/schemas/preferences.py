"""Typed account preference updates."""
from typing import Literal
from pydantic import BaseModel, ConfigDict


class UpdatePreferencesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    theme: Literal["light", "dark"] | None = None
    save_mode: Literal["auto", "manual"] | None = None
