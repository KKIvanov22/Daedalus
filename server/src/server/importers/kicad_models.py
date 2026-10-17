"""Resolve declared models only against pinned, bundled assets; never read paths."""
from __future__ import annotations

import re
from dataclasses import replace
from functools import lru_cache
from urllib.parse import unquote, urlparse

from server.domain.board import Asset3DDefinition
from server.domain.package_library import package_manifest
from server.domain.serialization import footprint_from_payload
from .kicad_footprint import ModelReference


def _library_path(path: str) -> str | None:
    # Do not accept arbitrary environment variables, URLs, drive letters, or
    # traversal. This is an identifier comparison, never a filesystem lookup.
    path = re.sub(r"^\$\{KICAD(?:[6-9]|1[0-9])?_3DMODEL_DIR\}/", "", path)
    return path if re.fullmatch(r"[A-Za-z0-9_,.+-]+\.3dshapes/[A-Za-z0-9_,.+-]+\.(?:wrl|x3d)", path) else None


@lru_cache(maxsize=1)
def _bundled_models() -> dict[str, Asset3DDefinition]:
    result = {}
    for package in package_manifest()["packages"]:
        assets = {asset.id: asset for asset in footprint_from_payload({**package["footprint"], "pads": []}).models}
        for model in package["models"]:
            source = model["source"]
            path = unquote(urlparse(source["url"]).path).split(source["revision"] + "/", 1)[-1]
            key = _library_path(path)
            if key and model["id"] in assets:
                result[key] = assets[model["id"]]
    return result


def resolve_models(references: tuple[ModelReference, ...]) -> tuple[tuple[Asset3DDefinition, ...], tuple[str, ...]]:
    models, warnings = [], []
    for index, reference in enumerate(references):
        if reference.hidden:
            continue
        asset = _bundled_models().get(_library_path(reference.path) or "")
        if asset is None:
            warnings.append(f"Model {index + 1} is unavailable in the bundled library; footprint geometry is retained.")
        elif any(reference.rotation_deg):
            warnings.append(f"Model {index + 1} has an unsupported 3D rotation; footprint geometry is retained.")
        else:
            x, y, z = reference.translation_mm
            models.append(replace(asset, id=f"{asset.id}-import-{index}", translation_mm=(x, -y, z), rotation_deg=(0, 0, 0), scale=reference.scale))
    return tuple(models), tuple(warnings)
