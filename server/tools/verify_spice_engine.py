"""Exercise actual ngspice against canonical RC fixtures in the analysis image.

Run in a network-disabled, read-only container with /tmp as bounded tmpfs.
Uses no provider, database, credentials or fabricated solver results.
"""
import asyncio
from copy import deepcopy
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import uuid

from server.assistant.spice import SpiceCircuitInput, SpiceRunInput, generate_netlist
from server.assistant.spice_runner import SolverError, SolverLimits, solve_generated
from server.domain.commands import apply_operations
from server.domain.templates import rectangular_two_layer_board


def fixture():
    board = rectangular_two_layer_board("Actual RC solver verification", 60000000, 40000000)
    nets = {name: uuid.uuid4() for name in ("IN", "OUT", "GND")}
    component_ids = {name: uuid.uuid4() for name in ("V1", "R1", "C1")}

    def operation(kind, **payload):
        return {"operation_id": str(uuid.uuid4()), "type": kind, "payload": payload}

    operations = [operation("create_net", net_id=str(key), name=name) for name, key in nets.items()]
    for index, (name, kind, value) in enumerate((("V1", "voltage_source", "5V"), ("R1", "resistor", "1k"), ("C1", "capacitor", "100nF"))):
        definition = next(row for row in board.component_definitions if row.generic_type == kind)
        footprint = next(row for row in board.footprint_definitions if row.name.startswith(kind+"_"))
        operations.append(operation("place_component", component_id=str(component_ids[name]), definition_id=str(definition.id), footprint_id=str(footprint.id), reference=name, position={"x": 10000000+10000000*index, "y": 10000000}, value=value))
    board = apply_operations(board, operations)
    assignments = {"V1": ["IN", "GND"], "R1": ["IN", "OUT"], "C1": ["OUT", "GND"]}
    elements = []
    operations = []
    for component in board.components:
        definition = next(row for row in board.component_definitions if row.id == component.definition_id)
        for terminal in (row for row in board.terminals if row.component_id == component.id):
            pin_index = next(index for index, pin in enumerate(definition.pins) if pin.id == terminal.pin_id)
            operations.append(operation("assign_pad_to_net", terminal_id=str(terminal.id), net_id=str(nets[assignments[component.reference][pin_index]])))
        elements.append({"component_id": component.id, "positive_pin_id": definition.pins[0].id, "negative_pin_id": definition.pins[1].id, "source_note": "Explicit ideal RC verification model", "model": definition.generic_type,
                         **({"waveform_v": {"kind": "dc", "value": 5}, "ac_magnitude_v": 1} if definition.generic_type == "voltage_source" else {"resistance_ohm": 1000} if definition.generic_type == "resistor" else {"capacitance_f": 1e-7})})
    board = apply_operations(board, operations)
    circuit = SpiceCircuitInput(reference_net_id=nets["GND"], elements=elements, observe_net_ids=[nets["IN"], nets["OUT"]], observe_voltage_source_ids=[component_ids["V1"]])
    return board, circuit, nets


async def verify_other_primitives(board, circuit, nets, report):
    def voltage(artifact, net):
        return next(row for row in artifact.signals.values() if row["entity_type"] == "net" and row["id"] == str(nets[net]))

    # Current source + resistor, with an explicit subcircuit boundary. Reassign
    # the resistor return through the canonical command engine before compiling.
    source_id, resistor_id = circuit.elements[0].component_id, circuit.elements[1].component_id
    return_terminal = next(row for row in board.terminals if row.component_id == resistor_id and row.pin_id == circuit.elements[1].negative_pin_id)
    current_board = apply_operations(board, [{"operation_id": str(uuid.uuid4()), "type": "assign_pad_to_net", "payload": {"terminal_id": str(return_terminal.id), "net_id": str(nets["GND"])}}])
    payload = circuit.model_dump(mode="json")
    payload.update(elements=payload["elements"][:2], observe_net_ids=[str(nets["IN"])], observe_voltage_source_ids=[], scope_component_ids=[str(source_id), str(resistor_id)], boundary_assumptions="Only the ideal current source and resistor; external loading is explicitly absent in this fixture.")
    source = payload["elements"][0]
    source.update(model="current_source", waveform_a={"kind": "dc", "value": .01}, ac_magnitude_a=.001)
    del source["waveform_v"], source["ac_magnitude_v"]
    current_circuit = SpiceCircuitInput.model_validate(payload)
    for analysis in ({"kind": "op"}, {"kind": "dc", "source_component_id": source_id, "start": 0, "stop": .01, "step": .002}, {"kind": "ac", "start_hz": 10, "stop_hz": 100000, "points_per_decade": 5}):
        request = SpiceRunInput(analysis=analysis)
        outcome = await solve_generated(generate_netlist(current_board, current_circuit, request), request)
        values = voltage(outcome.artifact, "IN")
        if analysis["kind"] == "op":
            assert abs(values["real"][0]+10) < 1e-10
        elif analysis["kind"] == "dc":
            assert outcome.artifact.axis_unit == "A"
            assert all(abs(value+1000*x) < 1e-9 for x, value in zip(outcome.artifact.axis, values["real"], strict=True))
        else:
            assert all(abs(value+1) < 1e-10 for value in values["real"])
            assert all(abs(value) < 1e-10 for value in values["imaginary"])
        report.append({"model": "current_source", "analysis": analysis["kind"], "samples": len(outcome.artifact.axis)})

    # An ideal inductor occupies the same two-terminal fixture location. The
    # explicit model is changed; no capacitor behavior is silently substituted.
    rl_board = deepcopy(board)
    inductor_id = circuit.elements[2].component_id
    component = next(row for row in rl_board.components if row.id == inductor_id)
    rl_board.components = [replace(row, reference="L1", value="100mH") if row.id == inductor_id else row for row in rl_board.components]
    rl_board.component_definitions = [replace(row, generic_type="inductor", name="Ideal inductor", default_value="100mH") if row.id == component.definition_id else row for row in rl_board.component_definitions]
    payload = circuit.model_dump(mode="json")
    payload["elements"][2].update(model="inductor", inductance_h=.1, source_note="Explicit ideal inductor verification model")
    del payload["elements"][2]["capacitance_f"]
    for analysis in ({"kind": "op"}, {"kind": "ac", "start_hz": 10, "stop_hz": 100000, "points_per_decade": 5}, {"kind": "tran", "step_s": 1e-5, "stop_s": .001}):
        if analysis["kind"] == "tran":
            payload["elements"][0]["waveform_v"] = {"kind": "pulse", "initial": 0, "pulsed": 5, "delay_s": .0001, "rise_s": .000001, "fall_s": .000001, "width_s": .002, "period_s": .004}
        active = SpiceCircuitInput.model_validate(payload)
        request = SpiceRunInput(analysis=analysis)
        outcome = await solve_generated(generate_netlist(rl_board, active, request), request)
        values = voltage(outcome.artifact, "OUT")
        if analysis["kind"] == "op":
            assert abs(values["real"][0]) < 1e-10
        elif analysis["kind"] == "ac":
            for frequency, real, imaginary in zip(outcome.artifact.axis, values["real"], values["imaginary"], strict=True):
                impedance = 1j*2*math.pi*frequency*.1
                assert abs(complex(real, imaginary)-impedance/(1000+impedance)) < 1e-9
        else:
            tau, rise, delay, t = .0001, .000001, .0001, outcome.artifact.axis[-1]
            expected = 5*tau/rise*math.expm1(rise/tau)*math.exp(-(t-delay)/tau)
            assert abs(values["real"][-1]-expected) < 1e-4
        report.append({"model": "inductor", "analysis": analysis["kind"], "samples": len(outcome.artifact.axis)})

    payload = circuit.model_dump(mode="json")
    payload["elements"][0]["waveform_v"] = {"kind": "sine", "offset": 0, "amplitude": 2, "frequency_hz": 1000, "delay_s": 0, "damping_per_s": 0, "phase_deg": 0}
    request = SpiceRunInput(analysis={"kind": "tran", "step_s": 1e-5, "stop_s": .001})
    outcome = await solve_generated(generate_netlist(board, SpiceCircuitInput.model_validate(payload), request), request)
    values = voltage(outcome.artifact, "IN")["real"]
    assert all(abs(value-2*math.sin(2*math.pi*1000*t)) < 1e-9 for t, value in zip(outcome.artifact.axis, values, strict=True))
    report.append({"waveform": "sine", "analysis": "tran", "samples": len(values)})


async def main():
    board, circuit, nets = fixture()
    report = []

    def signal(artifact, net):
        return next(row for row in artifact.signals.values() if row["entity_type"] == "net" and row["id"] == str(nets[net]))

    for analysis in ({"kind": "op"}, {"kind": "dc", "source_component_id": circuit.elements[0].component_id, "start": 0, "stop": 5, "step": 1}, {"kind": "ac", "start_hz": 10, "stop_hz": 100000, "points_per_decade": 5}, {"kind": "tran", "step_s": 1e-5, "stop_s": .001}):
        if analysis["kind"] == "tran":
            payload = circuit.model_dump(mode="json")
            payload["elements"][0]["waveform_v"] = {"kind": "pulse", "initial": 0, "pulsed": 5, "delay_s": .0001, "rise_s": .000001, "fall_s": .000001, "width_s": .002, "period_s": .004}
            active_circuit = SpiceCircuitInput.model_validate(payload)
        else:
            active_circuit = circuit
        request = SpiceRunInput(analysis=analysis)
        result = await solve_generated(generate_netlist(board, active_circuit, request), request)
        artifact = result.artifact
        output = signal(artifact, "OUT")
        if analysis["kind"] == "op":
            assert abs(output["real"][0]-5) < 1e-10
        elif analysis["kind"] == "dc":
            assert len(artifact.axis) == 6
            assert all(abs(value-x) < 1e-10 for x, value in zip(artifact.axis, output["real"], strict=True))
        elif analysis["kind"] == "ac":
            for frequency, real, imaginary in zip(artifact.axis, output["real"], output["imaginary"], strict=True):
                expected = 1/(1+1j*2*math.pi*frequency*1000*1e-7)
                assert abs(complex(real, imaginary)-expected) < 1e-9
        else:
            tau, rise, delay, t = .0001, .000001, .0001, artifact.axis[-1]
            expected = 5*(1-tau/rise*math.expm1(rise/tau)*math.exp(-(t-delay)/tau))
            assert abs(output["real"][-1]-expected) < 1e-4, (output["real"][-1], expected)
        report.append({"analysis": analysis["kind"], "samples": len(artifact.axis), "solver": artifact.solver, "seconds": result.provenance["wall_seconds"]})
    await verify_other_primitives(board, circuit, nets, report)
    async def delayed_control():
        await asyncio.sleep(2)
    request = SpiceRunInput(analysis={"kind": "op"})
    try:
        await solve_generated(generate_netlist(board, circuit, request), request, limits=SolverLimits(wall_seconds=1), check=delayed_control)
    except SolverError as error:
        assert error.code == "solver_wall_budget_exceeded"
        assert error.diagnostic is not None and error.diagnostic.return_code is None
        report.append({"wall_budget_includes_control_checks": "enforced"})
    else:
        raise AssertionError("Wall budget did not include control checks")
    # Force a real output-file limit, not a mocked timeout or a synthetic result.
    request = SpiceRunInput(analysis={"kind": "tran", "step_s": 1e-5, "stop_s": .001})
    try:
        await solve_generated(generate_netlist(board, circuit, request), request, limits=SolverLimits(file_bytes=1024))
    except SolverError as error:
        assert error.code == "solver_output_budget_exceeded", error.code
        assert error.diagnostic is not None and error.diagnostic.log_available
        assert len(error.diagnostic.log_tail.encode()) <= 16384
        report.append({"output_budget": "enforced"})
    else:
        raise AssertionError("Solver output budget was not enforced")
    # A real, incompatible parallel ideal source must fail with retained output.
    source = next(row for row in board.components if row.id == circuit.elements[0].component_id)
    definition = next(row for row in board.component_definitions if row.id == source.definition_id)
    conflict_id = uuid.uuid4()
    bad_board = apply_operations(board, [{"operation_id": str(uuid.uuid4()), "type": "place_component", "payload": {"component_id": str(conflict_id), "definition_id": str(source.definition_id), "footprint_id": str(source.footprint_id), "reference": "V_CONFLICT", "position": {"x": 20000000, "y": 25000000}}}])
    assignments = []
    for terminal in bad_board.terminals:
        if terminal.component_id == conflict_id:
            assignments.append({"operation_id": str(uuid.uuid4()), "type": "assign_pad_to_net", "payload": {"terminal_id": str(terminal.id), "net_id": str(nets["IN"] if terminal.pin_id == definition.pins[0].id else nets["GND"])}})
    bad_board = apply_operations(bad_board, assignments)
    bad_models = circuit.model_dump(mode="json")
    bad_models["elements"].append({**bad_models["elements"][0], "component_id": str(conflict_id), "waveform_v": {"kind": "dc", "value": 7}})
    request = SpiceRunInput(analysis={"kind": "op"})
    try:
        await solve_generated(generate_netlist(bad_board, SpiceCircuitInput.model_validate(bad_models), request), request)
    except SolverError as error:
        assert error.code in {"solver_failed", "solver_invalid_output"}, error.code
        assert error.diagnostic is not None and error.diagnostic.log_available
        assert any(marker in error.diagnostic.log_tail.lower() for marker in ("singular", "failed", "no convergence", "timestep"))
        assert error.diagnostic.bindings and len(error.diagnostic.log_tail.encode()) <= 16384
        report.append({"incompatible_ideal_sources": "failed_truthfully", "diagnostic": "retained_with_canonical_bindings"})
    else:
        raise AssertionError("Incompatible ideal sources produced a successful result")
    # Check the running child's environment and cancellation cleanup.
    os.environ["DAEDALUS_SOLVER_TEST_SENTINEL"] = "private-parent-only"
    calls = 0
    observed_child = False

    async def check():
        nonlocal calls, observed_child
        calls += 1
        if calls < 2:
            return
        children = Path(f"/proc/{os.getpid()}/task/{os.getpid()}/children").read_text().split()
        for pid in children:
            try:
                environment = Path(f"/proc/{pid}/environ").read_bytes()
            except FileNotFoundError:
                continue
            assert b"DAEDALUS_SOLVER_TEST_SENTINEL" not in environment
            observed_child = True
        raise SolverError("cancelled")

    request = SpiceRunInput(analysis={"kind": "tran", "step_s": 1e-5, "stop_s": 2})
    try:
        await solve_generated(generate_netlist(board, circuit, request), request, check=check)
    except SolverError as error:
        assert error.code == "cancelled", error.code
    else:
        raise AssertionError("Cancellation was not observed")
    assert observed_child, "Cancellation must observe an actual child process"
    assert not Path(f"/proc/{os.getpid()}/task/{os.getpid()}/children").read_text().strip(), "Solver child leaked after cancellation"
    report.append({"cancellation": "enforced", "parent_environment": "not inherited", "remaining_children": 0})
    print(json.dumps({"status": "passed", "checks": report}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
