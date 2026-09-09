"""Canonical PCB dimensional units.

All internal distances are signed integer nanometres.  Conversion happens at
the import/API boundary so geometry never depends on floating point equality.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN

NM_PER_MM = 1_000_000
NM_PER_MIL = 25_400
NM_PER_INCH = 25_400_000


class UnitError(ValueError):
    """Raised when an external dimensional value is unsafe or invalid."""


def to_nm(value: int | float | str | Decimal, unit: str = "mm") -> int:
    """Convert a finite boundary value to the canonical nanometre grid."""
    factors = {"nm": 1, "mm": NM_PER_MM, "mil": NM_PER_MIL, "in": NM_PER_INCH, "inch": NM_PER_INCH}
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise UnitError("Dimension must be numeric") from error
    if not number.is_finite() or unit not in factors:
        raise UnitError("Dimension must be finite and use a supported unit")
    result = (number * factors[unit]).to_integral_value(rounding=ROUND_HALF_EVEN)
    if abs(result) > 10**15:
        raise UnitError("Dimension exceeds supported coordinate range")
    return int(result)


def mm(value_nm: int) -> Decimal:
    return Decimal(value_nm) / NM_PER_MM
