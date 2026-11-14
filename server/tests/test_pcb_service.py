import unittest
from unittest.mock import Mock, patch
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from server.api.routers.pcb import commit_board
from server.schemas.pcb import CommitBoardRequest
from server.services.pcb_service import CommitIdReuseError, PcbService, commit_request_hash
from server.services.pcb_service import commit_is_structurally_safe
from server.domain.commands import CommandError
from server.domain.validation import Severity, ValidationCategory, ValidationReport, Violation
import uuid
from types import SimpleNamespace
from sqlalchemy.dialects import postgresql
from server.domain.templates import rectangular_two_layer_board
from server.domain.serialization import to_payload
from server.domain.commands import apply_operations
from server.domain.inverse_transactions import make_inverse

class PcbServiceTests(unittest.TestCase):
    def test_inverse_staging_shares_atomic_revision_validation_and_outbox_boundary(self):
        original=rectangular_two_layer_board("Inverse staging",20_000_000,20_000_000)
        forward=apply_operations(original,[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"set_rule","payload":{"rule":"min_trace_width_nm","value_nm":250_000}}])
        journal=make_inverse(original,forward)
        base_id=uuid.uuid4()
        board=SimpleNamespace(board_id=original.id,project_id=uuid.uuid4(),current_revision=2)
        db=Mock();db.scalar.side_effect=[board,None,None]
        service=PcbService(db)
        service.revision_for_board=Mock(return_value=SimpleNamespace(revision_id=base_id,revision=2,canonical_payload=to_payload(forward),source_format="daedalus",source_filename="native",import_report={"provenance":"retained"}))
        revision,run,connectivity=service.stage_inverse_commit(board,base_id,uuid.uuid4(),uuid.uuid4(),journal)
        expected=to_payload(original);expected["revision"]=3
        self.assertEqual(revision.canonical_payload,expected)
        self.assertEqual(revision.operations[0].operation_type,"apply_inverse")
        self.assertEqual(revision.operations[0].payload,journal.model_dump(mode="json"))
        self.assertEqual(revision.import_report,{"provenance":"retained"})
        self.assertIs(run.board_revision,revision)
        self.assertIn("islands",connectivity)
        self.assertEqual(board.current_revision,3)
        self.assertEqual(db.flush.call_count,2)
        db.commit.assert_not_called();db.rollback.assert_not_called()

    def test_staged_commit_leaves_revision_validation_and_outbox_in_callers_transaction(self):
        canonical = rectangular_two_layer_board("board", 10_000_000, 10_000_000)
        base_id = uuid.uuid4()
        board = SimpleNamespace(board_id=canonical.id, project_id=uuid.uuid4(), current_revision=1)
        db = Mock(); db.scalar.side_effect = [board, None, None]
        service = PcbService(db)
        service.revision_for_board = Mock(return_value=SimpleNamespace(revision_id=base_id, revision=1, canonical_payload=to_payload(canonical), source_format="daedalus", source_filename="native", import_report={}))
        operation = {"operation_id": str(uuid.uuid4()), "operation_version": 1, "type": "create_net", "payload": {"net_id": str(uuid.uuid4()), "name": "VCC"}}
        revision, run, connectivity = service.stage_commit(board, base_id, uuid.uuid4(), [operation])
        self.assertEqual(revision.parent_revision_id, base_id)
        self.assertEqual(revision.canonical_payload["nets"][0]["name"], "VCC")
        self.assertIs(run.board_revision, revision)
        self.assertIn("islands", connectivity)
        self.assertEqual(board.current_revision, 2)
        self.assertEqual(db.flush.call_count, 2)
        self.assertIs(db.add.call_args.args[0].board_revision_id, revision.revision_id)
        db.commit.assert_not_called(); db.rollback.assert_not_called()

    def test_prepared_placement_detaches_input_and_keeps_exact_ids_across_previews(self):
        canonical = rectangular_two_layer_board("board", 100_000_000, 80_000_000)
        base_id = uuid.uuid4(); db = Mock(); service = PcbService(db)
        service.revision_for_board = Mock(return_value=SimpleNamespace(revision_id=base_id, revision=1, canonical_payload=to_payload(canonical)))
        board = SimpleNamespace(project_id=uuid.uuid4())
        operation = {"operation_id": str(uuid.uuid4()), "operation_version": 1, "type": "place_component", "payload": {"component_id": str(uuid.uuid4()), "definition_id": str(canonical.component_definitions[0].id), "footprint_id": str(canonical.footprint_definitions[0].id), "reference": "R1", "position": {"x": 5_000_000, "y": 5_000_000}, "terminal_ids": None}}
        prepared = service.prepare_operations(board, base_id, [operation])
        self.assertIsNone(operation["payload"]["terminal_ids"])
        ids = prepared[0]["payload"]["terminal_ids"]
        first = service.preview(board, base_id, prepared)[0]
        second = service.preview(board, base_id, prepared)[0]
        self.assertEqual(to_payload(first), to_payload(second))
        self.assertEqual({str(item.id) for item in first.terminals}, set(ids.values()))
        self.assertEqual(service.prepare_operations(board, base_id, prepared), prepared)
        prepared[0]["payload"]["position"]["x"] += 1
        self.assertEqual(operation["payload"]["position"]["x"], 5_000_000)
        db.commit.assert_not_called(); db.add.assert_not_called()

    def test_preparation_keeps_canonical_batch_and_json_guards(self):
        canonical = rectangular_two_layer_board("board", 10_000_000, 10_000_000)
        base_id = uuid.uuid4(); service = PcbService(Mock())
        service.revision_for_board = Mock(return_value=SimpleNamespace(revision_id=base_id, revision=1, canonical_payload=to_payload(canonical)))
        operation = {"operation_id": str(uuid.uuid4()), "operation_version": 1, "type": "create_net", "payload": {"net_id": str(uuid.uuid4()), "name": "VCC"}}
        for operations in [[], [None], [{**operation, "payload": {"name": float("nan")}}], [operation, operation]]:
            with self.subTest(operations=operations), self.assertRaises(CommandError):
                service.prepare_operations(SimpleNamespace(project_id=uuid.uuid4()), base_id, operations)
        rename = {**operation, "type":"rename_net", "payload":{"net_id":operation["payload"]["net_id"], "name":"GND"}}
        with self.assertRaisesRegex(CommandError, "Duplicate operation ID"):
            service.prepare_operations(SimpleNamespace(project_id=uuid.uuid4()), base_id, [operation, rename])
        with self.assertRaisesRegex(CommandError, "changed"):
            service.prepare_operations(SimpleNamespace(project_id=uuid.uuid4()), uuid.uuid4(), [operation])

    def test_commit_locks_and_refreshes_board_before_revision_check(self):
        board_id, project_id, base_id, commit_id = (uuid.uuid4() for _ in range(4))
        stale_board = SimpleNamespace(board_id=board_id, project_id=project_id, current_revision=1)
        locked_board = SimpleNamespace(board_id=board_id, project_id=project_id, current_revision=2)
        current = SimpleNamespace(revision_id=uuid.uuid4())
        existing = SimpleNamespace(revision_id=uuid.uuid4(), request_hash=commit_request_hash(base_id, []))
        run = SimpleNamespace(board_revision_id=existing.revision_id)
        db = Mock()
        db.scalar.side_effect = [locked_board, existing, run]
        service = PcbService(db)
        service.revision_for_board = Mock(return_value=current)

        self.assertEqual(service.commit(stale_board, base_id, commit_id, []), (existing, run, None))
        service.revision_for_board.assert_called_once_with(locked_board)
        lock_query = db.scalar.call_args_list[0].args[0]
        self.assertIn("FOR UPDATE", str(lock_query.compile(dialect=postgresql.dialect())))
        self.assertTrue(lock_query.get_execution_options()["populate_existing"])

    def test_commit_retry_rejects_reused_key_with_changed_request(self):
        board_id, project_id, base_id, commit_id = (uuid.uuid4() for _ in range(4))
        board = SimpleNamespace(board_id=board_id, project_id=project_id)
        existing = SimpleNamespace(request_hash=commit_request_hash(base_id, []))
        db = Mock()
        db.scalar.side_effect = [board, existing]
        service = PcbService(db)
        service.revision_for_board = Mock(return_value=SimpleNamespace(revision_id=base_id))
        changed = [{"operation_id": str(uuid.uuid4()), "type": "create_net", "payload": {"name": "VCC"}}]

        with self.assertRaises(CommitIdReuseError):
            service.commit(board, base_id, commit_id, changed)
        self.assertEqual(db.scalar.call_count, 2)
        db.add_all.assert_not_called()
        db.commit.assert_not_called()

    def test_new_commit_rejects_operation_id_reused_in_another_revision(self):
        canonical = rectangular_two_layer_board("board", 10_000_000, 10_000_000)
        base_id, operation_id = uuid.uuid4(), uuid.uuid4()
        board = SimpleNamespace(board_id=canonical.id, project_id=uuid.uuid4())
        db = Mock()
        db.scalar.side_effect = [board, None, operation_id]
        service = PcbService(db)
        service.revision_for_board = Mock(return_value=SimpleNamespace(revision_id=base_id, revision=1, canonical_payload=to_payload(canonical)))
        operation = {"operation_id": str(operation_id), "operation_version": 1, "type": "create_net", "payload": {"net_id": str(uuid.uuid4()), "name": "VCC"}}

        with self.assertRaisesRegex(CommandError, "Operation ID was already used"):
            service.commit(board, base_id, uuid.uuid4(), [operation])
        lookup = db.scalar.call_args_list[2].args[0]
        self.assertIn("pcb_board_revision_operations.operation_id IN", str(lookup.compile(dialect=postgresql.dialect())))
        db.add_all.assert_not_called()
        db.commit.assert_not_called()

    def test_operation_id_insert_race_rolls_back_and_returns_command_error(self):
        canonical = rectangular_two_layer_board("board", 10_000_000, 10_000_000)
        base_id = uuid.uuid4()
        board = SimpleNamespace(board_id=canonical.id, project_id=uuid.uuid4(), current_revision=1)
        db = Mock()
        db.scalar.side_effect = [board, None, None]
        duplicate = Exception("duplicate key")
        duplicate.diag = SimpleNamespace(constraint_name="uq_pcb_revision_operation_id")
        db.flush.side_effect = IntegrityError("INSERT", {}, duplicate)
        service = PcbService(db)
        service.revision_for_board = Mock(return_value=SimpleNamespace(revision_id=base_id, revision=1, canonical_payload=to_payload(canonical), source_format="daedalus", source_filename="native", import_report={}))
        operation = {"operation_id": str(uuid.uuid4()), "operation_version": 1, "type": "create_net", "payload": {"net_id": str(uuid.uuid4()), "name": "VCC"}}

        with self.assertRaisesRegex(CommandError, "Operation ID was already used"):
            service.commit(board, base_id, uuid.uuid4(), [operation])
        db.rollback.assert_called_once()
        db.commit.assert_not_called()

    def test_commit_request_hash_preserves_batch_order_but_not_object_key_order(self):
        base_id = uuid.uuid4()
        first = {"operation_id": "one", "type": "create_net", "payload": {"net_id": "a", "name": "A"}}
        second = {"operation_id": "two", "type": "rename_net", "payload": {"net_id": "a", "name": "B"}}
        self.assertEqual(commit_request_hash(base_id, [first]), commit_request_hash(base_id, [{"payload": {"name": "A", "net_id": "a"}, "type": "create_net", "operation_id": "one"}]))
        self.assertNotEqual(commit_request_hash(base_id, [first, second]), commit_request_hash(base_id, [second, first]))
        self.assertNotEqual(commit_request_hash(base_id, [first]), commit_request_hash(uuid.uuid4(), [first]))

    def test_legacy_commit_retry_checks_the_recorded_commands(self):
        canonical = rectangular_two_layer_board("board", 10_000_000, 10_000_000)
        board_id, project_id, base_id, commit_id, operation_id = (uuid.uuid4() for _ in range(5))
        board = SimpleNamespace(board_id=board_id, project_id=project_id)
        operation = {"operation_id": str(operation_id), "operation_version": 1, "type": "create_net", "payload": {"net_id": str(uuid.uuid4()), "name": "VCC"}}
        recorded = SimpleNamespace(sequence=0, operation_id=operation_id, operation_type="create_net", payload=operation["payload"])
        existing = SimpleNamespace(revision_id=uuid.uuid4(), request_hash=None, parent_revision_id=base_id, operations=[recorded])
        parent = SimpleNamespace(board_id=board_id, canonical_payload=to_payload(canonical))
        run = SimpleNamespace(board_revision_id=existing.revision_id)
        db = Mock()
        db.scalar.side_effect = [board, existing, run]
        db.get.return_value = parent
        service = PcbService(db)
        service.revision_for_board = Mock(return_value=SimpleNamespace(revision_id=uuid.uuid4()))

        self.assertEqual(service.commit(board, base_id, commit_id, [operation]), (existing, run, None))
        db.get.assert_called_once()
        db.scalar.side_effect = [board, existing]
        changed = {**operation, "payload": {**operation["payload"], "name": "GND"}}
        with self.assertRaises(CommitIdReuseError):
            service.commit(board, base_id, commit_id, [changed])

    def test_commit_endpoint_reports_reused_id_without_triggering_stale_recovery(self):
        board_id, base_id, commit_id = (uuid.uuid4() for _ in range(3))
        body = CommitBoardRequest(base_revision_id=base_id, client_commit_id=commit_id, operations=[{
            "operation_id": uuid.uuid4(), "type": "create_net", "payload": {"net_id": str(uuid.uuid4()), "name": "VCC"},
        }])
        with patch("server.api.routers.pcb.PcbService") as service_type:
            service_type.return_value.board_for_owner.return_value = SimpleNamespace(board_id=board_id)
            service_type.return_value.commit.side_effect = CommitIdReuseError()
            with self.assertRaises(HTTPException) as caught:
                commit_board(board_id, body, SimpleNamespace(user_id=uuid.uuid4()), Mock())
        self.assertEqual(caught.exception.status_code, 422)
        self.assertIn("different request", caught.exception.detail)

    def test_revisions_are_loaded_newest_first(self):
        db = Mock(); board = Mock(); board.board_id = "board"
        statement_result = Mock(); statement_result.__iter__ = lambda self: iter(["revision-2", "revision-1"])
        db.scalars.return_value = statement_result
        self.assertEqual(PcbService(db).revisions_for_board(board), ["revision-2", "revision-1"])
        db.scalars.assert_called_once()

    def test_project_boards_are_loaded_most_recent_first(self):
        db = Mock(); db.scalars.return_value = iter(["recent", "older"])
        self.assertEqual(PcbService(db).boards_for_project("project"), ["recent", "older"])

    def test_drc_findings_do_not_block_a_revision_commit(self):
        report = ValidationReport(uuid.uuid4(), 1, (Violation("DRC.BASIC", ValidationCategory.DRC, Severity.ERROR, "clearance", "Clearance", ()),))
        self.assertTrue(commit_is_structurally_safe(report))

    def test_structural_errors_block_a_revision_commit(self):
        report = ValidationReport(uuid.uuid4(), 1, (Violation("STRUCTURAL.CONSISTENCY", ValidationCategory.STRUCTURAL, Severity.ERROR, "broken", "Broken", ()),))
        self.assertFalse(commit_is_structurally_safe(report))

    def test_catalog_operation_materializes_catalog_ids_as_canonical_ids(self):
        component_version_id, footprint_version_id, pin_id, pad_id = (uuid.uuid4() for _ in range(4))
        component = SimpleNamespace(component_definition_version_id=component_version_id, canonical_payload={"generic_type": "connector", "pins": [{"pin_id": str(pin_id), "number": "1", "name": "Pin 1", "electrical_type": "passive", "required": False}]})
        footprint = SimpleNamespace(footprint_definition_version_id=footprint_version_id, canonical_payload={"name": "Connector-1", "pads": [{"pad_id": str(pad_id), "number": "1", "x_nm": 0, "y_nm": 0, "size_x_nm": 1_000_000, "size_y_nm": 1_000_000, "copper_sides": ["top"]}]})
        footprint.canonical_payload.update({"license": "CC-BY-SA-4.0", "source_type": "kicad", "graphics": [{"kind": "circle", "layer": "silkscreen", "points": [{"x": 0, "y": 0}], "radius_nm": 2_000_000}]})
        footprint.canonical_payload["pads"][0].update({"shape": "oval", "rotation_degrees": 90})
        db = Mock(); db.scalar.side_effect = [component, footprint]
        operation = {"operation_id": str(uuid.uuid4()), "operation_version": 1, "type": "add_catalog_library_entry", "payload": {"component_definition_version_id": str(component_version_id), "footprint_definition_version_id": str(footprint_version_id)}}
        canonical = rectangular_two_layer_board("board", 10_000_000, 10_000_000)
        materialized = PcbService(db)._materialize_catalog_operations(uuid.uuid4(), canonical, [operation])[0]
        self.assertEqual(materialized["payload"]["component_definition"]["pins"][0]["id"], str(pin_id))
        self.assertEqual(materialized["payload"]["footprint_definition"]["pads"][0]["id"], str(pad_id))
        from server.domain.commands import apply_operation
        hydrated = apply_operation(canonical, materialized).footprint_definitions[-1]
        self.assertEqual(hydrated.license, "CC-BY-SA-4.0")
        self.assertEqual(hydrated.pads[0].shape, "oval")
        self.assertEqual(hydrated.pads[0].rotation_degrees, 90)
        self.assertEqual(hydrated.graphics[0].radius_nm, 2_000_000)

    def test_preview_applies_commands_without_writing_a_revision(self):
        canonical = rectangular_two_layer_board("board", 10_000_000, 10_000_000)
        revision_id = uuid.uuid4()
        db = Mock()
        service = PcbService(db)
        service.revision_for_board = Mock(return_value=SimpleNamespace(revision_id=revision_id, revision=1, canonical_payload=to_payload(canonical)))
        board = SimpleNamespace(project_id=uuid.uuid4())
        operation = {"operation_id": str(uuid.uuid4()), "operation_version": 1, "type": "create_net", "payload": {"net_id": str(uuid.uuid4()), "name": "VCC"}}
        preview, report, connectivity = service.preview(board, revision_id, [operation])
        self.assertEqual(preview.nets[0].name, "VCC")
        self.assertEqual(preview.revision, 1)
        self.assertEqual(report.board_id, canonical.id)
        self.assertIn("islands", connectivity)
        db.add_all.assert_not_called()
        db.commit.assert_not_called()
