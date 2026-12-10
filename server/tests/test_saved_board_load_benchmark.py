import unittest
from unittest.mock import patch

import httpx

from server.domain.serialization import to_payload
from server.domain.validation import StructuralRule
from server.importers.kicad import import_kicad_pcb
from server.importers.kicad_sexpr import KicadImportError, _parse
from tools.benchmark_saved_board_load import DEFAULT_MANIFEST, authenticated_request, expected_membership_component_ids, kicad_fixture, run


class SavedBoardLoadFixtureTests(unittest.TestCase):
    def test_long_running_benchmark_refreshes_expired_access_session(self):
        requests = []

        def responder(request):
            requests.append((request.url.path, request.headers.get("Authorization")))
            if request.url.path == "/projects" and request.headers.get("Authorization") == "Bearer expired":
                return httpx.Response(401)
            if request.url.path == "/auth/refresh":
                return httpx.Response(200, json={"access_token": "renewed", "refresh_token": "rotated"})
            if request.url.path == "/projects" and request.headers.get("Authorization") == "Bearer renewed":
                return httpx.Response(201)
            return httpx.Response(500)

        with httpx.Client(base_url="https://api.test", transport=httpx.MockTransport(responder), headers={"Authorization": "Bearer expired"}) as client:
            session = {"refresh_token": "original-refresh"}
            response = authenticated_request(client, session, "POST", "/projects", json={"name": "fixture"})

        self.assertEqual(response.status_code, 201)
        self.assertEqual(session["refresh_token"], "rotated")
        self.assertEqual(requests, [
            ("/projects", "Bearer expired"),
            ("/auth/refresh", "Bearer expired"),
            ("/projects", "Bearer renewed"),
        ])

    def test_shared_return_fixture_roundtrips_exact_population_and_membership(self):
        source, selected, target, _ = kicad_fixture(8, "shared_return", 809)
        repeated, _, _, _ = kicad_fixture(8, "shared_return", 809)
        board, report = import_kicad_pcb(source, source_name="scope-load-shared_return-809.kicad_pcb")

        self.assertEqual(source, repeated)
        self.assertEqual(len(board.components), 8)
        self.assertEqual(len(board.terminals), 16)
        self.assertEqual(len(board.component_definitions), 1)
        self.assertEqual(len(board.footprint_definitions), 1)
        self.assertEqual(report.components_imported, 8)
        self.assertEqual(board.components[int(selected[1:]) - 1].reference, selected)
        return_net = next(item for item in board.nets if item.name == "Shared_Return")
        self.assertEqual(target.split("/"), ["net", str(next(i for i, item in enumerate(board.nets, 1) if item.id == return_net.id))])
        self.assertEqual(len(return_net.terminal_ids), 8)
        self.assertEqual(expected_membership_component_ids(to_payload(board), str(return_net.id)), {str(item.id) for item in board.components})
        self.assertEqual(StructuralRule().evaluate(board), [])

    def test_local_island_fixture_keeps_input_and_output_scopes_disjoint(self):
        source, _, _, _ = kicad_fixture(8, "local_islands", 809)
        board, report = import_kicad_pcb(source, source_name="scope-load-local_islands-809.kicad_pcb")

        self.assertEqual(len(board.components), 8)
        self.assertEqual(len(board.terminals), 16)
        self.assertEqual(report.nets_imported, 4)
        self.assertEqual({net.name: len(net.terminal_ids) for net in board.nets}, {
            "Input_0": 4, "Output_0": 4, "Input_1": 4, "Output_1": 4,
        })
        input_zero = next(item for item in board.nets if item.name == "Input_0")
        self.assertEqual(len(expected_membership_component_ids(to_payload(board), str(input_zero.id))), 4)

    def test_fixture_refuses_invalid_size_topology_and_seed(self):
        for args in ((6, "shared_return", 1), (12, "other", 1), (4, "local_islands", -1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                kicad_fixture(*args)

    def test_explicit_zero_component_override_fails_before_network_access(self):
        with patch("tools.benchmark_saved_board_load.httpx.Client") as client:
            with self.assertRaisesRegex(ValueError, "components must be a multiple of four"):
                run("http://127.0.0.1:8000", DEFAULT_MANIFEST, components=0)
        client.assert_not_called()

    def test_s_expression_node_limit_still_fails_closed(self):
        with patch("server.importers.kicad_sexpr.MAX_NODES", 5):
            with self.assertRaisesRegex(KicadImportError, "too many syntax nodes"):
                _parse("(root a b c)")


if __name__ == "__main__":
    unittest.main()
