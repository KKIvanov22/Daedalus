"""Exact, versioned catalog quantity conversions; no inferred source units."""
from decimal import Context, Decimal, localcontext
import re
from types import MappingProxyType
from typing import Literal

Unit = Literal["1", "%", "V", "uV", "mV", "kV", "A", "pA", "nA", "uA", "mA", "W", "uW", "mW", "kW", "Ohm", "uOhm", "mOhm", "kOhm", "MOhm", "F", "pF", "nF", "uF", "mF", "H", "nH", "uH", "mH", "Hz", "kHz", "MHz", "GHz", "s", "ps", "ns", "us", "ms", "m", "nm", "um", "mm", "cm", "in", "mil", "m2", "cm2", "mm2", "um2", "in2", "mil2", "m3", "cm3", "mm3", "um3", "in3", "mil3", "K", "degC", "delta_K", "delta_degC", "K/W", "degC/W", "J", "nJ", "uJ", "mJ", "C", "pC", "nC", "uC", "mC", "USD", "EUR", "GBP", "JPY", "CAD", "AUD", "CHF", "CNY", "dB"]
UnitVersion = Literal["catalog_units/1", "catalog_units/2"]
PREVIOUS_VERSION = "catalog_units/1"
VERSION = "catalog_units/2"
DECIMAL_PATTERN = r"-?(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,18})?"


def _registry(*, extended: bool):
    result = {}
    families = {
        ("ratio", "1"): {"1": "1", "%": "0.01"},
        ("voltage", "V"): {"V": "1", "uV": "0.000001", "mV": "0.001", "kV": "1000"},
        ("current", "A"): {"A": "1", "pA": "0.000000000001", "nA": "0.000000001", "uA": "0.000001", "mA": "0.001"},
        ("power", "W"): {"W": "1", "uW": "0.000001", "mW": "0.001", "kW": "1000"},
        ("resistance", "Ohm"): {"Ohm": "1", "uOhm": "0.000001", "mOhm": "0.001", "kOhm": "1000", "MOhm": "1000000"},
        ("capacitance", "F"): {"F": "1", "pF": "0.000000000001", "nF": "0.000000001", "uF": "0.000001", "mF": "0.001"},
        ("inductance", "H"): {"H": "1", "nH": "0.000000001", "uH": "0.000001", "mH": "0.001"},
        ("frequency", "Hz"): {"Hz": "1", "kHz": "1000", "MHz": "1000000", "GHz": "1000000000"},
        ("time", "s"): {"s": "1", "ps": "0.000000000001", "ns": "0.000000001", "us": "0.000001", "ms": "0.001"},
        ("length", "m"): {"m": "1", "nm": "0.000000001", "um": "0.000001", "mm": "0.001", "cm": "0.01"},
        ("temperature_difference", "delta_K"): {"delta_K": "1", "delta_degC": "1"},
        ("thermal_resistance", "K/W"): {"K/W": "1", "degC/W": "1"},
        ("energy", "J"): {"J": "1", "nJ": "0.000000001", "uJ": "0.000001", "mJ": "0.001"},
        ("charge", "C"): {"C": "1", "pC": "0.000000000001", "nC": "0.000000001", "uC": "0.000001", "mC": "0.001"},
        # A logarithmic ratio is never silently treated as a linear ratio.
        ("logarithmic_ratio", "dB"): {"dB": "1"},
    }
    for (dimension, canonical), units in families.items():
        for name, scale in units.items():
            result[name] = (dimension, canonical, Decimal(scale), Decimal(0))
    result.update(K=("temperature", "K", Decimal(1), Decimal(0)), degC=("temperature", "K", Decimal(1), Decimal("273.15")))
    if extended:
        result.update({
            "in": ("length", "m", Decimal("0.0254"), Decimal(0)),
            "mil": ("length", "m", Decimal("0.0000254"), Decimal(0)),
            "m2": ("area", "m2", Decimal(1), Decimal(0)),
            "cm2": ("area", "m2", Decimal("0.0001"), Decimal(0)),
            "mm2": ("area", "m2", Decimal("0.000001"), Decimal(0)),
            "um2": ("area", "m2", Decimal("0.000000000001"), Decimal(0)),
            "in2": ("area", "m2", Decimal("0.00064516"), Decimal(0)),
            "mil2": ("area", "m2", Decimal("0.00000000064516"), Decimal(0)),
            "m3": ("volume", "m3", Decimal(1), Decimal(0)),
            "cm3": ("volume", "m3", Decimal("0.000001"), Decimal(0)),
            "mm3": ("volume", "m3", Decimal("0.000000001"), Decimal(0)),
            "um3": ("volume", "m3", Decimal("0.000000000000000001"), Decimal(0)),
            "in3": ("volume", "m3", Decimal("0.000016387064"), Decimal(0)),
            "mil3": ("volume", "m3", Decimal("0.000000000000016387064"), Decimal(0)),
        })
        # Currency codes are separate dimensions. No implicit foreign-exchange
        # rate, date, market, or purchasing-power assumption enters a comparison.
        for currency in ("USD", "EUR", "GBP", "JPY", "CAD", "AUD", "CHF", "CNY"):
            result[currency] = (f"currency_{currency}", currency, Decimal(1), Decimal(0))
    return MappingProxyType(result)


UNITS_V1 = _registry(extended=False)
UNITS = _registry(extended=True)


def decimal_text(value: Decimal) -> str:
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def registry(version: UnitVersion = VERSION):
    if version == PREVIOUS_VERSION:
        return UNITS_V1
    if version == VERSION:
        return UNITS
    raise ValueError("Unsupported catalog unit registry version")


def canonical_quantity(value: str, unit: Unit, version: UnitVersion = VERSION) -> dict[str, str]:
    units = registry(version)
    if not isinstance(value, str) or re.fullmatch(DECIMAL_PATTERN, value) is None or not isinstance(unit, str) or unit not in units:
        raise ValueError("Use a bounded decimal string and an explicit supported unit")
    dimension, canonical, scale, offset = units[unit]
    # Independent of caller/global Decimal context. Contract inputs have at
    # most 36 significant digits; this precision retains every supported scale.
    with localcontext(Context(prec=96)):
        number = Decimal(value)*scale+offset
    if not number.is_finite() or dimension == "temperature" and number < 0:
        raise ValueError("Invalid absolute quantity")
    return {"dimension": dimension, "unit": canonical, "value": decimal_text(number)}


def convert_quantity(value: str, source: Unit, target: Unit, version: UnitVersion = VERSION) -> dict[str, str]:
    units = registry(version)
    canonical = canonical_quantity(value, source, version)
    if not isinstance(target, str) or target not in units:
        raise ValueError("Unsupported target unit")
    dimension, _base, scale, offset = units[target]
    if dimension != canonical["dimension"]:
        raise ValueError("Incompatible quantity dimensions")
    with localcontext(Context(prec=96)):
        converted = (Decimal(canonical["value"])-offset)/scale
    return {"dimension": dimension, "unit": target, "value": decimal_text(converted)}
