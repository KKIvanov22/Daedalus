"""Immutable, vendored package catalog; upstream updates never alter saved boards."""
from __future__ import annotations

import json
import uuid
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

from .board import ComponentDefinition, FootprintDefinition, Layer, LayerKind, PinElectricalType
from .serialization import footprint_from_payload


PACKAGE_VERSIONS = (4, 3, 2)


@lru_cache(maxsize=4)
def package_manifest(version: int | None = None) -> dict:
    if version is not None and version not in PACKAGE_VERSIONS:
        raise ValueError("Unknown package library version")
    name = f"archive/v{version}.json" if version in {2, 3} else "manifest.json"
    return json.loads((Path(__file__).resolve().parents[1] / "assets/packages" / name).read_text(encoding="utf-8"))


def verified_library(definitions: list[ComponentDefinition], footprints: list[FootprintDefinition], layers: list[Layer], *, version: int | None = None) -> tuple[list[ComponentDefinition], list[FootprintDefinition]]:
    copper = sorted((layer for layer in layers if layer.enabled and layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}), key=lambda layer: layer.order)
    if len(copper) < 2:
        raise ValueError("Verified packages require top and bottom copper")
    side_ids = {"top": str(copper[0].id), "bottom": str(copper[-1].id)}
    by_kind = {item["generic_type"]: item for item in package_manifest(version)["packages"]}
    updated_definitions, updated_footprints = [], []
    for definition, original in zip(definitions, footprints, strict=True):
        package = by_kind.get(definition.generic_type)
        if package is None:
            updated_definitions.append(definition)
            updated_footprints.append(original)
            continue
        payload = package["footprint"]
        footprint = footprint_from_payload({**payload, "name": original.name, "version": 2 if version == 2 else payload["version"],
            "pads": [{**pad, "copper_layer_ids": [side_ids[side] for side in pad["copper_sides"]]} for pad in payload["pads"]]})
        definition_id = uuid.uuid5(definition.id, f"verified-package-v{footprint.version}")
        pin_names = package.get("pin_names", {})
        pins = []
        for old_pin in definition.pins:
            name = pin_names.get(old_pin.number, old_pin.name)
            base_name = name.replace("GPIO", "GP").split("/")[0].split("_")[0]
            semantic_pin = next((pin for pin in definition.pins if pin.name.replace("GPIO", "GP").split("/")[0].split("_")[0] == base_name), old_pin)
            electrical_type = old_pin.electrical_type
            capabilities = old_pin.capabilities
            if pin_names:
                # Electrical identities follow authoritative physical pin numbering.
                electrical_type = PinElectricalType.GROUND if name in {"GND", "AGND"} else PinElectricalType(package["pin_types"][old_pin.number])
                capabilities = semantic_pin.capabilities or (("reset",) if "RESET" in name else ("gpio",))
            aliases = semantic_pin.aliases
            if definition.generic_type == "esp32_devkit_v1":
                # The placeholder omitted GPIO13/GPIO15 and added GPIO0. Do not
                # inherit an unrelated old pin's aliases or power capabilities.
                aliases = (name.removeprefix("GPIO"),) if name.startswith("GPIO") else ()
                capabilities = ("ground",) if name == "GND" else ("power",) if name in {"VIN", "3V3"} else ("reset",) if name == "EN" else semantic_pin.capabilities if name == semantic_pin.name else ("gpio",)
            pins.append(replace(semantic_pin, number=old_pin.number, id=uuid.uuid5(definition_id, f"pin:{old_pin.number}"), name=name, electrical_type=electrical_type, pad_number=old_pin.number, capabilities=capabilities, aliases=aliases))
        metadata = package.get("component_metadata", {})
        if set(metadata) - {"manufacturer", "name", "model", "default_value"}:
            raise ValueError("Unsupported verified component metadata")
        updated_definitions.append(replace(definition, id=definition_id, pins=tuple(pins), version=footprint.version, footprint_version=footprint.version,
            asset_3d=None, source_url=package["footprint_source"]["url"], source_license=package["license"], source_attribution=package["attribution"],
            description=f"{package['library_id']}. Pin numbering follows this package; verify the selected device's datasheet.", **metadata))
        updated_footprints.append(footprint)
    return updated_definitions, updated_footprints
