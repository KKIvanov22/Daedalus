"""Immutable artifact codec, summaries and bounded waveform projections."""
import gzip
import hashlib
import json
import math
import zlib

from .spice_runner import SolverOutcome
from .waveforms import waveform_window


def signal_id(row):
    return f"{row['entity_type']}:{row['id']}:{row['unit']}"


def represented_values(row, representation):
    real = row["real"]
    if representation == "real":
        return real
    imaginary = row.get("imaginary")
    if imaginary is None:
        raise ValueError("Complex representations require an AC result")
    if representation == "imaginary":
        return imaginary
    if representation == "magnitude":
        values = [math.hypot(a, b) for a, b in zip(real, imaginary, strict=True)]
        if not all(math.isfinite(value) for value in values):
            raise ValueError("Magnitude exceeds the numeric range")
        return values
    if representation == "phase_degrees":
        return [math.degrees(math.atan2(b, a)) if a or b else None for a, b in zip(real, imaginary, strict=True)]
    raise ValueError("Unsupported waveform representation")


def artifact_summary(outcome: SolverOutcome):
    artifact = outcome.artifact
    axis = artifact.axis
    rows = []
    for row in artifact.signals.values():
        representation = "magnitude" if artifact.analysis == "ac" else "real"
        values = represented_values(row, representation)
        stats = waveform_window(axis, values, start=axis[0], stop=axis[-1], max_points=4)["summary"]
        rows.append({"signal_id": signal_id(row), "entity_type": row["entity_type"], "id": row["id"], "unit": row["unit"], "representation": representation, "summary": stats,
                     **{key: row[key] for key in ("label", "direction") if key in row}})
    return {"analysis": artifact.analysis, "solver": artifact.solver, "axis": {"name": artifact.axis_name, "unit": artifact.axis_unit, "start": axis[0], "stop": axis[-1], "samples": len(axis), "scale": "log" if artifact.analysis == "ac" else "linear"}, "signals": rows, "warnings": list(outcome.warnings), "provenance": outcome.provenance,
            "limitations": ["Simulated behavior depends on the explicit primitive models and scenario assumptions; these are not physical measurements or verified device ratings."],
            **({"circuit_reference": artifact.circuit_reference} if artifact.circuit_reference is not None else {})}


def encode_artifact(outcome: SolverOutcome, binding: dict, *, max_bytes: int):
    payload = {"schema": "analysis-artifact/1", "data": outcome.artifact.payload(), "binding": binding, "provenance": outcome.provenance, "warnings": list(outcome.warnings), "solver_log_tail": outcome.log_tail}
    raw = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > max_bytes:
        raise ValueError("Artifact exceeds the uncompressed byte budget")
    compressed = gzip.compress(raw, mtime=0)
    if len(compressed) > max_bytes:
        raise ValueError("Artifact exceeds the compressed byte budget")
    return compressed, len(raw), hashlib.sha256(compressed).hexdigest()


def decode_artifact(compressed: bytes, *, sha256: str, uncompressed_bytes: int, max_bytes: int):
    if not 0 < len(compressed) <= max_bytes or not 0 < uncompressed_bytes <= max_bytes or hashlib.sha256(compressed).hexdigest() != sha256:
        raise ValueError("Artifact size or integrity check failed")
    decoder = zlib.decompressobj(16+zlib.MAX_WBITS)
    try:
        raw = decoder.decompress(compressed, uncompressed_bytes+1)
        if len(raw) != uncompressed_bytes or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError("Artifact decompression bounds or framing mismatch")
        def reject_constant(value):
            raise ValueError("Nonfinite artifact value")
        payload = json.loads(raw, parse_constant=reject_constant)
    except (zlib.error, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError("Invalid artifact encoding") from error
    if not isinstance(payload, dict) or payload.get("schema") != "analysis-artifact/1" or not isinstance(payload.get("data"), dict) or payload["data"].get("schema") != "spice-artifact/1":
        raise ValueError("Unsupported artifact schema")
    return payload


def artifact_window(payload, *, selected_signal: str, start: float, stop: float, max_points: int, representation: str):
    if type(max_points) is not int or not 4 <= max_points <= 10000 or not all(math.isfinite(value) for value in (start, stop)) or start > stop:
        raise ValueError("Invalid waveform window or point budget")
    data = payload["data"]
    row = next((item for item in data["signals"].values() if signal_id(item) == selected_signal), None)
    if row is None:
        raise ValueError("Signal does not belong to this analysis artifact")
    values = represented_values(row, representation)
    axis = data["axis"]["values"]
    # Zero complex amplitude has undefined phase. Preserve gaps explicitly;
    # never replace undefined phase by a fictitious zero-degree measurement.
    if representation == "phase_degrees":
        finite_pairs = [(x, value) for x, value in zip(axis, values, strict=True) if value is not None]
        undefined = [x for x, value in zip(axis, values, strict=True) if value is None and start <= x <= stop]
        if not finite_pairs:
            window = {"points": [], "samples_in_window": 0, "downsampled": False, "summary": None, "requested_window": [start, stop]}
        else:
            x, y = zip(*finite_pairs, strict=True)
            window = waveform_window(x, y, start=start, stop=stop, max_points=max_points)
        # Bound missing-value coordinates as well as numeric samples.
        window.update(undefined_phase_samples=len(undefined), undefined_phase_x=undefined[:max_points], undefined_phase_complete=len(undefined) <= max_points)
        if window["summary"]:
            window["summary"].pop("sample_mean", None)
            window["summary"].pop("sample_rms", None)
            window["summary"]["aggregation"] = "Wrapped phase extrema; circular mean is not evaluated."
        window["connect_points"] = False
    else:
        window = waveform_window(axis, values, start=start, stop=stop, max_points=max_points)
    return {"signal_id": selected_signal, "entity_type": row["entity_type"], "id": row["id"], "unit": "degrees" if representation == "phase_degrees" else row["unit"], "representation": representation,
            "axis_unit": data["axis"]["unit"], "axis_scale": "log" if data["analysis"] == "ac" else "linear", **window,
            **{key: row[key] for key in ("label", "direction") if key in row},
            **({"circuit_reference": data["circuit_reference"]} if "circuit_reference" in data else {})}
