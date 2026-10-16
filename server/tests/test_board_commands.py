import unittest
import uuid
from dataclasses import replace

from server.domain.commands import CommandError, MAX_COMMIT_OPERATIONS, MAX_PREVIEW_OPERATIONS, apply_operations
from server.domain.board import Layer, LayerKind
from server.domain.geometry import Point2D, Polygon
from server.domain.serialization import CanonicalPayloadError, from_payload, to_payload
from server.domain.templates import rectangular_two_layer_board
from server.schemas.pcb import CommitBoardRequest, PreviewBoardRequest
from pydantic import ValidationError


class BoardCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.board = rectangular_two_layer_board("native", 100_000_000, 80_000_000)
        self.layer_id = self.board.layers[0].id
        self.net_id = uuid.uuid4()

    def operation(self, kind: str, payload: dict) -> dict:
        return {"operation_id": str(uuid.uuid4()), "operation_version": 1, "type": kind, "payload": payload}

    def test_snapshot_round_trip_preserves_native_board(self) -> None:
        self.assertEqual(to_payload(from_payload(to_payload(self.board))), to_payload(self.board))

    def test_snapshot_hydration_rejects_type_coercion(self) -> None:
        payload = to_payload(self.board)
        payload["layers"][0]["enabled"] = "false"
        with self.assertRaises(CanonicalPayloadError): from_payload(payload)
        payload = to_payload(self.board)
        payload["outline"]["vertices"][0]["x"] = True
        with self.assertRaises(CanonicalPayloadError): from_payload(payload)

    def test_operations_create_net_and_track_as_one_commit(self) -> None:
        next_board = apply_operations(self.board, [
            self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"}),
            self.operation("add_track_segment", {"track_id": str(uuid.uuid4()), "net_id": str(self.net_id), "layer_id": str(self.layer_id), "width_nm": 200_000, "start": {"x": 1_000_000, "y": 1_000_000}, "end": {"x": 2_000_000, "y": 1_000_000}}),
        ])
        self.assertEqual(next_board.revision, 2)
        self.assertEqual(next_board.nets[0].name, "VCC")
        self.assertEqual(len(next_board.traces), 1)

    def test_large_draft_previews_but_each_commit_remains_bounded(self) -> None:
        operations = [self.operation("create_net", {"net_id": str(uuid.uuid4()), "name": f"N{index}"}) for index in range(MAX_COMMIT_OPERATIONS + 1)]
        request = {"base_revision_id": str(uuid.uuid4()), "operations": operations}
        self.assertEqual(len(PreviewBoardRequest.model_validate(request).operations), MAX_COMMIT_OPERATIONS + 1)
        with self.assertRaises(ValidationError):
            CommitBoardRequest.model_validate({**request, "client_commit_id": str(uuid.uuid4())})
        with self.assertRaises(CommandError):
            apply_operations(self.board, operations)
        preview = apply_operations(self.board, operations, max_operations=MAX_PREVIEW_OPERATIONS)
        self.assertEqual(len(preview.nets), MAX_COMMIT_OPERATIONS + 1)

    def test_deletes_an_existing_track(self) -> None:
        track_id = uuid.uuid4()
        board = apply_operations(self.board, [
            self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"}),
            self.operation("add_track_segment", {"track_id": str(track_id), "net_id": str(self.net_id), "layer_id": str(self.layer_id), "width_nm": 200_000, "start": {"x": 1_000_000, "y": 1_000_000}, "end": {"x": 2_000_000, "y": 1_000_000}}),
        ])
        deleted = apply_operations(board, [self.operation("delete_track", {"track_id": str(track_id)})])
        self.assertEqual(deleted.traces, [])

    def test_restores_deleted_track_with_original_identity_and_segments(self) -> None:
        track_id = uuid.uuid4()
        board = apply_operations(self.board, [
            self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"}),
            self.operation("add_track_segment", {"track_id": str(track_id), "net_id": str(self.net_id), "layer_id": str(self.layer_id), "width_nm": 200_000, "start": {"x": 1_000_000, "y": 1_000_000}, "end": {"x": 2_000_000, "y": 1_000_000}}),
        ])
        deleted = apply_operations(board, [self.operation("delete_track", {"track_id": str(track_id)})])
        trace = board.traces[0]
        restored = apply_operations(deleted, [self.operation("restore_track", {"track_id": str(trace.id), "net_id": str(trace.net_id), "layer_id": str(trace.layer_id), "width_nm": trace.width_nm, "segments": [{"start": {"x": segment.start.x, "y": segment.start.y}, "end": {"x": segment.end.x, "y": segment.end.y}} for segment in trace.segments]})])
        self.assertEqual(restored.traces, board.traces)

    def test_restore_track_cannot_bypass_route_geometry(self) -> None:
        board = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})])
        payload = {"track_id": str(uuid.uuid4()), "net_id": str(self.net_id), "layer_id": str(self.layer_id), "width_nm": 200_000, "segments": [{"start": {"x": 1_000_000, "y": 1_000_000}, "end": {"x": 2_000_000, "y": 1_500_000}}]}
        with self.assertRaisesRegex(CommandError, "45 degrees"):
            apply_operations(board, [self.operation("restore_track", payload)])

    def test_rejects_deleting_a_missing_track(self) -> None:
        with self.assertRaisesRegex(CommandError, "Track not found"):
            apply_operations(self.board, [self.operation("delete_track", {"track_id": str(uuid.uuid4())})])

    def test_rejects_track_on_non_copper_layer(self) -> None:
        net_board = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})])
        edge_layer = next(layer for layer in self.board.layers if layer.kind == "edge")
        operation = self.operation("add_track_segment", {"track_id": str(uuid.uuid4()), "net_id": str(self.net_id), "layer_id": str(edge_layer.id), "width_nm": 200_000, "start": {"x": 1_000_000, "y": 1_000_000}, "end": {"x": 2_000_000, "y": 1_000_000}})
        with self.assertRaises(CommandError): apply_operations(net_board, [operation])

    def test_rejects_non_manhattan_or_45_degree_track_segment(self) -> None:
        operation = self.operation("add_track_segment", {"track_id": str(uuid.uuid4()), "net_id": str(self.net_id), "layer_id": str(self.layer_id), "width_nm": 200_000, "start": {"x": 1_000_000, "y": 1_000_000}, "end": {"x": 2_000_000, "y": 1_500_000}})
        with self.assertRaisesRegex(CommandError, "45 degrees"):
            apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"}), operation])

    def test_accepts_45_degree_track_segment(self) -> None:
        operation = self.operation("add_track_segment", {"track_id": str(uuid.uuid4()), "net_id": str(self.net_id), "layer_id": str(self.layer_id), "width_nm": 200_000, "start": {"x": 1_000_000, "y": 1_000_000}, "end": {"x": 2_000_000, "y": 2_000_000}})
        board = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"}), operation])
        self.assertEqual(board.traces[0].segments[0].end, Point2D(2_000_000, 2_000_000))

    def test_rejects_duplicate_operation_id(self) -> None:
        operation = self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})
        with self.assertRaises(CommandError): apply_operations(self.board, [operation, operation])

    def test_rejects_unsupported_blind_via(self) -> None:
        operation = self.operation("add_via", {"via_id": str(uuid.uuid4()), "net_id": str(self.net_id), "position": {"x": 1_000_000, "y": 1_000_000}, "via_type": "blind", "diameter_nm": 600_000, "drill_nm": 300_000, "start_layer_id": str(self.layer_id), "end_layer_id": str(self.layer_id)})
        board = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})])
        with self.assertRaises(CommandError): apply_operations(board, [operation])

    def test_rejects_through_via_on_one_layer(self) -> None:
        board = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})])
        operation = self.operation("add_via", {"via_id": str(uuid.uuid4()), "net_id": str(self.net_id), "position": {"x": 1_000_000, "y": 1_000_000}, "via_type": "through", "diameter_nm": 600_000, "drill_nm": 300_000, "start_layer_id": str(self.layer_id), "end_layer_id": str(self.layer_id)})
        with self.assertRaises(CommandError): apply_operations(board, [operation])

    def test_deletes_and_recreates_via_with_original_identity(self) -> None:
        board = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})])
        via_id = uuid.uuid4()
        copper = [layer for layer in board.layers if layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}]
        payload = {"via_id": str(via_id), "net_id": str(self.net_id), "position": {"x": 1_000_000, "y": 1_000_000}, "diameter_nm": 600_000, "drill_nm": 300_000, "start_layer_id": str(copper[0].id), "end_layer_id": str(copper[-1].id), "via_type": "through"}
        added = apply_operations(board, [self.operation("add_via", payload)])
        deleted = apply_operations(added, [self.operation("delete_via", {"via_id": str(via_id)})])
        self.assertEqual(deleted.vias, [])
        self.assertEqual(apply_operations(deleted, [self.operation("add_via", payload)]).vias, added.vias)

    def test_rejects_via_on_non_copper_layer(self) -> None:
        board = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})])
        edge_layer = next(layer for layer in self.board.layers if layer.kind == "edge")
        operation = self.operation("add_via", {"via_id": str(uuid.uuid4()), "net_id": str(self.net_id), "position": {"x": 1_000_000, "y": 1_000_000}, "via_type": "through", "diameter_nm": 600_000, "drill_nm": 300_000, "start_layer_id": str(self.layer_id), "end_layer_id": str(edge_layer.id)})
        with self.assertRaisesRegex(CommandError, "enabled copper"):
            apply_operations(board, [operation])

    def test_rejects_through_via_that_stops_on_an_inner_layer(self) -> None:
        board = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})])
        inner = Layer(uuid.uuid4(), 1, "In1.Cu", LayerKind.COPPER_SIGNAL)
        board.layers.append(inner)
        operation = self.operation("add_via", {"via_id": str(uuid.uuid4()), "net_id": str(self.net_id), "position": {"x": 1_000_000, "y": 1_000_000}, "via_type": "through", "diameter_nm": 600_000, "drill_nm": 300_000, "start_layer_id": str(self.layer_id), "end_layer_id": str(inner.id)})
        with self.assertRaisesRegex(CommandError, "outermost"):
            apply_operations(board, [operation])

    def test_places_and_transforms_trusted_library_component(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]
        component_id = uuid.uuid4()
        placed = apply_operations(self.board, [self.operation("place_component", {"component_id": str(component_id), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 10_000_000, "y": 10_000_000}})])
        self.assertEqual(len(placed.components), 1); self.assertEqual(len(placed.terminals), 2)
        moved = apply_operations(placed, [self.operation("move_component", {"component_id": str(component_id), "position": {"x": 20_000_000, "y": 10_000_000}})])
        self.assertEqual(moved.components[0].position.x, 20_000_000)
        self.assertNotEqual({terminal.position.x for terminal in placed.terminals}, {terminal.position.x for terminal in moved.terminals})

    def test_placement_uses_client_terminal_ids_and_preserves_them_through_transforms(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]
        component_id = uuid.uuid4()
        terminal_ids = {str(pad.id): str(uuid.uuid4()) for pad in footprint.pads}
        placed = apply_operations(self.board, [self.operation("place_component", {"component_id": str(component_id), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 10_000_000, "y": 10_000_000}, "terminal_ids": terminal_ids})])
        self.assertEqual({str(terminal.id) for terminal in placed.terminals}, set(terminal_ids.values()))
        rotated = apply_operations(placed, [self.operation("rotate_component", {"component_id": str(component_id), "rotation_degrees": 90})])
        self.assertEqual({str(terminal.id) for terminal in rotated.terminals}, set(terminal_ids.values()))

    def test_component_pad_number_mapping_survives_move_and_rotation(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]
        aliased = replace(definition, pins=tuple(replace(pin, number=f"P{pin.number}", pad_number=pin.number) for pin in definition.pins))
        self.board.component_definitions[0] = aliased
        component_id = uuid.uuid4()
        placed = apply_operations(self.board, [self.operation("place_component", {"component_id": str(component_id), "definition_id": str(aliased.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 10_000_000, "y": 10_000_000}})])
        self.assertEqual({terminal.pin_id for terminal in placed.terminals}, {pin.id for pin in aliased.pins})
        moved = apply_operations(placed, [self.operation("move_component", {"component_id": str(component_id), "position": {"x": 20_000_000, "y": 10_000_000}})])
        rotated = apply_operations(moved, [self.operation("rotate_component", {"component_id": str(component_id), "rotation_degrees": 90})])
        self.assertEqual({terminal.id for terminal in rotated.terminals}, {terminal.id for terminal in placed.terminals})

    def test_component_pad_number_mapping_rejects_ambiguity(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]
        ambiguous = replace(definition, pins=tuple(replace(pin, number=f"P{pin.number}", pad_number=footprint.pads[0].number) for pin in definition.pins))
        self.board.component_definitions[0] = ambiguous
        with self.assertRaisesRegex(CommandError, "exactly one"):
            apply_operations(self.board, [self.operation("place_component", {"component_id": str(uuid.uuid4()), "definition_id": str(ambiguous.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 10_000_000, "y": 10_000_000}})])

    def test_placement_rejects_incomplete_terminal_ids(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]
        with self.assertRaisesRegex(CommandError, "map every footprint pad"):
            apply_operations(self.board, [self.operation("place_component", {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 10_000_000, "y": 10_000_000}, "terminal_ids": {}})])

    def test_moves_component_with_non_orthogonal_import_rotation(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]
        component_id = uuid.uuid4()
        placed = apply_operations(self.board, [self.operation("place_component", {"component_id": str(component_id), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R45", "position": {"x": 10_000_000, "y": 10_000_000}, "rotation_degrees": 45})])
        moved = apply_operations(placed, [self.operation("move_component", {"component_id": str(component_id), "position": {"x": 20_000_000, "y": 10_000_000}})])
        self.assertEqual(moved.components[0].position.x, 20_000_000)

    def test_adds_immutable_catalog_entry_before_placement(self) -> None:
        definition_id, footprint_id, pin_id, pad_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        entry = self.operation("add_catalog_library_entry", {"component_definition": {"id": str(definition_id), "generic_type": "connector", "pins": [{"id": str(pin_id), "number": "1", "electrical_type": "passive"}]}, "footprint_definition": {"id": str(footprint_id), "name": "Connector-1", "pads": [{"id": str(pad_id), "number": "1", "local_position": {"x": 0, "y": 0}, "size_x_nm": 1_000_000, "size_y_nm": 1_000_000, "copper_layer_ids": [str(self.layer_id)]}]}})
        library_board = apply_operations(self.board, [entry])
        placed = apply_operations(library_board, [self.operation("place_component", {"component_id": str(uuid.uuid4()), "definition_id": str(definition_id), "footprint_id": str(footprint_id), "reference": "J1", "position": {"x": 10_000_000, "y": 10_000_000}})])
        self.assertEqual(placed.components[0].definition_id, definition_id)
        self.assertEqual(placed.terminals[0].pin_id, pin_id)

    def test_removes_only_unused_board_catalog_entries(self) -> None:
        definition_id, footprint_id, pin_id, pad_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        entry = self.operation("add_catalog_library_entry", {"component_definition": {"id": str(definition_id), "generic_type": "connector", "pins": [{"id": str(pin_id), "number": "1"}]}, "footprint_definition": {"id": str(footprint_id), "name": "Connector-1", "pads": [{"id": str(pad_id), "number": "1", "local_position": {"x": 0, "y": 0}, "size_x_nm": 1_000_000, "size_y_nm": 1_000_000, "copper_layer_ids": [str(self.layer_id)]}]}})
        library_board = apply_operations(self.board, [entry])
        remove = self.operation("remove_board_library_entry", {"definition_id": str(definition_id), "footprint_id": str(footprint_id)})
        removed = apply_operations(library_board, [remove])
        self.assertEqual(removed.component_definitions, self.board.component_definitions)
        self.assertEqual(removed.footprint_definitions, self.board.footprint_definitions)
        placed = apply_operations(library_board, [self.operation("place_component", {"component_id": str(uuid.uuid4()), "definition_id": str(definition_id), "footprint_id": str(footprint_id), "reference": "J1", "position": {"x": 10_000_000, "y": 10_000_000}})])
        with self.assertRaisesRegex(CommandError, "still used"):
            apply_operations(placed, [remove])

    def test_catalog_entry_can_add_another_footprint_for_an_existing_component_version(self) -> None:
        definition = {"id": str(uuid.uuid4()), "generic_type": "connector", "pins": [{"id": str(uuid.uuid4()), "number": "1"}]}
        def entry(footprint_id: uuid.UUID) -> dict:
            return self.operation("add_catalog_library_entry", {"component_definition": definition, "footprint_definition": {"id": str(footprint_id), "name": "Connector-1", "pads": [{"id": str(uuid.uuid4()), "number": "1", "local_position": {"x": 0, "y": 0}, "size_x_nm": 1_000_000, "size_y_nm": 1_000_000, "copper_layer_ids": [str(self.layer_id)]}]}})
        first = apply_operations(self.board, [entry(uuid.uuid4())])
        second = apply_operations(first, [entry(uuid.uuid4())])
        self.assertEqual(len(second.component_definitions), len(first.component_definitions))
        self.assertEqual(len(second.footprint_definitions), len(first.footprint_definitions) + 1)

    def test_rejects_catalog_entry_with_incompatible_pin_mapping(self) -> None:
        entry = self.operation("add_catalog_library_entry", {"component_definition": {"id": str(uuid.uuid4()), "generic_type": "connector", "pins": [{"id": str(uuid.uuid4()), "number": "1"}]}, "footprint_definition": {"id": str(uuid.uuid4()), "name": "bad", "pads": [{"id": str(uuid.uuid4()), "number": "2", "local_position": {"x": 0, "y": 0}, "size_x_nm": 1, "size_y_nm": 1, "copper_layer_ids": [str(self.layer_id)]}]}})
        with self.assertRaisesRegex(CommandError, "map exactly"):
            apply_operations(self.board, [entry])

    def test_builtin_library_has_prototype_parts_and_maps_multi_pad_terminals(self) -> None:
        kinds = {definition.generic_type for definition in self.board.component_definitions}
        self.assertTrue({"diode", "pushbutton", "header_8", "dip8", "regulator_to220"}.issubset(kinds))
        definition = next(item for item in self.board.component_definitions if item.generic_type == "pushbutton")
        footprint = next(item for item in self.board.footprint_definitions if item.name.startswith("pushbutton_"))
        placed = apply_operations(self.board, [self.operation("place_component", {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "SW1", "position": {"x": 20_000_000, "y": 20_000_000}})])
        self.assertEqual(len(placed.terminals), 4)
        self.assertEqual(len({terminal.pin_id for terminal in placed.terminals}), 2)

    def test_rejects_copper_outside_usable_area_at_command_boundary(self) -> None:
        board = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})])
        operation = self.operation("add_track_segment", {"track_id": str(uuid.uuid4()), "net_id": str(self.net_id), "layer_id": str(self.layer_id), "width_nm": 200_000, "start": {"x": 100_000, "y": 1_000_000}, "end": {"x": 2_000_000, "y": 1_000_000}})
        with self.assertRaisesRegex(CommandError, "edge clearance"):
            apply_operations(board, [operation])

    def test_rejects_component_outside_board_or_in_cutout(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]
        outside = self.operation("place_component", {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 101_000_000, "y": 10_000_000}})
        with self.assertRaises(CommandError): apply_operations(self.board, [outside])
        self.board.cutouts = [Polygon((Point2D(40_000_000, 30_000_000), Point2D(60_000_000, 30_000_000), Point2D(60_000_000, 50_000_000), Point2D(40_000_000, 50_000_000)))]
        cutout = self.operation("place_component", {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 50_000_000, "y": 40_000_000}})
        with self.assertRaises(CommandError): apply_operations(self.board, [cutout])

    def test_rejects_component_with_pads_outside_board(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]
        operation = self.operation("place_component", {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 99_000_000, "y": 10_000_000}})
        with self.assertRaisesRegex(CommandError, "pads"):
            apply_operations(self.board, [operation])

    def test_deleting_component_removes_its_terminals(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]; component_id = uuid.uuid4()
        placed = apply_operations(self.board, [self.operation("place_component", {"component_id": str(component_id), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 10_000_000, "y": 10_000_000}})])
        deleted = apply_operations(placed, [self.operation("delete_component", {"component_id": str(component_id)})])
        self.assertEqual(deleted.components, []); self.assertEqual(deleted.terminals, [])

    def test_locks_component_with_a_typed_operation(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]; component_id = uuid.uuid4()
        placed = apply_operations(self.board, [self.operation("place_component", {"component_id": str(component_id), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 10_000_000, "y": 10_000_000}})])
        locked = apply_operations(placed, [self.operation("set_component_locked", {"component_id": str(component_id), "locked": True})])
        self.assertTrue(locked.components[0].locked)

    def test_deletes_unreferenced_net(self) -> None:
        created = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})])
        deleted = apply_operations(created, [self.operation("delete_net", {"net_id": str(self.net_id)})])
        self.assertEqual(deleted.nets, [])

    def test_copper_zone_prevents_net_deletion_until_zone_is_removed(self) -> None:
        zone_id = uuid.uuid4()
        board = apply_operations(self.board, [
            self.operation("create_net", {"net_id": str(self.net_id), "name": "GND"}),
            self.operation("add_zone", {"zone_id": str(zone_id), "net_id": str(self.net_id), "layer_ids": [str(self.layer_id)], "outline": [{"x": 10_000_000, "y": 10_000_000}, {"x": 30_000_000, "y": 10_000_000}, {"x": 30_000_000, "y": 30_000_000}, {"x": 10_000_000, "y": 30_000_000}]}),
        ])
        with self.assertRaisesRegex(CommandError, "zone references"):
            apply_operations(board, [self.operation("delete_net", {"net_id": str(self.net_id)})])
        deleted = apply_operations(board, [
            self.operation("delete_zone", {"zone_id": str(zone_id)}),
            self.operation("delete_net", {"net_id": str(self.net_id)}),
        ])
        self.assertEqual(deleted.zones, [])
        self.assertEqual(deleted.nets, [])

    def test_creates_and_assigns_a_net_class(self) -> None:
        net_class_id = uuid.uuid4()
        net_class = self.operation("create_net_class", {"net_class_id": str(net_class_id), "name": "Power", "track_width_nm": 500_000, "clearance_nm": 250_000, "via_diameter_nm": 700_000, "via_drill_nm": 300_000})
        board = apply_operations(self.board, [net_class, self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC", "class_id": str(net_class_id)})])
        self.assertEqual(board.nets[0].class_id, net_class_id)
        self.assertEqual(from_payload(to_payload(board)).net_classes, board.net_classes)

    def test_rejects_control_characters_in_persisted_names(self) -> None:
        with self.assertRaises(CommandError): apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC\nGND"})])

    def test_edits_canonical_outline_and_cutouts(self) -> None:
        edited = apply_operations(self.board, [self.operation("edit_board_outline", {
            "vertices": [{"x": 0, "y": 0}, {"x": 120_000_000, "y": 0}, {"x": 120_000_000, "y": 80_000_000}, {"x": 0, "y": 80_000_000}],
            "cutouts": [[{"x": 40_000_000, "y": 30_000_000}, {"x": 60_000_000, "y": 30_000_000}, {"x": 60_000_000, "y": 50_000_000}, {"x": 40_000_000, "y": 50_000_000}]],
        })])
        self.assertEqual(edited.outline.vertices[1].x, 120_000_000)
        self.assertEqual(len(edited.cutouts), 1)

    def test_rejects_self_intersecting_outline(self) -> None:
        operation = self.operation("edit_board_outline", {"vertices": [{"x": 0, "y": 0}, {"x": 10, "y": 10}, {"x": 0, "y": 10}, {"x": 10, "y": 0}]})
        with self.assertRaises(CommandError): apply_operations(self.board, [operation])

    def test_rejects_degenerate_outline_edges_and_area(self) -> None:
        for vertices in (
            [{"x": 0, "y": 0}, {"x": 10, "y": 0}, {"x": 10, "y": 0}, {"x": 0, "y": 10}],
            [{"x": 0, "y": 0}, {"x": 10, "y": 0}, {"x": 20, "y": 0}],
        ):
            with self.subTest(vertices=vertices), self.assertRaises(CommandError):
                apply_operations(self.board, [self.operation("edit_board_outline", {"vertices": vertices})])

    def test_preserves_cutouts_when_only_outline_vertices_are_updated(self) -> None:
        self.board.cutouts = [Polygon((Point2D(40_000_000, 30_000_000), Point2D(60_000_000, 30_000_000), Point2D(60_000_000, 50_000_000), Point2D(40_000_000, 50_000_000)))]
        operation = self.operation("edit_board_outline", {"vertices": [{"x": 0, "y": 0}, {"x": 120_000_000, "y": 0}, {"x": 120_000_000, "y": 80_000_000}, {"x": 0, "y": 80_000_000}]})
        self.assertEqual(apply_operations(self.board, [operation]).cutouts, self.board.cutouts)

    def test_adds_and_removes_a_declarative_zone(self) -> None:
        board = apply_operations(self.board, [self.operation("create_net", {"net_id": str(self.net_id), "name": "GND"})])
        zone_id = uuid.uuid4()
        zone = self.operation("add_zone", {"zone_id": str(zone_id), "net_id": str(self.net_id), "layer_ids": [str(self.layer_id)], "outline": [{"x": 10_000_000, "y": 10_000_000}, {"x": 30_000_000, "y": 10_000_000}, {"x": 30_000_000, "y": 30_000_000}, {"x": 10_000_000, "y": 30_000_000}]})
        board = apply_operations(board, [zone])
        self.assertEqual(board.zones[0].id, zone_id)
        self.assertEqual(from_payload(to_payload(board)).zones, board.zones)
        self.assertEqual(apply_operations(board, [self.operation("delete_zone", {"zone_id": str(zone_id)})]).zones, [])

    def test_rejects_copper_zone_without_a_net(self) -> None:
        operation = self.operation("add_zone", {"zone_id": str(uuid.uuid4()), "layer_ids": [str(self.layer_id)], "outline": [{"x": 10_000_000, "y": 10_000_000}, {"x": 30_000_000, "y": 10_000_000}, {"x": 30_000_000, "y": 30_000_000}, {"x": 10_000_000, "y": 30_000_000}]})
        with self.assertRaises(CommandError): apply_operations(self.board, [operation])

    def test_updates_component_properties_with_bounded_text(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]; component_id = uuid.uuid4()
        board = apply_operations(self.board, [self.operation("place_component", {"component_id": str(component_id), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 10_000_000, "y": 10_000_000}})])
        updated = apply_operations(board, [self.operation("update_component_properties", {"component_id": str(component_id), "value": "10k", "properties": {"manufacturer": "Acme"}})])
        self.assertEqual(updated.components[0].value, "10k")
        self.assertEqual(updated.components[0].properties, {"manufacturer": "Acme"})

    def test_rejects_control_characters_in_component_properties(self) -> None:
        definition, footprint = self.board.component_definitions[0], self.board.footprint_definitions[0]
        operation = self.operation("place_component", {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": "R1", "position": {"x": 10_000_000, "y": 10_000_000}, "properties": {"manufacturer": "Acme\nInc"}})
        with self.assertRaises(CommandError): apply_operations(self.board, [operation])

    def test_adds_and_removes_user_graphics(self) -> None:
        graphic_id = uuid.uuid4()
        graphic = self.operation("add_graphic", {"graphic_id": str(graphic_id), "layer_id": str(self.board.layers[-1].id), "kind": "line", "points": [{"x": 10_000_000, "y": 10_000_000}, {"x": 30_000_000, "y": 10_000_000}], "stroke_width_nm": 200_000})
        board = apply_operations(self.board, [graphic])
        self.assertEqual(from_payload(to_payload(board)).graphics, board.graphics)
        self.assertEqual(apply_operations(board, [self.operation("delete_graphic", {"graphic_id": str(graphic_id)})]).graphics, [])

    def test_rejects_graphic_crossing_a_cutout(self) -> None:
        self.board.cutouts = [Polygon((Point2D(40_000_000, 30_000_000), Point2D(60_000_000, 30_000_000), Point2D(60_000_000, 50_000_000), Point2D(40_000_000, 50_000_000)))]
        operation = self.operation("add_graphic", {"graphic_id": str(uuid.uuid4()), "layer_id": str(self.board.layers[-1].id), "kind": "line", "points": [{"x": 30_000_000, "y": 40_000_000}, {"x": 70_000_000, "y": 40_000_000}]})
        with self.assertRaises(CommandError): apply_operations(self.board, [operation])
