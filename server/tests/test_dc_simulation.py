import unittest
import uuid
from dataclasses import replace

from server.domain.board import ComponentInstance, Net, PadTerminal
from server.domain.geometry import Point2D
from server.domain.simulation import parse_engineering_value, simulate_dc
from server.domain.templates import rectangular_two_layer_board


class DcSimulationTests(unittest.TestCase):
    def _board_with(self, *parts: tuple[str, str, list[uuid.UUID | None]]):
        board = rectangular_two_layer_board("simulation", 40_000_000, 30_000_000)
        terminal_ids: dict[uuid.UUID, list[uuid.UUID]] = {}
        for index, (kind, value, nets) in enumerate(parts):
            definition = next(item for item in board.component_definitions if item.generic_type == kind)
            footprint = next(item for item in board.footprint_definitions if item.id and item.name.startswith(f"{kind}_"))
            component = ComponentInstance(uuid.uuid4(), definition.id, footprint.id, f"{definition.reference_prefix}{index + 1}", Point2D(5_000_000 + index * 5_000_000, 5_000_000), value=value)
            board.components.append(component)
            ids: list[uuid.UUID] = []
            for pin, pad, net_id in zip(definition.pins, footprint.pads, nets, strict=True):
                terminal = PadTerminal(uuid.uuid4(), component.id, pin.id, pad.id, net_id, component.position, pad.copper_layer_ids, 500_000)
                board.terminals.append(terminal); ids.append(terminal.id)
            for net_id in nets:
                if net_id is not None:
                    terminal_ids.setdefault(net_id, [])
            for terminal, net_id in zip(board.terminals[-len(ids):], nets, strict=True):
                if net_id is not None:
                    terminal_ids[net_id].append(terminal.id)
        board.nets = [Net(net_id, f"N{position}", tuple(ids)) for position, (net_id, ids) in enumerate(terminal_ids.items())]
        return board

    def test_engineering_values_are_parsed_without_unit_specific_hardcoding(self):
        self.assertEqual(parse_engineering_value("1k"), 1000.0)
        self.assertEqual(parse_engineering_value("5V"), 5.0)
        self.assertIsNone(parse_engineering_value("not-a-value"))

    def test_solves_grounded_voltage_source_and_resistor(self):
        supply, ground = uuid.uuid4(), uuid.uuid4()
        board = self._board_with(
            ("voltage_source", "5V", [supply, ground]),
            ("ground", "0V", [ground]),
            ("resistor", "1k", [supply, ground]),
        )
        result = simulate_dc(board)
        self.assertEqual(result.status, "completed")
        voltage = {item.net_id: item.voltage_v for item in result.nodes}
        self.assertAlmostEqual(voltage[supply], 5.0)
        resistor = next(item for item in result.branches if item.model == "resistor")
        self.assertAlmostEqual(resistor.current_a, 0.005)
        self.assertAlmostEqual(resistor.power_w, 0.025)

    def test_repeated_pin_uses_its_assigned_net_and_blocks_conflicting_assignments(self):
        supply, ground = uuid.uuid4(), uuid.uuid4()
        board = self._board_with(("voltage_source", "5V", [supply, ground]), ("ground", "0V", [ground]), ("resistor", "1k", [supply, ground]))
        duplicate = replace(board.terminals[-2], id=uuid.uuid4(), pad_id=uuid.uuid4(), net_id=None)
        board.terminals.append(duplicate)
        result = simulate_dc(board)
        self.assertEqual(result.status, "completed")
        self.assertAlmostEqual(next(branch for branch in result.branches if branch.model == "resistor").current_a, .005)
        board.terminals[-1] = replace(duplicate, net_id=ground)
        result = simulate_dc(board)
        self.assertEqual(result.status, "blocked")
        self.assertIn("conflicting_pin_nets", {issue.code for issue in result.diagnostics})

    def test_blocks_missing_reference_and_source_with_actionable_codes(self):
        supply, ground = uuid.uuid4(), uuid.uuid4()
        result = simulate_dc(self._board_with(("resistor", "1k", [supply, ground])))
        self.assertEqual(result.status, "blocked")
        self.assertIn("missing_reference", {item.code for item in result.diagnostics})

    def test_rejects_unconnected_or_invalid_active_components(self):
        supply, ground = uuid.uuid4(), uuid.uuid4()
        board = self._board_with(
            ("voltage_source", "5V", [supply, ground]),
            ("ground", "0V", [ground]),
            ("resistor", "bad", [supply, ground]),
        )
        result = simulate_dc(board)
        self.assertEqual(result.status, "blocked")
        self.assertIn("invalid_component_value", {item.code for item in result.diagnostics})
