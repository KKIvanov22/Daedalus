"""Strict requests for immutable, project-scoped PCB library entries."""
from __future__ import annotations

import uuid
from math import isfinite
from typing import Literal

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
    pad_number: str | None = Field(default=None, max_length=32)

    _text = field_validator("number", "name", "pad_number")(_safe_text)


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


class CatalogPoint(_StrictModel):
    x: int = Field(ge=-1_000_000_000, le=1_000_000_000)
    y: int = Field(ge=-1_000_000_000, le=1_000_000_000)


class CatalogPad(_StrictModel):
    pad_id: uuid.UUID
    number: str = Field(max_length=32)
    x_nm: int = Field(ge=-1_000_000_000, le=1_000_000_000)
    y_nm: int = Field(ge=-1_000_000_000, le=1_000_000_000)
    size_x_nm: int = Field(ge=1, le=1_000_000_000)
    size_y_nm: int = Field(ge=1, le=1_000_000_000)
    copper_sides: list[str] = Field(max_length=2)
    drill_nm: int | None = Field(default=None, ge=1, le=1_000_000_000)
    terminal_number: str | None = Field(default=None, max_length=32)
    shape: Literal["circle", "rect", "oval", "roundrect", "custom"] = "circle"
    custom_outline: list[CatalogPoint] = Field(default_factory=list, max_length=512)
    rotation_degrees: int = Field(default=0, ge=0, lt=360)
    plated: bool = True
    mask_expansion_nm: int | None = Field(default=None, ge=-1_000_000_000, le=1_000_000_000)
    paste_enabled: bool = False
    roundrect_ratio: float = Field(default=0.25, ge=0, le=0.5, allow_inf_nan=False)

    _text = field_validator("number", "terminal_number")(_safe_text)

    @field_validator("copper_sides")
    @classmethod
    def copper_sides_are_supported(cls, value: list[str]) -> list[str]:
        if set(value) - {"top", "bottom"} or len(set(value)) != len(value):
            raise ValueError("copper_sides must be unique top and/or bottom values")
        return value

    @model_validator(mode="after")
    def drill_fits_pad(self) -> "CatalogPad":
        if self.shape == "custom":
            from server.domain.geometry import Point2D, Polygon
            if len(self.custom_outline) < 3 or not Polygon(tuple(Point2D(point.x, point.y) for point in self.custom_outline)).is_simple():
                raise ValueError("custom pad requires a simple polygon")
        if self.plated and self.drill_nm is not None and self.drill_nm >= min(self.size_x_nm, self.size_y_nm):
            raise ValueError("drill_nm must be smaller than the pad")
        if self.plated and (not self.copper_sides or not self.number):
            raise ValueError("electrical pads require copper sides and a number")
        if not self.plated and (self.copper_sides or self.drill_nm is None):
            raise ValueError("non-plated holes require a drill and no copper")
        return self


class CatalogPolygon(_StrictModel):
    vertices: list[CatalogPoint] = Field(min_length=3, max_length=512)


class CatalogGraphic(_StrictModel):
    kind: Literal["line", "rectangle", "polygon", "circle", "text"]
    layer: Literal["silkscreen", "fabrication", "courtyard", "assembly"]
    points: list[CatalogPoint] = Field(min_length=1, max_length=512)
    stroke_width_nm: int = Field(default=150_000, ge=0, le=10_000_000)
    text: str | None = Field(default=None, max_length=1000)
    radius_nm: int | None = Field(default=None, ge=1, le=1_000_000_000)
    rotation_degrees: int = Field(default=0, ge=0, lt=360)
    text_size_nm: int = Field(default=1_000_000, ge=1, le=100_000_000)
    hidden: bool = False

    _text = field_validator("text")(_safe_text)

    @model_validator(mode="after")
    def correct_geometry(self) -> "CatalogGraphic":
        if self.kind in {"line", "rectangle"} and len(self.points) != 2 or self.kind == "polygon" and len(self.points) < 3:
            raise ValueError("invalid graphic point count")
        if self.kind in {"circle", "text"} and len(self.points) != 1 or self.kind == "circle" and self.radius_nm is None:
            raise ValueError("invalid graphic geometry")
        return self


class CatalogModel(_StrictModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,159}$")
    version: int = Field(default=1, ge=1)
    uri: str = Field(pattern=r"^/models/(?:mcu|packages)/[a-z0-9][a-z0-9-]*\.glb$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    format: Literal["glb"] = "glb"
    translation_mm: tuple[float, float, float] = (0, 0, 0)
    rotation_deg: tuple[float, float, float] = (0, 0, 0)
    scale: tuple[float, float, float] = (1, 1, 1)
    source_url: str | None = Field(default=None, max_length=2048)
    source_type: str = Field(default="third_party", max_length=160)
    license: str | None = Field(default=None, max_length=160)
    attribution: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def finite_transform(self) -> "CatalogModel":
        if not all(isfinite(n) and abs(n) <= 1_000_000 for vector in (self.translation_mm, self.rotation_deg, self.scale) for n in vector) or min(self.scale) <= 0:
            raise ValueError("invalid model transform")
        return self


class FootprintDefinitionPayload(_StrictModel):
    name: str = Field(min_length=1, max_length=160)
    pads: list[CatalogPad] = Field(min_length=1, max_length=512)
    graphics: list[CatalogGraphic] = Field(default_factory=list, max_length=4096)
    courtyard: CatalogPolygon | None = None
    body_outline: CatalogPolygon | None = None
    display_name: str | None = Field(default=None, max_length=160)
    models: list[CatalogModel] = Field(default_factory=list, max_length=32)
    source_url: str | None = Field(default=None, max_length=2048)
    source_type: str = Field(default="generated", max_length=160)
    license: str | None = Field(default=None, max_length=160)
    attribution: str | None = Field(default=None, max_length=1000)

    _text = field_validator("name", "display_name", "source_url", "source_type", "license", "attribution")(_safe_text)

    @model_validator(mode="after")
    def distinct_pad_numbers(self) -> "FootprintDefinitionPayload":
        # Multiple physical pads may intentionally connect to the same pin.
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
