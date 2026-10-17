"""Explicit package replacement preserves terminal identities and existing routes."""
from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

from .board import Board
from .commands import CommandError, _component_terminals, _id, _validate_component_terminals


def replace_component_package(board: Board, payload: dict[str, Any]) -> Board:
    required = {"component_id", "source_definition_id", "source_footprint_id", "definition_id", "footprint_id", "terminal_map"}
    if set(payload) != required:
        raise CommandError("Package replacement requires source and target versions and a complete terminal mapping")
    component_id = _id(payload["component_id"], "component_id")
    component = next((item for item in board.components if item.id == component_id), None)
    if component is None or component.locked:
        raise CommandError("Component must exist and be unlocked to replace its package")
    if component.definition_id != _id(payload["source_definition_id"], "source_definition_id") or component.footprint_id != _id(payload["source_footprint_id"], "source_footprint_id"):
        raise CommandError("Component package changed; review the replacement again")
    definition_id, footprint_id = _id(payload["definition_id"], "definition_id"), _id(payload["footprint_id"], "footprint_id")
    definition = next((item for item in board.component_definitions if item.id == definition_id), None)
    footprint = next((item for item in board.footprint_definitions if item.id == footprint_id), None)
    if definition is None or footprint is None:
        raise CommandError("Target package versions must be in the board library")
    old_terminals = {item.id: item for item in board.terminals if item.component_id == component_id}
    electrical_pads = {pad.id for pad in footprint.pads if pad.copper_layer_ids}
    raw_mapping = payload["terminal_map"]
    if not isinstance(raw_mapping, dict) or len(raw_mapping) > 512:
        raise CommandError("Terminal mapping must be an object with at most 512 entries")
    mapping: dict[uuid.UUID, uuid.UUID] = {_id(key, "terminal_id"): _id(value, "pad_id") for key, value in raw_mapping.items()}
    if len(mapping) != len(raw_mapping) or set(mapping) != set(old_terminals) or set(mapping.values()) != electrical_pads or len(set(mapping.values())) != len(mapping):
        raise CommandError("Map every existing terminal to exactly one distinct target electrical pad")
    updated = replace(component, definition_id=definition_id, footprint_id=footprint_id,
                      definition_version=definition.version, footprint_version=footprint.version)
    target_board = replace(board, components=[updated if item.id == component_id else item for item in board.components])
    generated = _component_terminals(target_board, updated, {pad_id: terminal_id for terminal_id, pad_id in mapping.items()})
    _validate_component_terminals(target_board, generated)
    replacements = {item.id: replace(item, net_id=old_terminals[item.id].net_id) for item in generated}
    # Nets keep exactly the same terminal IDs. Tracks, vias, and zones are untouched.
    return replace(target_board, terminals=[replacements.get(item.id, item) for item in board.terminals])


def add_builtin_package(board: Board, payload: dict[str, Any]) -> Board:
    if set(payload) != {"generic_type", "definition_id", "footprint_id"}:
        raise CommandError("Built-in package requires its type and immutable version IDs")
    from .templates import built_in_library
    from .package_library import PACKAGE_VERSIONS
    requested = (_id(payload["definition_id"], "definition_id"), _id(payload["footprint_id"], "footprint_id"))
    match = None
    for version in PACKAGE_VERSIONS:
        definitions, footprints = built_in_library(board.layers, package_version=version)
        match = next(((definition, footprint) for definition, footprint in zip(definitions, footprints, strict=True)
                      if definition.generic_type == payload["generic_type"] and (definition.id, footprint.id) == requested), None)
        if match:
            break
    if match is None:
        raise CommandError("Built-in package version is unavailable")
    definition, footprint = match
    existing_definition = next((item for item in board.component_definitions if item.id == definition.id), None)
    existing_footprint = next((item for item in board.footprint_definitions if item.id == footprint.id), None)
    if existing_definition is not None and existing_definition != definition or existing_footprint is not None and existing_footprint != footprint:
        raise CommandError("Built-in package conflicts with the saved board library")
    return replace(board,
        component_definitions=[*board.component_definitions, definition] if existing_definition is None else board.component_definitions,
        footprint_definitions=[*board.footprint_definitions, footprint] if existing_footprint is None else board.footprint_definitions)
