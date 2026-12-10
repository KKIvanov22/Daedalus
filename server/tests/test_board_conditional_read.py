from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid

from starlette.requests import Request

from server.api.routers.pcb import get_board


class BoardConditionalReadTests(unittest.TestCase):
    def test_matching_etag_returns_before_loading_jsonb_revision(self):
        board_id, revision_id, owner_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        board = SimpleNamespace(board_id=board_id, current_revision=7)
        request = Request({
            "type": "http", "method": "GET", "path": f"/boards/{board_id}", "raw_path": f"/boards/{board_id}".encode(),
            "query_string": b"", "headers": [(b"if-none-match", f'"{revision_id}"'.encode())],
            "scheme": "http", "server": ("test", 80), "client": ("127.0.0.1", 1234), "root_path": "",
        })

        with patch("server.api.routers.pcb.PcbService") as service_type:
            service = service_type.return_value
            service.board_for_owner.return_value = board
            service.current_revision_id_for_board.return_value = revision_id

            response = get_board(board_id, request, SimpleNamespace(user_id=owner_id), object())

        self.assertEqual(response.status_code, 304)
        self.assertEqual(response.headers["ETag"], f'"{revision_id}"')
        service.current_revision_id_for_board.assert_called_once_with(board)
        service.revision_by_id_for_board.assert_not_called()
        service.revision_for_board.assert_not_called()


if __name__ == "__main__":
    unittest.main()
