"""Derived bill-of-materials views; never editable board state."""
from __future__ import annotations
from dataclasses import dataclass
from .board import Board

@dataclass(frozen=True, slots=True)
class BomLine:
    definition_id: str
    value: str
    footprint_id: str
    quantity: int
    references: tuple[str, ...]

def build_bom(board: Board) -> tuple[BomLine, ...]:
    groups: dict[tuple[str, str, str], list[str]] = {}
    for component in board.components:
        if not component.fitted: continue
        key = (str(component.definition_id), component.value, str(component.footprint_id))
        groups.setdefault(key, []).append(component.reference)
    return tuple(BomLine(definition_id, value, footprint_id, len(references), tuple(sorted(references))) for (definition_id, value, footprint_id), references in sorted(groups.items()))
