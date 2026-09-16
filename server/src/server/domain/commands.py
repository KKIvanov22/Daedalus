"""Deterministic canonical-board operations used by UI, API, and future agents."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

from .board import Board, Net, Trace, Via, ViaType
from .geometry import LineSegment, Point2D


class CommandError(ValueError): pass

def _id(value: Any, field: str) -> uuid.UUID:
    try: return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError) as error: raise CommandError(f"{field} must be a UUID") from error

def _integer(value: Any, field: str, *, minimum: int | None = None) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or (minimum is not None and value < minimum): raise CommandError(f"{field} is invalid")
    return value

def _name(value: Any, field: str) -> str:
    if not isinstance(value, str) or not (1 <= len(value.strip()) <= 160): raise CommandError(f"{field} must be 1-160 characters")
    return value.strip()

def apply_operation(board: Board, operation: dict[str, Any]) -> Board:
    """Apply one validated operation without mutating the committed input board."""
    if not isinstance(operation, dict) or operation.get("operation_version", 1) != 1: raise CommandError("Unsupported operation")
    kind, payload = operation.get("type"), operation.get("payload")
    if not isinstance(payload, dict): raise CommandError("Operation payload must be an object")
    result = replace(board, revision=board.revision + 1)
    if kind == "create_net":
        net = Net(_id(payload.get("net_id"), "net_id"), _name(payload.get("name"), "name"))
        if any(item.id == net.id or item.name.casefold() == net.name.casefold() for item in result.nets): raise CommandError("Net ID or name already exists")
        result.nets = [*result.nets, net]
    elif kind == "rename_net":
        net_id, name = _id(payload.get("net_id"), "net_id"), _name(payload.get("name"), "name")
        if any(item.id != net_id and item.name.casefold() == name.casefold() for item in result.nets): raise CommandError("Net name already exists")
        if not any(item.id == net_id for item in result.nets): raise CommandError("Net not found")
        result.nets = [replace(item, name=name) if item.id == net_id else item for item in result.nets]
    elif kind == "assign_pad_to_net":
        terminal_id, net_id = _id(payload.get("terminal_id"), "terminal_id"), _id(payload.get("net_id"), "net_id") if payload.get("net_id") else None
        if net_id and not any(item.id == net_id for item in result.nets): raise CommandError("Net not found")
        if not any(item.id == terminal_id for item in result.terminals): raise CommandError("Pad terminal not found")
        result.terminals = [replace(item, net_id=net_id) if item.id == terminal_id else item for item in result.terminals]
        result.nets = [replace(item, terminal_ids=tuple(terminal.id for terminal in result.terminals if terminal.net_id == item.id)) for item in result.nets]
    elif kind == "add_track_segment":
        trace_id, net_id, layer_id = _id(payload.get("track_id"), "track_id"), _id(payload.get("net_id"), "net_id"), _id(payload.get("layer_id"), "layer_id")
        if any(item.id == trace_id for item in result.traces) or not any(item.id == net_id for item in result.nets) or result.layer(layer_id) is None: raise CommandError("Invalid track references")
        start, end = payload.get("start"), payload.get("end")
        if not isinstance(start, dict) or not isinstance(end, dict): raise CommandError("Track endpoints are required")
        segment = LineSegment(
            Point2D(_integer(start.get("x"), "start.x"), _integer(start.get("y"), "start.y")),
            Point2D(_integer(end.get("x"), "end.x"), _integer(end.get("y"), "end.y")),
        )
        result.traces = [*result.traces, Trace(trace_id, net_id, layer_id, _integer(payload.get("width_nm"), "width_nm", minimum=1), (segment,))]
    elif kind == "add_via":
        via_id, net_id = _id(payload.get("via_id"), "via_id"), _id(payload.get("net_id"), "net_id")
        position = payload.get("position")
        if not isinstance(position, dict) or any(item.id == via_id for item in result.vias) or not any(item.id == net_id for item in result.nets): raise CommandError("Invalid via")
        start_layer, end_layer = _id(payload.get("start_layer_id"), "start_layer_id"), _id(payload.get("end_layer_id"), "end_layer_id")
        if result.layer(start_layer) is None or result.layer(end_layer) is None: raise CommandError("Via layers not found")
        result.vias = [*result.vias, Via(via_id, net_id, Point2D(_integer(position.get("x"), "position.x"), _integer(position.get("y"), "position.y")), ViaType(payload.get("via_type", "through")), _integer(payload.get("diameter_nm"), "diameter_nm", minimum=1), _integer(payload.get("drill_nm"), "drill_nm", minimum=1), start_layer, end_layer)]
    else: raise CommandError("Unsupported operation type")
    result.revision = board.revision
    return result

def apply_operations(board: Board, operations: list[dict[str, Any]]) -> Board:
    result = board
    seen: set[uuid.UUID] = set()
    if not operations or len(operations) > 1_000: raise CommandError("Commit must contain 1-1000 operations")
    for operation in operations:
        operation_id = _id(operation.get("operation_id"), "operation_id")
        if operation_id in seen: raise CommandError("Duplicate operation ID in commit")
        seen.add(operation_id); result = apply_operation(result, operation)
    result.revision = board.revision + 1
    return result
