"""Typed SPICE input and canonical-pin netlist generation.

Only generated primitive statements and numeric values reach the simulator.
References, values, properties, notes and filenames from a board are never
interpolated into executable SPICE text. Device models are explicit hypotheses.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Annotated, Literal
import uuid

from pydantic import Field, StringConstraints, model_validator

from server.domain.board import Board
from .dcp import DcpModel

SI = Annotated[float, Field(strict=True, ge=-1e12, le=1e12)]
PositiveSI = Annotated[float, Field(strict=True, gt=0, le=1e12)]
NonnegativeSI = Annotated[float, Field(strict=True, ge=0, le=1e12)]
SourceNote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
NETLIST_VERSION = "canonical-spice/1"


class DcWave(DcpModel):
    kind: Literal["dc"]
    value: SI


class PulseWave(DcpModel):
    kind: Literal["pulse"]
    initial: SI
    pulsed: SI
    delay_s: NonnegativeSI
    rise_s: PositiveSI
    fall_s: PositiveSI
    width_s: PositiveSI
    period_s: PositiveSI

    @model_validator(mode="after")
    def period_contains_pulse(self):
        if self.rise_s + self.fall_s + self.width_s > self.period_s:
            raise ValueError("Pulse period must contain its rise, width and fall")
        return self


class SineWave(DcpModel):
    kind: Literal["sine"]
    offset: SI
    amplitude: NonnegativeSI
    frequency_hz: PositiveSI
    delay_s: NonnegativeSI
    damping_per_s: NonnegativeSI
    phase_deg: SI


Wave = Annotated[DcWave | PulseWave | SineWave, Field(discriminator="kind")]


class PinBinding(DcpModel):
    component_id: uuid.UUID
    positive_pin_id: uuid.UUID
    negative_pin_id: uuid.UUID
    source_note: SourceNote

    @model_validator(mode="after")
    def distinct_pins(self):
        if self.positive_pin_id == self.negative_pin_id:
            raise ValueError("A two-terminal primitive needs distinct logical pins")
        return self


class ResistorModel(PinBinding):
    model: Literal["resistor"]
    resistance_ohm: PositiveSI


class CapacitorModel(PinBinding):
    model: Literal["capacitor"]
    capacitance_f: PositiveSI


class InductorModel(PinBinding):
    model: Literal["inductor"]
    inductance_h: PositiveSI


class VoltageSourceModel(PinBinding):
    model: Literal["voltage_source"]
    waveform_v: Wave
    ac_magnitude_v: NonnegativeSI = 0
    ac_phase_deg: SI = 0


class CurrentSourceModel(PinBinding):
    model: Literal["current_source"]
    waveform_a: Wave
    ac_magnitude_a: NonnegativeSI = 0
    ac_phase_deg: SI = 0


Element = Annotated[ResistorModel | CapacitorModel | InductorModel | VoltageSourceModel | CurrentSourceModel, Field(discriminator="model")]


class ExcludedDevice(DcpModel):
    component_id: uuid.UUID
    reason: SourceNote


class SpiceCircuitInput(DcpModel):
    schema_version: Literal["spice/1"] = "spice/1"
    reference_net_id: uuid.UUID
    elements: Annotated[list[Element], Field(min_length=1, max_length=2000)]
    excluded_devices: Annotated[list[ExcludedDevice], Field(max_length=2000)] = Field(default_factory=list)
    observe_net_ids: Annotated[list[uuid.UUID], Field(max_length=32)] = Field(default_factory=list)
    observe_voltage_source_ids: Annotated[list[uuid.UUID], Field(max_length=32)] = Field(default_factory=list)
    scope_component_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=2000)] | None = None
    boundary_assumptions: SourceNote | None = None

    @model_validator(mode="after")
    def unique_and_observed(self):
        ids = [row.component_id for row in (*self.elements, *self.excluded_devices)]
        if len(ids) != len(set(ids)):
            raise ValueError("Each component must have exactly one model or explicit exclusion")
        if not self.observe_net_ids and not self.observe_voltage_source_ids:
            raise ValueError("Choose at least one voltage or source-current observation")
        for observations in (self.observe_net_ids, self.observe_voltage_source_ids):
            if len(observations) != len(set(observations)):
                raise ValueError("Duplicate observations are not allowed")
        if self.scope_component_ids is not None:
            if len(self.scope_component_ids) != len(set(self.scope_component_ids)) or self.boundary_assumptions is None:
                raise ValueError("A subcircuit scope needs unique component IDs and explicit boundary assumptions")
        return self


class OperatingPoint(DcpModel):
    kind: Literal["op"]


class Transient(DcpModel):
    kind: Literal["tran"]
    step_s: PositiveSI
    stop_s: PositiveSI
    start_s: NonnegativeSI = 0

    @model_validator(mode="after")
    def bounded_window(self):
        if not self.start_s < self.stop_s or self.step_s > self.stop_s or self.stop_s / self.step_s > 250000:
            raise ValueError("Transient requires 0 <= start < stop and at most 250000 nominal steps")
        return self


class AcAnalysis(DcpModel):
    kind: Literal["ac"]
    start_hz: PositiveSI
    stop_hz: PositiveSI
    points_per_decade: Annotated[int, Field(strict=True, ge=1, le=1000)]

    @model_validator(mode="after")
    def increasing_frequency(self):
        if self.stop_hz <= self.start_hz or math.log10(self.stop_hz / self.start_hz)*self.points_per_decade > 250000:
            raise ValueError("AC requires increasing frequency and at most 250000 nominal points")
        return self


class DcSweep(DcpModel):
    kind: Literal["dc"]
    source_component_id: uuid.UUID
    start: SI
    stop: SI
    step: PositiveSI

    @model_validator(mode="after")
    def bounded_sweep(self):
        if self.stop <= self.start or (self.stop-self.start)/self.step > 250000:
            raise ValueError("DC sweep requires increasing bounds and at most 250000 nominal points")
        return self


Analysis = Annotated[OperatingPoint | Transient | AcAnalysis | DcSweep, Field(discriminator="kind")]


class SpiceRunInput(DcpModel):
    analysis: Analysis


@dataclass(frozen=True)
class GeneratedCircuit:
    text: str
    signals: dict[str, dict]
    node_ids: dict[str, str]
    element_ids: dict[str, str]
    warnings: tuple[str, ...]
    circuit_reference: dict | None = None


def _number(value: float) -> str:
    return format(value, ".17g")


def _wave(value: Wave) -> str:
    if isinstance(value, DcWave):
        return "DC " + _number(value.value)
    if isinstance(value, PulseWave):
        return "PULSE("+" ".join(_number(item) for item in (value.initial, value.pulsed, value.delay_s, value.rise_s, value.fall_s, value.width_s, value.period_s))+")"
    return "SIN("+" ".join(_number(item) for item in (value.offset, value.amplitude, value.frequency_hz, value.delay_s, value.damping_per_s, value.phase_deg))+")"


def generate_netlist(board: Board, circuit: SpiceCircuitInput, request: SpiceRunInput) -> GeneratedCircuit:
    components = {row.id: row for row in board.components}
    definitions = {row.id: row for row in board.component_definitions}
    nets = {row.id for row in board.nets}
    net_labels = {row.id: row.name for row in board.nets}
    if circuit.reference_net_id not in nets:
        raise ValueError("Reference net does not belong to the pinned board")
    specified = {row.component_id for row in (*circuit.elements, *circuit.excluded_devices)}
    fitted = {row.id for row in board.components if row.fitted}
    if circuit.scope_component_ids is not None:
        scope = set(circuit.scope_component_ids)
        if not scope <= fitted:
            raise ValueError("Subcircuit scope contains foreign or unfitted devices")
        fitted = scope
    if specified != fitted:
        missing = sorted(str(item) for item in fitted-specified)
        foreign = sorted(str(item) for item in specified-fitted)
        raise ValueError(f"Every fitted device needs a model or explicit exclusion; missing={missing[:20]}, invalid={foreign[:20]}")
    assignments = {}
    for terminal in board.terminals:
        if terminal.net_id is not None:
            assignments.setdefault((terminal.component_id, terminal.pin_id), set()).add(terminal.net_id)
    nodes = {circuit.reference_net_id: "0"}
    resolved = {}
    for row in circuit.elements:
        definition = definitions.get(components[row.component_id].definition_id)
        if definition is None:
            raise ValueError("A modeled component has no definition")
        pin_ids = {pin.id for pin in definition.pins}
        if {row.positive_pin_id, row.negative_pin_id} != pin_ids:
            raise ValueError("A primitive model must cover exactly the component's two logical pins")
        pair = []
        for pin in (row.positive_pin_id, row.negative_pin_id):
            assigned = assignments.get((row.component_id, pin), set())
            if len(assigned) != 1 or not assigned <= nets:
                raise ValueError("Every modeled logical pin must resolve to exactly one existing net")
            pair.append(next(iter(assigned)))
        if pair[0] == pair[1]:
            raise ValueError("A primitive's two pins must not resolve to the same net")
        resolved[row.component_id] = pair
        for net_id in pair:
            nodes.setdefault(net_id, "n"+str(len(nodes)))
    if not any(circuit.reference_net_id in pair for pair in resolved.values()):
        raise ValueError("Reference net is not connected to a modeled primitive")
    symbols = {}
    statements = ["Daedalus generated circuit "+NETLIST_VERSION]
    source_count = 0
    for index, row in enumerate(circuit.elements):
        prefix = {"resistor": "r", "capacitor": "c", "inductor": "l", "voltage_source": "v", "current_source": "i"}[row.model]
        symbol = prefix+str(index+1)
        symbols[row.component_id] = symbol
        positive, negative = (nodes[key] for key in resolved[row.component_id])
        if isinstance(row, ResistorModel):
            value = _number(row.resistance_ohm)
        elif isinstance(row, CapacitorModel):
            value = _number(row.capacitance_f)
        elif isinstance(row, InductorModel):
            value = _number(row.inductance_h)
        else:
            source_count += 1
            waveform = row.waveform_v if isinstance(row, VoltageSourceModel) else row.waveform_a
            ac = row.ac_magnitude_v if isinstance(row, VoltageSourceModel) else row.ac_magnitude_a
            value = _wave(waveform)+" AC "+_number(ac)+" "+_number(row.ac_phase_deg)
        statements.append(f"{symbol} {positive} {negative} {value}")
    if not source_count:
        raise ValueError("Circuit needs an explicit independent excitation source")
    signals = {}
    for net_id in circuit.observe_net_ids:
        if net_id not in nodes:
            raise ValueError("Observed net is outside the modeled circuit")
        if net_id == circuit.reference_net_id:
            raise ValueError("Reference voltage is defined as zero; choose a non-reference voltage or source-current observation")
        signals[f"v({nodes[net_id]})"] = {"entity_type": "net", "id": str(net_id), "label": net_labels[net_id], "unit": "V"}
    for component_id in circuit.observe_voltage_source_ids:
        row = next((item for item in circuit.elements if item.component_id == component_id), None)
        if not isinstance(row, VoltageSourceModel):
            raise ValueError("Current observations require a modeled voltage source")
        signals[f"i({symbols[component_id]})"] = {"entity_type": "component", "id": str(component_id), "label": components[component_id].reference, "unit": "A", "direction": "positive pin into source"}
    statements.append(".save "+" ".join(signals))
    analysis = request.analysis
    if isinstance(analysis, OperatingPoint):
        statements.append(".op")
    elif isinstance(analysis, Transient):
        statements.append(".tran "+" ".join(_number(item) for item in (analysis.step_s, analysis.stop_s, analysis.start_s, analysis.step_s)))
    elif isinstance(analysis, AcAnalysis):
        if not any(isinstance(row, VoltageSourceModel) and row.ac_magnitude_v > 0 or isinstance(row, CurrentSourceModel) and row.ac_magnitude_a > 0 for row in circuit.elements):
            raise ValueError("AC analysis needs an explicitly nonzero AC excitation")
        statements.append(f".ac dec {analysis.points_per_decade} {_number(analysis.start_hz)} {_number(analysis.stop_hz)}")
    else:
        row = next((item for item in circuit.elements if item.component_id == analysis.source_component_id), None)
        if not isinstance(row, (VoltageSourceModel, CurrentSourceModel)):
            raise ValueError("DC sweep target must be a modeled independent source")
        statements.append(f".dc {symbols[row.component_id]} {_number(analysis.start)} {_number(analysis.stop)} {_number(analysis.step)}")
    statements.append(".end")
    warnings = ["Primitive values and model choices are user-supplied assumptions, not verified device models.", "Logical connectivity is simulated; copper parasitics, tolerances and unmodeled device behavior are not inferred."]
    if circuit.excluded_devices:
        warnings.append("Explicit device exclusions make this a partial circuit model; excluded-device loading and behavior are absent.")
    if circuit.scope_component_ids is not None:
        warnings.append("Explicit subcircuit scope: devices outside the scope are absent; boundary/loading assumptions must be validated independently.")
    return GeneratedCircuit("\n".join(statements)+"\n", signals, {str(key): value for key, value in nodes.items()}, {str(key): value for key, value in symbols.items()}, tuple(warnings),
                            {"id": str(circuit.reference_net_id), "label": net_labels[circuit.reference_net_id]})
