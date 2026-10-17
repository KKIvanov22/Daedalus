"""Deterministic DC operating-point analysis for canonical PCB netlists.

The solver intentionally consumes the persisted board model, not canvas state.  It
is small by design, dependency-free, and reports unsupported devices explicitly
instead of inventing electrical behaviour.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
import re
import uuid

from .board import Board, ComponentDefinition, ComponentInstance


@dataclass(frozen=True, slots=True)
class SimulationDiagnostic:
    severity: str
    code: str
    message: str
    entity_ids: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class NodeMeasurement:
    net_id: uuid.UUID
    voltage_v: float


@dataclass(frozen=True, slots=True)
class BranchMeasurement:
    component_id: uuid.UUID
    reference: str
    model: str
    positive_net_id: uuid.UUID
    negative_net_id: uuid.UUID
    current_a: float
    power_w: float


@dataclass(frozen=True, slots=True)
class SimulationResult:
    status: str
    diagnostics: tuple[SimulationDiagnostic, ...]
    reference_net_id: uuid.UUID | None = None
    nodes: tuple[NodeMeasurement, ...] = ()
    branches: tuple[BranchMeasurement, ...] = ()


_VALUE = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)\s*([pnumkKMGT]?)\s*(?:ohm|Ω|v|volt(?:s)?|a)?$", re.I)
_SCALE = {"": 1.0, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "g": 1e9, "G": 1e9, "t": 1e12, "T": 1e12}


def parse_engineering_value(value: str) -> float | None:
    match = _VALUE.fullmatch(value.strip())
    if not match:
        return None
    result = float(match.group(1)) * _SCALE[match.group(2)]
    return result if isfinite(result) else None


def _model(instance: ComponentInstance, generic_type: str) -> str:
    # A project library can opt into a primitive without requiring a frontend
    # release. Built-in generic types are the trusted defaults.
    return instance.properties.get("simulation_model", generic_type).strip().lower()


def _terminal_nets(definition: ComponentDefinition, component_id: uuid.UUID, assignments: dict[tuple[uuid.UUID, uuid.UUID], set[uuid.UUID]]) -> list[uuid.UUID | None]:
    result = []
    for pin in definition.pins:
        nets = assignments.get((component_id, pin.id), set())
        result.append(next(iter(nets)) if len(nets) == 1 else None)
    return result


def _solve(matrix: list[list[float]], rhs: list[float]) -> list[float] | None:
    size = len(rhs)
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(matrix[row][column]))
        if abs(matrix[pivot][column]) < 1e-12:
            return None
        if pivot != column:
            matrix[column], matrix[pivot] = matrix[pivot], matrix[column]
            rhs[column], rhs[pivot] = rhs[pivot], rhs[column]
        divisor = matrix[column][column]
        for item in range(column, size):
            matrix[column][item] /= divisor
        rhs[column] /= divisor
        for row in range(size):
            if row == column:
                continue
            factor = matrix[row][column]
            if factor == 0:
                continue
            for item in range(column, size):
                matrix[row][item] -= factor * matrix[column][item]
            rhs[row] -= factor * rhs[column]
    return rhs


def simulate_dc(board: Board) -> SimulationResult:
    diagnostics: list[SimulationDiagnostic] = []
    definitions = {item.id: item for item in board.component_definitions}
    assignments: dict[tuple[uuid.UUID, uuid.UUID], set[uuid.UUID]] = {}
    for terminal in board.terminals:
        if terminal.net_id is not None:
            assignments.setdefault((terminal.component_id, terminal.pin_id), set()).add(terminal.net_id)
    components: list[tuple[ComponentInstance, str, list[uuid.UUID | None]]] = []
    ground_nets: set[uuid.UUID] = set()
    for component in board.components:
        definition = definitions.get(component.definition_id)
        if definition is None or not component.fitted:
            continue
        model = _model(component, definition.generic_type)
        nets = _terminal_nets(definition, component.id, assignments)
        if any(len(assignments.get((component.id, pin.id), ())) > 1 for pin in definition.pins):
            diagnostics.append(SimulationDiagnostic("error", "conflicting_pin_nets", f"{component.reference} has internally connected pads assigned to different nets.", (component.id,)))
        components.append((component, model, nets))
        if model in {"ground", "gnd", "reference"}:
            if len(nets) != 1 or nets[0] is None:
                diagnostics.append(SimulationDiagnostic("error", "invalid_ground", f"{component.reference} must connect to exactly one net.", (component.id,)))
            else:
                ground_nets.add(nets[0])

    if not ground_nets:
        diagnostics.append(SimulationDiagnostic("error", "missing_reference", "Add a Ground/reference component and connect it to the circuit return net."))
    elif len(ground_nets) > 1:
        diagnostics.append(SimulationDiagnostic("error", "multiple_references", "Ground/reference components must resolve to one common net.", tuple(ground_nets)))
    if any(item.severity == "error" for item in diagnostics):
        return SimulationResult("blocked", tuple(diagnostics))
    reference = next(iter(ground_nets))

    resistor_parts: list[tuple[ComponentInstance, uuid.UUID, uuid.UUID, float]] = []
    source_parts: list[tuple[ComponentInstance, uuid.UUID, uuid.UUID, float]] = []
    used_nets: set[uuid.UUID] = {reference}
    for component, model, nets in components:
        if model in {"ground", "gnd", "reference", "connector", "header", "testpoint"}:
            continue
        if model in {"capacitor", "inductor"}:
            diagnostics.append(SimulationDiagnostic("warning", "dc_open_component", f"{component.reference} ({model}) is treated as an open circuit in DC operating-point analysis.", (component.id,)))
            continue
        if model not in {"resistor", "voltage_source", "dc_voltage_source", "vsource"}:
            diagnostics.append(SimulationDiagnostic("warning", "unsupported_model", f"{component.reference} uses unsupported simulation model '{model}'.", (component.id,)))
            continue
        if len(nets) != 2 or nets[0] is None or nets[1] is None:
            diagnostics.append(SimulationDiagnostic("error", "unconnected_simulation_pin", f"{component.reference} needs two connected pins for DC analysis.", (component.id,)))
            continue
        value = parse_engineering_value(component.properties.get("dc_value", component.value))
        if value is None or value <= 0:
            unit = "voltage" if model in {"voltage_source", "dc_voltage_source", "vsource"} else "resistance"
            diagnostics.append(SimulationDiagnostic("error", "invalid_component_value", f"{component.reference} needs a positive {unit} value (for example 5V or 1k).", (component.id,)))
            continue
        positive, negative = nets[0], nets[1]
        used_nets.update((positive, negative))
        if model == "resistor":
            resistor_parts.append((component, positive, negative, value))
        else:
            source_parts.append((component, positive, negative, value))
    if not source_parts:
        diagnostics.append(SimulationDiagnostic("error", "missing_source", "Add and connect a DC voltage source before running the circuit."))
    if any(item.severity == "error" for item in diagnostics):
        return SimulationResult("blocked", tuple(diagnostics), reference)

    node_ids = sorted((net_id for net_id in used_nets if net_id != reference), key=str)
    node_index = {net_id: index for index, net_id in enumerate(node_ids)}
    size = len(node_ids) + len(source_parts)
    matrix = [[0.0 for _ in range(size)] for _ in range(size)]
    rhs = [0.0 for _ in range(size)]
    def node(net_id: uuid.UUID) -> int | None:
        return node_index.get(net_id)
    for _, positive, negative, resistance in resistor_parts:
        conductance = 1.0 / resistance
        p, n = node(positive), node(negative)
        if p is not None: matrix[p][p] += conductance
        if n is not None: matrix[n][n] += conductance
        if p is not None and n is not None:
            matrix[p][n] -= conductance; matrix[n][p] -= conductance
    for offset, (_, positive, negative, voltage) in enumerate(source_parts):
        branch = len(node_ids) + offset; p, n = node(positive), node(negative)
        if p is not None: matrix[p][branch] += 1.0; matrix[branch][p] += 1.0
        if n is not None: matrix[n][branch] -= 1.0; matrix[branch][n] -= 1.0
        rhs[branch] = voltage
    solution = _solve(matrix, rhs)
    if solution is None:
        diagnostics.append(SimulationDiagnostic("error", "singular_circuit", "The circuit has a floating or contradictory DC path; check ground and return connections."))
        return SimulationResult("failed", tuple(diagnostics), reference)
    voltage = lambda net_id: 0.0 if net_id == reference else solution[node_index[net_id]]
    nodes = [NodeMeasurement(reference, 0.0)] + [NodeMeasurement(net_id, voltage(net_id)) for net_id in node_ids]
    branches: list[BranchMeasurement] = []
    for component, positive, negative, resistance in resistor_parts:
        current = (voltage(positive) - voltage(negative)) / resistance
        branches.append(BranchMeasurement(component.id, component.reference, "resistor", positive, negative, current, current * (voltage(positive) - voltage(negative))))
    for offset, (component, positive, negative, _) in enumerate(source_parts):
        current = solution[len(node_ids) + offset]
        branches.append(BranchMeasurement(component.id, component.reference, "voltage_source", positive, negative, current, current * (voltage(positive) - voltage(negative))))
    return SimulationResult("completed", tuple(diagnostics), reference, tuple(nodes), tuple(branches))
