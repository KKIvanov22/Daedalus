from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import sleep

from fastapi import HTTPException

from server.api.routers.assistant import authorized_snapshot
from server.assistant.context import BoardProjection
from server.assistant.dcp import envelope_adapter, packet
from server.assistant.projection_cache import RevisionProjectionCache
from server.assistant.reads import CursorCodec, ReadRequest, ReadTools
from server.domain.board import Layer, LayerKind, Trace, Via, ViaType, Zone
from server.domain.geometry import LineSegment, Point2D, Polygon
from server.domain.serialization import to_payload
from server.services.rate_limit_service import RateLimitExceeded
from test_assistant_context import fixture


class AssistantReadTests(unittest.TestCase):
    def setUp(self):
        self.board = fixture(8)
        self.tools = ReadTools(BoardProjection(self.board), CursorCodec("test-secret"))

    def read(self, tool, **kwargs):
        result = self.tools.execute(ReadRequest(expected_rev=1, tool=tool, **kwargs))
        envelope_adapter.validate_python(packet(result))
        return result

    def test_paginate_members_without_duplicates(self):
        members = []
        cursor = None
        while True:
            result = self.read("get_net", target="shared", limit=3, cursor=cursor)
            members.extend(member["uid"] for member in result.data["members"])
            cursor = result.data["next_cursor"]
            if not cursor:
                self.assertEqual(result.status, "ok")
                break
            self.assertEqual(result.status, "partial")
        self.assertEqual(set(members), {str(item.id) for item in self.board.components})
        self.assertEqual(len(members), 8)

    def test_cursor_rejects_tampering_scope_changes_and_cross_board(self):
        cursor = self.read("get_net", target="shared", limit=3).data["next_cursor"]
        self.assertEqual(self.read("get_net", target="shared", limit=3, cursor=cursor + "tamper").status, "invalid_request")
        self.assertEqual(self.read("get_net", target="shared", limit=4, cursor=cursor).status, "invalid_request")
        tools = ReadTools(BoardProjection(fixture()), CursorCodec("test-secret"))
        result = tools.execute(ReadRequest(expected_rev=1, tool="get_net", target="shared", limit=3, cursor=cursor))
        self.assertEqual(result.status, "invalid_request")

    def test_stale_revision_never_executes_domain_read(self):
        with patch.object(self.tools, "_read") as read:
            result = self.tools.execute(ReadRequest(expected_rev=99, tool="run_drc"))
            self.assertEqual(result.status, "stale_revision")
            read.assert_not_called()

    def test_unknown_target_is_structured_error(self):
        self.assertEqual(self.read("get_component", target="missing").status, "invalid_request")
        self.assertEqual(self.read("get_component", target="shared").status, "invalid_request")

    def test_missing_stackup_data_remains_unknown(self):
        result = self.read("get_stackup")
        self.assertIsNone(result.data["board_thickness_nm"])
        self.assertTrue(result.data["limitations"])

    def test_domain_validation_has_revision_bound_ids(self):
        first, second = self.read("run_erc"), self.read("run_erc")
        self.assertEqual(first.data, second.data)
        self.assertIn("configuration_sha256", first.data)

    def test_geometry_pages_filter_region_layer_net_and_preserve_trace_identity(self):
        front = Layer(uuid.uuid4(), 0, "F.Cu", LayerKind.COPPER_SIGNAL)
        back = Layer(uuid.uuid4(), 1, "B.Cu", LayerKind.COPPER_SIGNAL)
        self.board.layers = [front, back]
        net = self.board.nets[0]
        trace = Trace(uuid.uuid4(), net.id, front.id, 100000, (LineSegment(Point2D(0, 0), Point2D(1000000, 0)), LineSegment(Point2D(1000000, 0), Point2D(1000000, 1000000))))
        self.board.traces = [trace, replace(trace, id=uuid.uuid4(), layer_id=back.id)]
        self.board.terminals = [replace(item, layer_ids=(front.id,)) for item in self.board.terminals]
        self.board.vias = [Via(uuid.uuid4(), net.id, Point2D(500000, 0), ViaType.THROUGH, 500000, 250000, front.id, back.id)]
        self.tools = ReadTools(BoardProjection(self.board), CursorCodec("test-secret"))
        options = {"area_um": (-100, -100, 1200, 1200), "layers": ["F.Cu"], "nets": ["shared"], "limit": 2}
        cursor = None
        segments, vias, pads = [], [], []
        for _ in range(10):
            result = self.read("get_geometry_slice", **options, cursor=cursor)
            self.assertIn(result.status, ("ok", "partial"))
            data = result.data
            envelope_adapter.validate_python(data["geometry"])
            segments.extend(data["geometry"]["segments"])
            vias.extend(data["geometry"]["vias"])
            pads.extend(data["pads"])
            cursor = data["geometry"]["next_cursor"]
            if cursor is None:
                break
        self.assertIsNone(cursor)
        self.assertEqual(len(segments), 2)
        self.assertEqual({row[0] for row in segments}, {str(trace.id)})
        self.assertEqual(len(vias), 1)
        self.assertEqual(len(pads), 8)
        outside = self.read("get_geometry_slice", area_um=(2000, 2000, 3000, 3000), layers=["F.Cu"])
        self.assertEqual(outside.data["total_rows"], 0)
        self.assertEqual(self.read("get_geometry_slice", area_um=(0, 0, 100, 100), layers=["unknown"]).status, "invalid_request")

    def test_foreign_board_is_not_charged_or_disclosed(self):
        limiter = Mock()
        with patch("server.api.routers.assistant.PcbService") as service:
            service.return_value.board_for_owner.return_value = None
            with patch("server.api.routers.assistant.projection_cache.get_or_build") as get_or_build:
                with self.assertRaises(HTTPException) as error:
                    authorized_snapshot(uuid.uuid4(), SimpleNamespace(user_id=uuid.uuid4()), Mock(), limiter, 1)
            self.assertEqual(error.exception.status_code, 404)
            limiter.check.assert_not_called()
            get_or_build.assert_not_called()

    def test_geometry_uses_actual_zone_fill_not_outline_area(self):
        front = Layer(uuid.uuid4(), 0, "F.Cu", LayerKind.COPPER_SIGNAL)
        self.board.layers = [front]
        self.board.terminals = []
        self.board.outline = Polygon((Point2D(0, 0), Point2D(10000000, 0), Point2D(0, 10000000)))
        self.board.zones = [Zone(uuid.uuid4(), self.board.nets[0].id, (front.id,), Polygon((Point2D(0, 0), Point2D(10000000, 0), Point2D(10000000, 10000000), Point2D(0, 10000000))))]
        self.tools = ReadTools(BoardProjection(self.board), CursorCodec("test-secret"))
        result = self.read("get_geometry_slice", area_um=(0, 0, 10000, 10000), layers=["F.Cu"])
        self.assertEqual(result.status, "ok")
        zones = result.data["geometry"]["zones"]
        self.assertGreater(len(zones), 0)
        # The canonical triangular board clips the square zone before edge clearance.
        self.assertLess(sum(zone["filled_area_um2"] for zone in zones), 50000000)

    def test_gateway_rejects_stale_revision_and_exhausted_budget(self):
        limiter = Mock()
        with patch("server.api.routers.assistant.PcbService") as service:
            service.return_value.board_for_owner.return_value = object()
            service.return_value.current_revision_metadata_for_board.return_value = (uuid.uuid4(), 2)
            with self.assertRaises(HTTPException) as error:
                authorized_snapshot(self.board.id, SimpleNamespace(user_id=uuid.uuid4()), Mock(), limiter, 1)
            self.assertEqual(error.exception.status_code, 409)
            limiter.check.side_effect = RateLimitExceeded(9)
            with self.assertRaises(HTTPException) as error:
                authorized_snapshot(self.board.id, SimpleNamespace(user_id=uuid.uuid4()), Mock(), limiter, 2)
            self.assertEqual(error.exception.status_code, 429)
            self.assertEqual(error.exception.headers["Retry-After"], "9")

    def test_revision_projection_cache_reuses_and_replaces_board_snapshots(self):
        cache = RevisionProjectionCache(100)
        board_id, first_revision, second_revision = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        calls = []

        def loader(size):
            def build():
                calls.append(size)
                return BoardProjection(self.board), size
            return build

        first = cache.get_or_build(board_id, first_revision, loader(60))
        self.assertIs(cache.get_or_build(board_id, first_revision, loader(60)), first)
        self.assertEqual(calls, [60])
        second = cache.get_or_build(board_id, second_revision, loader(60))
        self.assertIsNot(second, first)
        self.assertEqual(cache.entries, 1)
        self.assertEqual(cache.estimated_bytes, 60)

    def test_revision_projection_cache_coalesces_concurrent_cold_reads(self):
        cache = RevisionProjectionCache(100)
        board_id, revision_id = uuid.uuid4(), uuid.uuid4()
        started = Event()
        calls = []

        def build():
            calls.append(1)
            started.set()
            sleep(0.02)
            return BoardProjection(self.board), 60

        with ThreadPoolExecutor(max_workers=8) as workers:
            futures = [workers.submit(cache.get_or_build, board_id, revision_id, build) for _ in range(8)]
            self.assertTrue(started.wait(timeout=2))
            projections = [future.result(timeout=2) for future in futures]

        self.assertEqual(len(calls), 1)
        self.assertTrue(all(item is projections[0] for item in projections))
