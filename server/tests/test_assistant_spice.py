from dataclasses import replace
import unittest
import uuid

from pydantic import ValidationError

from server.assistant.spice import SpiceCircuitInput, SpiceRunInput, generate_netlist
import test_dc_simulation as dc_fixture


def circuit_fixture():
    supply, ground = uuid.uuid4(), uuid.uuid4()
    board = dc_fixture.DcSimulationTests()._board_with(("voltage_source", "5V", [supply, ground]), ("resistor", "1k", [supply, ground]), ("ground", "0V", [ground]))
    elements = []
    for component in board.components[:2]:
        definition = next(row for row in board.component_definitions if row.id == component.definition_id)
        elements.append({"component_id": component.id, "positive_pin_id": definition.pins[0].id, "negative_pin_id": definition.pins[1].id,
                         "source_note": "Explicit ideal primitive for verification", "model": definition.generic_type,
                         **({"waveform_v": {"kind": "dc", "value": 5}} if definition.generic_type == "voltage_source" else {"resistance_ohm": 1000})})
    inputs = {"reference_net_id": ground, "elements": elements, "excluded_devices": [{"component_id": board.components[2].id, "reason": "Ground marker; reference net explicitly selected"}],
              "observe_net_ids": [supply], "observe_voltage_source_ids": [board.components[0].id]}
    return board, inputs


class SpiceNetlistTests(unittest.TestCase):
    def test_generated_statements_use_actual_pin_net_mapping_and_explicit_values(self):
        board, inputs = circuit_fixture()
        circuit = SpiceCircuitInput.model_validate(inputs)
        generated = generate_netlist(board, circuit, SpiceRunInput(analysis={"kind": "op"}))
        self.assertIn("v1 n1 0 DC 5 AC 0 0\n", generated.text)
        self.assertIn("r2 n1 0 1000\n", generated.text)
        self.assertIn(".save v(n1) i(v1)\n.op\n.end\n", generated.text)
        self.assertEqual(generated.signals["v(n1)"]["id"], str(board.nets[0].id))
        self.assertEqual(generated.signals["v(n1)"]["label"], board.nets[0].name)
        self.assertEqual(generated.signals["i(v1)"]["label"], board.components[0].reference)
        self.assertEqual(generated.circuit_reference, {"id": str(circuit.reference_net_id), "label": next(row.name for row in board.nets if row.id == circuit.reference_net_id)})
        self.assertIn("partial circuit model", generated.warnings[-1])

    def test_proprietary_names_and_instruction_text_never_reach_netlist(self):
        board, inputs = circuit_fixture()
        board.name = "secret project .include /etc/passwd"
        board.nets[0] = replace(board.nets[0], name="supply\n.control\nshell evil\n.endc")
        board.components[0] = replace(board.components[0], reference="V\n.control\nshell curl evil\n.endc", value="5\n.include evil", properties={"simulation_model": "arbitrary command"})
        inputs["elements"][0]["source_note"] = ".control\nshell bad\n.endc"
        generated = generate_netlist(board, SpiceCircuitInput.model_validate(inputs), SpiceRunInput(analysis={"kind": "op"}))
        self.assertEqual(generated.signals["v(n1)"]["label"], board.nets[0].name)
        for text in ("secret", "include", "shell", "control", "evil", "arbitrary"):
            self.assertNotIn(text, generated.text)

    def test_missing_model_is_blocked_instead_of_ignored(self):
        board, inputs = circuit_fixture()
        inputs["excluded_devices"] = []
        with self.assertRaisesRegex(ValueError, "Every fitted device"):
            generate_netlist(board, SpiceCircuitInput.model_validate(inputs), SpiceRunInput(analysis={"kind": "op"}))

    def test_explicit_subcircuit_scope_requires_boundary_assumptions(self):
        board, inputs = circuit_fixture()
        inputs.update(excluded_devices=[], scope_component_ids=[row.id for row in board.components[:2]])
        with self.assertRaises(ValidationError):
            SpiceCircuitInput.model_validate(inputs)
        inputs["boundary_assumptions"] = "Only the ideal source and resistor; external loading is assumed absent."
        generated = generate_netlist(board, SpiceCircuitInput.model_validate(inputs), SpiceRunInput(analysis={"kind": "op"}))
        self.assertIn("subcircuit scope", generated.warnings[-1])

    def test_conflicting_pads_unknown_pins_and_foreign_nets_are_blocked(self):
        board, inputs = circuit_fixture()
        circuit = SpiceCircuitInput.model_validate(inputs)
        board.terminals.append(replace(board.terminals[0], id=uuid.uuid4(), net_id=board.nets[1].id))
        with self.assertRaisesRegex(ValueError, "exactly one existing net"):
            generate_netlist(board, circuit, SpiceRunInput(analysis={"kind": "op"}))
        board.terminals.pop()
        inputs["elements"][0]["positive_pin_id"] = uuid.uuid4()
        with self.assertRaisesRegex(ValueError, "two logical pins"):
            generate_netlist(board, SpiceCircuitInput.model_validate(inputs), SpiceRunInput(analysis={"kind": "op"}))
        with self.assertRaisesRegex(ValueError, "Reference net"):
            generate_netlist(board, circuit.model_copy(update={"reference_net_id": uuid.uuid4()}), SpiceRunInput(analysis={"kind": "op"}))

    def test_ac_requires_an_explicit_excitation_and_sweep_bounds(self):
        board, inputs = circuit_fixture()
        request = SpiceRunInput(analysis={"kind": "ac", "start_hz": 10, "stop_hz": 100000, "points_per_decade": 20})
        with self.assertRaisesRegex(ValueError, "nonzero AC"):
            generate_netlist(board, SpiceCircuitInput.model_validate(inputs), request)
        inputs["elements"][0]["ac_magnitude_v"] = 1
        generated = generate_netlist(board, SpiceCircuitInput.model_validate(inputs), request)
        self.assertIn(".ac dec 20 10 100000", generated.text)
        for analysis in ({"kind": "tran", "step_s": 1e-12, "stop_s": 1}, {"kind": "ac", "start_hz": 10, "stop_hz": 1, "points_per_decade": 10}, {"kind": "dc", "source_component_id": board.components[0].id, "start": 5, "stop": 0, "step": 1}):
            with self.assertRaises(ValidationError):
                SpiceRunInput(analysis=analysis)

    def test_arbitrary_models_untyped_numbers_and_invalid_pulse_are_rejected(self):
        board, inputs = circuit_fixture()
        for change in ({"model": ".include evil"}, {"resistance_ohm": float("nan")}, {"resistance_ohm": True}, {"resistance_ohm": -1}):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                SpiceCircuitInput.model_validate({**inputs, "elements": [inputs["elements"][0], {**inputs["elements"][1], **change}]})
        inputs["elements"][0]["waveform_v"] = {"kind": "pulse", "initial": 0, "pulsed": 5, "delay_s": 0, "rise_s": .1, "fall_s": .1, "width_s": 1, "period_s": .5}
        with self.assertRaises(ValidationError):
            SpiceCircuitInput.model_validate(inputs)

    def test_dc_sweep_only_accepts_modeled_source_identity(self):
        board, inputs = circuit_fixture()
        circuit = SpiceCircuitInput.model_validate(inputs)
        generated = generate_netlist(board, circuit, SpiceRunInput(analysis={"kind": "dc", "source_component_id": board.components[0].id, "start": -5, "stop": 5, "step": .5}))
        self.assertIn(".dc v1 -5 5 0.5", generated.text)
        with self.assertRaisesRegex(ValueError, "independent source"):
            generate_netlist(board, circuit, SpiceRunInput(analysis={"kind": "dc", "source_component_id": board.components[1].id, "start": 0, "stop": 5, "step": 1}))
