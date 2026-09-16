import unittest
import uuid

from server.domain.commands import CommandError, apply_operations
from server.domain.serialization import from_payload, to_payload
from server.domain.templates import rectangular_two_layer_board


class BoardCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.board = rectangular_two_layer_board("native", 100_000_000, 80_000_000)
        self.layer_id = self.board.layers[0].id
        self.net_id = uuid.uuid4()

    def operation(self, kind: str, payload: dict) -> dict:
        return {"operation_id": str(uuid.uuid4()), "operation_version": 1, "type": kind, "payload": payload}

    def test_snapshot_round_trip_preserves_native_board(self) -> None:
        self.assertEqual(to_payload(from_payload(to_payload(self.board))), to_payload(self.board))

    def test_operations_create_net_and_track_as_one_commit(self) -> None:
        next_board = apply_operations(self.board, [
            self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"}),
            self.operation("add_track_segment", {"track_id": str(uuid.uuid4()), "net_id": str(self.net_id), "layer_id": str(self.layer_id), "width_nm": 200_000, "start": {"x": 1_000_000, "y": 1_000_000}, "end": {"x": 2_000_000, "y": 1_000_000}}),
        ])
        self.assertEqual(next_board.revision, 2)
        self.assertEqual(next_board.nets[0].name, "VCC")
        self.assertEqual(len(next_board.traces), 1)

    def test_rejects_duplicate_operation_id(self) -> None:
        operation = self.operation("create_net", {"net_id": str(self.net_id), "name": "VCC"})
        with self.assertRaises(CommandError): apply_operations(self.board, [operation, operation])
