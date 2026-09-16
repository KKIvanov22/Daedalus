"""Safe native-board templates. Geometry remains canonical integer nanometres."""

from __future__ import annotations

import uuid

from .board import Board, Layer, LayerKind
from .geometry import Point2D, Polygon

MIN_BOARD_DIMENSION_NM = 1_000_000
MAX_BOARD_DIMENSION_NM = 1_000_000_000

def rectangular_two_layer_board(name: str, width_nm: int, height_nm: int) -> Board:
    if not isinstance(width_nm, int) or not isinstance(height_nm, int) or isinstance(width_nm, bool) or isinstance(height_nm, bool) or not MIN_BOARD_DIMENSION_NM <= width_nm <= MAX_BOARD_DIMENSION_NM or not MIN_BOARD_DIMENSION_NM <= height_nm <= MAX_BOARD_DIMENSION_NM:
        raise ValueError("Board dimensions must be between 1 mm and 1 m")
    front, back, edge = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    return Board(uuid.uuid4(), name, Polygon((Point2D(0, 0), Point2D(width_nm, 0), Point2D(width_nm, height_nm), Point2D(0, height_nm))), [Layer(front, 0, "F.Cu", LayerKind.COPPER_SIGNAL), Layer(back, 1, "B.Cu", LayerKind.COPPER_SIGNAL), Layer(edge, 2, "Edge.Cuts", LayerKind.EDGE)])
