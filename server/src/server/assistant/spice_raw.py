"""Strict normalization of a single bounded ngspice ASCII result plot."""
from __future__ import annotations

from dataclasses import dataclass
import math

from .spice import GeneratedCircuit, SpiceRunInput


@dataclass(frozen=True)
class SpiceArtifact:
    analysis: str
    solver: str
    axis_name: str
    axis_unit: str
    axis: list[float]
    signals: dict[str, dict]
    circuit_reference: dict | None = None

    def payload(self):
        return {"schema": "spice-artifact/1", "analysis": self.analysis, "solver": self.solver,
                "axis": {"name": self.axis_name, "unit": self.axis_unit, "values": self.axis}, "signals": self.signals,
                **({"circuit_reference": self.circuit_reference} if self.circuit_reference is not None else {})}


def parse_raw(raw: bytes, circuit: GeneratedCircuit, request: SpiceRunInput, *, max_bytes=16*1024*1024, max_points=1000000) -> SpiceArtifact:
    if not raw or len(raw) > max_bytes:
        raise ValueError("Solver output is empty or exceeds its byte budget")
    try:
        lines = iter(raw.decode("ascii").splitlines())
    except UnicodeDecodeError as error:
        raise ValueError("Solver output is not ASCII raw format") from error
    header = {}
    for line in lines:
        if line == "Variables:":
            break
        if ":" not in line:
            raise ValueError("Malformed raw header")
        key, value = line.split(":", 1)
        if key in header or len(line) > 1000:
            raise ValueError("Duplicate or overlong raw header")
        header[key] = value.strip()
        if len(header) > 16:
            raise ValueError("Raw header exceeds its field budget")
    else:
        raise ValueError("Missing variable definitions")
    kind = request.analysis.kind
    expected_plot = {"op": "Operating Point", "tran": "Transient Analysis", "ac": "AC Analysis", "dc": "DC transfer characteristic"}[kind]
    if header.get("Plotname") != expected_plot or header.get("Flags") != ("complex" if kind == "ac" else "real"):
        raise ValueError("Solver plot does not match the requested analysis")
    try:
        variables_count, points = int(header["No. Variables"]), int(header["No. Points"])
    except (KeyError, ValueError) as error:
        raise ValueError("Invalid solver sample dimensions") from error
    expected_count = len(circuit.signals)+(kind != "op")
    if variables_count != expected_count or not 1 <= points <= max_points or kind == "op" and points != 1:
        raise ValueError("Unexpected solver dimensions or sample budget exceeded")
    variables = []
    try:
        for index in range(variables_count):
            fields = next(lines).split()
            if len(fields) < 3 or fields[0] != str(index):
                raise ValueError("Invalid variable index")
            name, unit = fields[1:3]
            if index == 0 and kind != "op":
                valid_axis = {"tran": ("time", "time"), "ac": ("frequency", "frequency"), "dc": ("v(v-sweep)", "voltage")}[kind]
                # Current-source sweeps use i(i-sweep) / current.
                if (name, unit) != valid_axis and not (kind == "dc" and (name, unit) == ("i(i-sweep)", "current")):
                    raise ValueError("Unexpected solver axis")
            elif name not in circuit.signals or {"voltage": "V", "current": "A"}.get(unit) != circuit.signals[name]["unit"]:
                raise ValueError("Solver returned an undeclared signal or wrong unit")
            variables.append((name, unit))
        if len({name for name, _ in variables}) != variables_count or next(lines) != "Values:":
            raise ValueError("Duplicate variables or missing value section")
        axis = []
        signals = {name: {**circuit.signals[name], "real": [], **({"imaginary": []} if kind == "ac" else {})} for index, (name, _) in enumerate(variables) if index or kind == "op"}
        for point in range(points):
            for index, (name, _) in enumerate(variables):
                fields = next(lines).split()
                if index == 0:
                    if len(fields) != 2 or fields[0] != str(point):
                        raise ValueError("Invalid point index")
                    encoded = fields[1]
                else:
                    if len(fields) != 1:
                        raise ValueError("Malformed solver sample")
                    encoded = fields[0]
                parts = encoded.split(",")
                if len(parts) != (2 if kind == "ac" else 1):
                    raise ValueError("Sample does not match real/complex plot flags")
                real = float(parts[0])
                if not math.isfinite(real):
                    raise ValueError("Nonfinite solver sample")
                if index == 0 and kind != "op":
                    # ngspice 44.2's complex raw frequency vector contains an
                    # unused imaginary slot. Only its real frequency is data.
                    if kind == "ac":
                        float(parts[1])  # Validate encoding, discard the nonphysical slot.
                    if axis and real <= axis[-1]:
                        raise ValueError("Solver axis must be strictly increasing")
                    axis.append(real)
                else:
                    signals[name]["real"].append(real)
                    if kind == "ac":
                        imaginary = float(parts[1])
                        if not math.isfinite(imaginary):
                            raise ValueError("Nonfinite complex solver sample")
                        signals[name]["imaginary"].append(imaginary)
        if any(line.strip() for line in lines):
            raise ValueError("Unexpected trailing data or multiple plots")
    except (StopIteration, OverflowError, ValueError) as error:
        raise ValueError("Invalid or incomplete solver raw data: "+str(error)) from error
    if kind == "op":
        axis, axis_name, axis_unit = [0.0], "operating_point", "index"
    else:
        axis_name, raw_unit = variables[0]
        axis_unit = {"time": "s", "frequency": "Hz", "voltage": "V", "current": "A"}[raw_unit]
    return SpiceArtifact(kind, header.get("Command", "unknown"), axis_name, axis_unit, axis, signals, circuit.circuit_reference)
