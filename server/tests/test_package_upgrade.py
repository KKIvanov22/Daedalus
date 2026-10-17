import unittest
import uuid
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException

from server.domain.board import ComponentInstance, FootprintDefinition, Net, PadDefinition, PadTerminal, Trace
from server.domain.commands import CommandError
from server.domain.geometry import LineSegment, Point2D
from server.domain.package_upgrade import add_builtin_package, replace_component_package
from server.domain.serialization import from_payload, to_payload
from server.domain.templates import rectangular_two_layer_board


class PackageUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.board = rectangular_two_layer_board("upgrade", 100_000_000, 80_000_000)
        self.target_definition, self.target_footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]
        self.old_definition = replace(self.target_definition, id=uuid.uuid4(), version=1)
        self.old_footprint = FootprintDefinition(uuid.uuid4(), "legacy-resistor", tuple(
            PadDefinition(uuid.uuid4(), str(i), Point2D(x, 0), 1_900_000, 1_900_000, pad.copper_layer_ids, 900_000, str(i))
            for i, (x, pad) in enumerate(zip((-1_270_000, 1_270_000), self.target_footprint.pads), 1)))
        self.component = ComponentInstance(uuid.uuid4(), self.old_definition.id, self.old_footprint.id, "R7", Point2D(20_000_000, 20_000_000), value="47k", properties={"manufacturer": "fixture"})
        net = uuid.uuid4()
        self.terminals = [PadTerminal(uuid.uuid4(), self.component.id, pin.id, pad.id, net, Point2D(self.component.position.x + pad.local_position.x, self.component.position.y), pad.copper_layer_ids, 950_000) for pin, pad in zip(self.old_definition.pins, self.old_footprint.pads)]
        self.board.component_definitions = [*self.board.component_definitions, self.old_definition]
        self.board.footprint_definitions = [*self.board.footprint_definitions, self.old_footprint]
        self.board.components, self.board.terminals = [self.component], self.terminals
        self.board.nets = [Net(net, "SIGNAL", tuple(item.id for item in self.terminals))]
        self.board.traces = [Trace(uuid.uuid4(), net, self.board.layers[0].id, 250_000, (LineSegment(self.terminals[0].position, self.terminals[1].position),))]
        self.payload = {"component_id": str(self.component.id), "source_definition_id": str(self.old_definition.id), "source_footprint_id": str(self.old_footprint.id), "definition_id": str(self.target_definition.id), "footprint_id": str(self.target_footprint.id), "terminal_map": {str(terminal.id): str(pad.id) for terminal, pad in zip(self.terminals, self.target_footprint.pads)}}

    def test_replacement_preserves_identity_nets_properties_and_routes_and_round_trips(self):
        before = to_payload(self.board)
        updated = replace_component_package(self.board, self.payload)
        self.assertEqual(to_payload(self.board), before)
        self.assertEqual(updated.components[0].id, self.component.id)
        self.assertEqual(updated.components[0].value, "47k")
        self.assertEqual(updated.components[0].properties, self.component.properties)
        self.assertEqual(updated.components[0].reference, "R7")
        self.assertEqual(updated.traces, self.board.traces)
        self.assertEqual(updated.nets, self.board.nets)
        self.assertEqual([terminal.id for terminal in updated.terminals], [terminal.id for terminal in self.terminals])
        self.assertNotEqual(updated.terminals[1].position, self.terminals[1].position)
        from server.domain.connectivity import analyze_connectivity
        self.assertTrue(any(issue.code == "open_net" for issue in analyze_connectivity(updated).issues))
        self.assertEqual(from_payload(to_payload(updated)), updated)
        inverse = {**self.payload, "source_definition_id": self.payload["definition_id"], "source_footprint_id": self.payload["footprint_id"], "definition_id": str(self.old_definition.id), "footprint_id": str(self.old_footprint.id), "terminal_map": {str(item.id): str(item.pad_id) for item in self.terminals}}
        restored = replace_component_package(updated, inverse)
        self.assertEqual(restored.terminals, self.terminals)
        self.assertEqual(restored.components[0].footprint_id, self.component.footprint_id)

    def test_missing_duplicate_extra_or_unknown_mapping_is_rejected(self):
        for mapping in ({}, {str(item.id): str(self.target_footprint.pads[0].id) for item in self.terminals}, {**self.payload["terminal_map"], str(uuid.uuid4()): str(uuid.uuid4())}):
            with self.subTest(mapping=mapping), self.assertRaises(CommandError):
                replace_component_package(self.board, {**self.payload, "terminal_map": mapping})

    def test_locked_or_changed_component_cannot_be_upgraded(self):
        with self.assertRaisesRegex(CommandError, "changed"):
            replace_component_package(self.board, {**self.payload, "source_footprint_id": str(uuid.uuid4())})
        with self.assertRaisesRegex(CommandError, "unlocked"):
            replace_component_package(replace(self.board, components=[replace(self.component, locked=True)]), self.payload)

    def test_builtin_entry_is_trusted_versioned_and_idempotent(self):
        payload = {"generic_type": "resistor", "definition_id": str(self.target_definition.id), "footprint_id": str(self.target_footprint.id)}
        self.assertEqual(add_builtin_package(self.board, payload), self.board)
        stripped = replace(self.board, component_definitions=[self.old_definition], footprint_definitions=[self.old_footprint])
        hydrated = add_builtin_package(stripped, payload)
        self.assertEqual(hydrated.component_definitions[-1], self.target_definition)
        with self.assertRaisesRegex(CommandError, "version"):
            add_builtin_package(stripped, {**payload, "definition_id": str(uuid.uuid4())})

    def test_archived_builtin_version_remains_replayable_after_a_library_update(self):
        from server.domain.templates import built_in_library
        definitions, footprints = built_in_library(self.board.layers, package_version=2)
        definition, footprint = definitions[0], footprints[0]
        self.assertEqual(footprint.version, 2)
        self.assertNotEqual(footprint.id, self.target_footprint.id)
        self.assertEqual(self.target_footprint.version, 3)
        payload = {"generic_type": "resistor", "definition_id": str(definition.id), "footprint_id": str(footprint.id)}
        hydrated = add_builtin_package(self.board, payload)
        self.assertEqual(hydrated.footprint_definitions[-1], footprint)
        self.assertEqual(add_builtin_package(hydrated, payload), hydrated)

    def test_model_only_revision_keeps_old_assets_and_other_package_versions_immutable(self):
        from server.domain.templates import built_in_library
        old_definitions, old_footprints = built_in_library(self.board.layers, package_version=3)
        definitions, footprints = built_in_library(self.board.layers)
        for old_definition, old_footprint, definition, footprint in zip(old_definitions, old_footprints, definitions, footprints, strict=True):
            if definition.generic_type != "screw_terminal_2":
                self.assertEqual((old_definition, old_footprint), (definition, footprint))
                continue
            self.assertEqual((old_footprint.version, footprint.version), (3, 4))
            self.assertNotEqual(old_footprint.models[0].uri, footprint.models[0].uri)
            self.assertEqual([pad.drill_nm for pad in old_footprint.pads], [pad.drill_nm for pad in footprint.pads])
            payload = {"generic_type": definition.generic_type, "definition_id": str(old_definition.id), "footprint_id": str(old_footprint.id)}
            self.assertEqual(add_builtin_package(self.board, payload).footprint_definitions[-1], old_footprint)

    def test_package_library_requires_board_ownership_and_uses_saved_layers(self):
        from server.api.routers.pcb import package_library
        user, board_id = SimpleNamespace(user_id=uuid.uuid4()), uuid.uuid4()
        with patch("server.api.routers.pcb.PcbService") as service_type:
            service = service_type.return_value
            service.board_for_owner.return_value = None
            with self.assertRaises(HTTPException) as raised:
                package_library(board_id, user, Mock())
            self.assertEqual(raised.exception.status_code, 404)
            service.board_for_owner.assert_called_once_with(board_id, user.user_id)
            service.revision_for_board.assert_not_called()
            saved = SimpleNamespace(canonical_payload=to_payload(self.board))
            service.board_for_owner.return_value = SimpleNamespace(board_id=board_id)
            service.revision_for_board.return_value = saved
            library = package_library(board_id, user, Mock())
            layer_ids = {str(layer.id) for layer in self.board.layers}
            self.assertGreater(len(library["packages"]), 0)
            for entry in library["packages"]:
                for pad in entry["footprint_definition"]["pads"]:
                    self.assertTrue(set(pad["copper_layer_ids"]).issubset(layer_ids))


if __name__ == "__main__":
    unittest.main()
