"""Deterministic scenario calculations. No ratings or operating inputs inferred.

Scenario values are user assertions, not verified component specifications. The
model may select a saved scenario, but cannot create one through its tool API.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Annotated, Literal
import uuid

from pydantic import Field, StringConstraints, model_validator

from server.domain.board import Board
from .dcp import DcpModel
from .spice import SpiceCircuitInput, SpiceRunInput, generate_netlist

ENGINE_VERSION = "scenario-calculators/1"
THERMAL_REFERENCE = "https://www.ti.com/lit/an/spra953d/spra953d.pdf"
Nonnegative = Annotated[float, Field(strict=True, ge=0, le=1e12)]
Positive = Annotated[float, Field(strict=True, gt=0, le=1e12)]
Voltage = Annotated[float, Field(strict=True, ge=-1e9, le=1e9)]
Temperature = Annotated[float, Field(strict=True, ge=-273.15, le=1e5)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ThermalInput(DcpModel):
    ambient_c: Temperature
    theta_ja_c_per_w: Positive
    # This is a scenario threshold. A later verified-spec binding may supply
    # a device rating; arbitrary user text never becomes verified provenance.
    junction_threshold_c: Temperature | None = None
    conditions: Note


class LinearRegulatorInput(DcpModel):
    model: Literal["linear_regulator"]
    input_v: Voltage
    output_v: Voltage
    output_current_a: Nonnegative
    ground_current_a: Nonnegative

    @model_validator(mode="after")
    def operating_region(self):
        if self.input_v < self.output_v or self.output_v < 0:
            raise ValueError("Linear regulator estimate requires input_v >= output_v >= 0")
        return self


class ResistorInput(DcpModel):
    model: Literal["resistor"]
    resistance_ohm: Positive
    current_a: Annotated[float, Field(strict=True, ge=-1e9, le=1e9)]


class DissipationInput(DcpModel):
    model: Literal["specified_dissipation"]
    power_w: Nonnegative


PowerInput = Annotated[LinearRegulatorInput | ResistorInput | DissipationInput, Field(discriminator="model")]


class ComponentOperatingPoint(DcpModel):
    component_id: uuid.UUID
    power: PowerInput | None = None
    thermal: ThermalInput | None = None
    source_note: Note


class TraceOperatingPoint(DcpModel):
    trace_id: uuid.UUID
    current_a: Annotated[float, Field(strict=True, ge=-1e9, le=1e9)]
    # Material resistivity at the stated conductor temperature, explicitly
    # supplied. No implicit annealed-copper or 20-degree assumption.
    resistivity_ohm_m: Annotated[float, Field(strict=True, gt=0, le=1)]
    conductor_temperature_c: Temperature
    copper_thickness_nm: Annotated[int, Field(strict=True, gt=0, le=100000000)] | None = None
    source_note: Note


class ScenarioInput(DcpModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    description: Annotated[str, Field(max_length=4000)] = ""
    components: Annotated[list[ComponentOperatingPoint], Field(max_length=200)] = Field(default_factory=list)
    traces: Annotated[list[TraceOperatingPoint], Field(max_length=200)] = Field(default_factory=list)
    spice: SpiceCircuitInput | None = None

    @model_validator(mode="after")
    def unique_targets(self):
        for rows, key in ((self.components, "component_id"), (self.traces, "trace_id")):
            ids = [getattr(row, key) for row in rows]
            if len(ids) != len(set(ids)):
                raise ValueError("Scenario has duplicate targets")
        if not self.name.strip() or not (self.components or self.traces or self.spice):
            raise ValueError("Scenario needs a name and at least one operating point")
        return self


def scenario_digest(scenario: ScenarioInput) -> str:
    return hashlib.sha256(json.dumps(scenario_payload(scenario), sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def scenario_payload(scenario: ScenarioInput) -> dict:
    # Preserve hashes and duplicate-request semantics for existing scenarios.
    # The optional extension has its own explicit spice/1 schema version.
    return scenario.model_dump(mode="json", exclude={"spice"} if scenario.spice is None else set())


def validate_targets(board: Board, scenario: ScenarioInput):
    if scenario.spice is not None:
        generate_netlist(board, scenario.spice, SpiceRunInput(analysis={"kind": "op"}))
    components = {row.id: row for row in board.components}
    traces = {row.id: row for row in board.traces}
    for row in scenario.components:
        if row.component_id not in components:
            raise ValueError("Scenario component does not belong to the pinned board")
        if not components[row.component_id].fitted:
            raise ValueError("Scenario targets an unfitted component")
    for row in scenario.traces:
        if row.trace_id not in traces:
            raise ValueError("Scenario trace does not belong to the pinned board")


def power_estimate(value: PowerInput) -> dict:
    if isinstance(value, LinearRegulatorInput):
        load_loss = (value.input_v - value.output_v) * value.output_current_a
        ground_loss = value.input_v * value.ground_current_a
        return {"dissipation_w": load_loss + ground_loss, "load_loss_w": load_loss, "ground_loss_w": ground_loss,
                "delivered_output_w": value.output_v * value.output_current_a,
                "formula": "(input_v-output_v)*output_current_a + input_v*ground_current_a",
                "limitations": ["Steady-state linear-regulator model; does not evaluate dropout, reverse current, startup or switching regulators."]}
    if isinstance(value, ResistorInput):
        return {"dissipation_w": value.current_a ** 2 * value.resistance_ohm,
                "formula": "current_a^2 * resistance_ohm", "limitations": ["Resistance and current are scenario inputs; temperature dependence is not inferred."]}
    return {"dissipation_w": value.power_w, "formula": "specified scenario dissipation", "limitations": ["Dissipation supplied by the user; not independently solved or measured."]}


def analyze_components(board: Board, scenario: ScenarioInput, targets: list[str], *, thermal=False) -> dict:
    validate_targets(board, scenario)
    return _analyze_components_validated(board,scenario,targets,thermal=thermal)


def _analyze_components_validated(board: Board, scenario: ScenarioInput, targets: list[str], *, thermal=False) -> dict:
    """Internal batch path; the caller validates the whole scenario once."""
    components = {str(row.id): row for row in board.components}
    points = {str(row.component_id): row for row in scenario.components}
    if not targets or len(targets) > 200 or len(set(targets)) != len(targets):
        raise ValueError("Provide 1 to 200 unique component IDs")
    rows = []
    for target in targets:
        if target not in components:
            raise ValueError("Component does not belong to the pinned board")
        row = {"component_id": target, "reference": components[target].reference, "status": "insufficient_inputs", "missing_inputs": []}
        point = points.get(target)
        if point is None or point.power is None:
            row["missing_inputs"].append("component power operating point")
        else:
            row.update(power_estimate(point.power))
            row["inputs"] = point.model_dump(mode="json")
            row["status"] = "estimated"
        if thermal:
            if point is None or point.thermal is None:
                row["missing_inputs"].append("ambient_c and applicable theta_ja_c_per_w with conditions")
            elif point.power is not None:
                inputs = point.thermal
                junction = inputs.ambient_c + row["dissipation_w"] * inputs.theta_ja_c_per_w
                row.update(junction_estimate_c=junction, temperature_rise_c=junction-inputs.ambient_c,
                           thermal_formula="ambient_c + dissipation_w * theta_ja_c_per_w",
                           thermal_limit_status="not_evaluated", scenario_threshold_status="not_evaluated")
                if inputs.junction_threshold_c is not None:
                    row["scenario_threshold_status"] = "exceeded" if junction > inputs.junction_threshold_c else "within"
                    row["scenario_threshold_margin_c"] = inputs.junction_threshold_c-junction
                row["limitations"].extend(["Theta-JA depends on board copper, enclosure, airflow and neighboring heat sources; applicability is a user assertion.", "Steady-state estimate; no transient or spatial thermal solve. A scenario threshold is not a verified device rating."])
                row["method_reference"] = THERMAL_REFERENCE
        if row["missing_inputs"]:
            row["status"] = "insufficient_inputs"
        rows.append(row)
    return {"results": rows, "engine_version": ENGINE_VERSION, "scenario_sha256": scenario_digest(scenario),
            "input_provenance": "user_supplied_unverified", "complete": all(row["status"] == "estimated" for row in rows),
            "limitations": ["Only requested components and supplied operating points were evaluated. This is not a complete board power budget."]}


def analyze_trace(board: Board, scenario: ScenarioInput, target: str) -> dict:
    validate_targets(board, scenario)
    return _analyze_trace_validated(board,scenario,target)


def _analyze_trace_validated(board: Board, scenario: ScenarioInput, target: str) -> dict:
    """Internal batch path; the caller validates the whole scenario once."""
    trace = next((row for row in board.traces if str(row.id) == target), None)
    if trace is None:
        raise ValueError("Trace does not belong to the pinned board")
    point = next((row for row in scenario.traces if str(row.trace_id) == target), None)
    layer = board.layer(trace.layer_id)
    thickness = point.copper_thickness_nm if point else None
    thickness_source = "scenario"
    if thickness is None and layer is not None:
        thickness = layer.copper_thickness_nm
        thickness_source = "saved_stackup"
    missing = []
    if point is None:
        missing.append("trace current and resistivity at conductor temperature")
    if thickness is None or thickness <= 0:
        missing.append("positive copper thickness")
    if trace.width_nm <= 0 or not trace.segments:
        missing.append("positive width and nonempty trace geometry")
    if len(trace.segments) > 10000:
        missing.append("trace geometry within the 10000-segment analysis bound")
    elif trace.segments:
        # Series resistance needs one ordered, non-self-intersecting path.
        continuous = all(first.end == second.start for first, second in zip(trace.segments, trace.segments[1:]))
        nonzero = all(segment.start != segment.end for segment in trace.segments)
        from shapely.geometry import LineString
        coordinates = [(trace.segments[0].start.x, trace.segments[0].start.y), *[(segment.end.x, segment.end.y) for segment in trace.segments]]
        if not continuous or not nonzero or not LineString(coordinates).is_simple:
            missing.append("continuous non-self-intersecting ordered trace path")
    length_m = math.fsum(math.hypot(segment.end.x-segment.start.x, segment.end.y-segment.start.y) * 1e-9 for segment in trace.segments)
    if length_m == 0:
        missing.append("nonzero trace length")
    result = {"trace_id": target, "net_id": str(trace.net_id), "layer_id": str(trace.layer_id),
              "engine_version": ENGINE_VERSION, "scenario_sha256": scenario_digest(scenario), "missing_inputs": missing,
              "length_m": length_m, "width_m": trace.width_nm*1e-9, "copper_thickness_nm": thickness,
              "thickness_source": thickness_source if thickness is not None else None,
              "current_capacity_status": "not_evaluated", "impedance_status": "not_evaluated",
              "limitations": ["Uniform rectangular conductor model; excludes pads, vias, contact resistance, etch variation, self-heating and parallel paths.", "Voltage drop is along the specified current direction. No safe-current or controlled-impedance claim is made."]}
    if missing:
        return {**result, "status": "insufficient_inputs"}
    resistance = point.resistivity_ohm_m * length_m / (trace.width_nm*1e-9*thickness*1e-9)
    return {**result, "status": "estimated", "inputs": point.model_dump(mode="json"), "input_provenance": "user_supplied_unverified",
            "resistance_ohm": resistance, "voltage_drop_v": point.current_a*resistance,
            "dissipation_w": point.current_a**2*resistance, "formula": "R=rho*length/(width*thickness); V=I*R; P=I^2*R"}
