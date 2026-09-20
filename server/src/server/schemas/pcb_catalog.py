"""Strict requests for immutable, project-scoped PCB library entries."""
from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _safe_text(value: str | None) -> str | None:
    if value is None:
        return None
    if any(ord(character) < 32 for character in value):
        raise ValueError("must not contain control characters")
    return value


class CatalogPin(_StrictModel):
    pin_id: uuid.UUID
    number: str = Field(min_length=1, max_length=32)
    name: str = Field(default="", max_length=160)
    electrical_type: str = Field(default="unspecified", pattern=r"^(input|output|bidirectional|tri_state|passive|power_in|power_out|ground|no_connect|unspecified)$")
    required: bool = False

    _text = field_validator("number", "name")(_safe_text)


class ComponentDefinitionPayload(_StrictModel):
    generic_type: str = Field(min_length=1, max_length=160)
    pins: list[CatalogPin] = Field(min_length=1, max_length=256)
    manufacturer: str | None = Field(default=None, max_length=160)
    mpn: str | None = Field(default=None, max_length=160)

    _text = field_validator("generic_type", "manufacturer", "mpn")(_safe_text)

    @model_validator(mode="after")
    def distinct_pin_numbers(self) -> "ComponentDefinitionPayload":
        if len({pin.number.casefold() for pin in self.pins}) != len(self.pins):
            raise ValueError("pin numbers must be unique")
        if len({pin.pin_id for pin in self.pins}) != len(self.pins):
            raise ValueError("pin IDs must be unique")
        return self


class CatalogPad(_StrictModel):
    pad_id: uuid.UUID
    number: str = Field(min_length=1, max_length=32)
    x_nm: int = Field(ge=-1_000_000_000, le=1_000_000_000)
    y_nm: int = Field(ge=-1_000_000_000, le=1_000_000_000)
    size_x_nm: int = Field(ge=1, le=1_000_000_000)
    size_y_nm: int = Field(ge=1, le=1_000_000_000)
    copper_sides: list[str] = Field(min_length=1, max_length=2)
    drill_nm: int | None = Field(default=None, ge=1, le=1_000_000_000)

    _text = field_validator("number")(_safe_text)

    @field_validator("copper_sides")
    @classmethod
    def copper_sides_are_supported(cls, value: list[str]) -> list[str]:
        if set(value) - {"top", "bottom"} or len(set(value)) != len(value):
            raise ValueError("copper_sides must be unique top and/or bottom values")
        return value

    @model_validator(mode="after")
    def drill_fits_pad(self) -> "CatalogPad":
        if self.drill_nm is not None and self.drill_nm >= min(self.size_x_nm, self.size_y_nm):
            raise ValueError("drill_nm must be smaller than the pad")
        return self


class FootprintDefinitionPayload(_StrictModel):
    name: str = Field(min_length=1, max_length=160)
    pads: list[CatalogPad] = Field(min_length=1, max_length=512)

    _text = field_validator("name")(_safe_text)

    @model_validator(mode="after")
    def distinct_pad_numbers(self) -> "FootprintDefinitionPayload":
        if len({pad.number.casefold() for pad in self.pads}) != len(self.pads):
            raise ValueError("pad numbers must be unique")
        if len({pad.pad_id for pad in self.pads}) != len(self.pads):
            raise ValueError("pad IDs must be unique")
        return self


class CreateComponentDefinitionRequest(_StrictModel):
    name: str = Field(min_length=1, max_length=160)
    payload: ComponentDefinitionPayload

    _text = field_validator("name")(_safe_text)


class CreateFootprintDefinitionRequest(_StrictModel):
    name: str = Field(min_length=1, max_length=160)
    payload: FootprintDefinitionPayload

    _text = field_validator("name")(_safe_text)


class ComponentDefinitionVersionRequest(_StrictModel):
    payload: ComponentDefinitionPayload


class FootprintDefinitionVersionRequest(_StrictModel):
    payload: FootprintDefinitionPayload
