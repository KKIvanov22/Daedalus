from dataclasses import replace
import json
import unittest
import uuid

from pydantic import ValidationError

from server.assistant.context import BoardProjection
from server.assistant.dcp import envelope_adapter, packet
from server.assistant.orchestrator import RoutingSummaryArgs, SearchComponentsArgs
from server.assistant.reads import CursorCodec, ReadRequest, ReadTools
from server.domain.board import Layer, LayerKind, Net, Trace, Via, ViaType, Zone
from server.domain.geometry import LineSegment, Point2D, Polygon
from test_assistant_context import fixture


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.board = fixture(8)

    def read(self, tool, *, board=None, **kwargs):
        result = ReadTools(BoardProjection(board or self.board), CursorCodec("inspection-test")).execute(ReadRequest(expected_rev=1, tool=tool, **kwargs))
        envelope_adapter.validate_python(packet(result))
        return result

    def routed_board(self):
        front = Layer(uuid.uuid4(), 0, "F.Cu", LayerKind.COPPER_SIGNAL)
        back = Layer(uuid.uuid4(), 2, "B.Cu", LayerKind.COPPER_SIGNAL)
        dielectric = Layer(uuid.uuid4(), 1, "Core", LayerKind.DIELECTRIC)
        self.board.layers = [front, dielectric, back]
        self.board.outline = Polygon((Point2D(0, 0), Point2D(20000000, 0), Point2D(20000000, 20000000), Point2D(0, 20000000)))
        net = self.board.nets[0]
        self.board.traces = [Trace(uuid.uuid4(), net.id, front.id, 150001, (LineSegment(Point2D(1000000, 1000000), Point2D(4000000, 5000000)),)),
                             Trace(uuid.uuid4(), net.id, back.id, 250003, (LineSegment(Point2D(1000000, 1000000), Point2D(7000000, 1000000)),))]
        self.board.vias = [Via(uuid.uuid4(), net.id, Point2D(1000000, 1000000), ViaType.THROUGH, 500000, 250000, front.id, back.id)]
        self.board.terminals = [replace(item, position=Point2D(1000000, 1000000), layer_ids=(front.id, back.id)) for item in self.board.terminals]
        return front, back, net

    def test_literal_unicode_terms_and_filters_use_saved_inventory(self):
        self.board.component_definitions[0] = replace(self.board.component_definitions[0], description="Straße sensor [.*]", manufacturer="Example", mpn="ABC-42")
        self.board.components[0] = replace(self.board.components[0], side="bottom", fitted=False, value="0")
        result = self.read("search_components", query="STRASSE 0", component_kind="PASSIVE", side="bottom", fitted=False, nets=["shared"])
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.data["total_matches"], 1)
        self.assertEqual(result.data["components"][0]["uid"], str(self.board.components[0].id))
        self.assertEqual(result.data["components"][0]["matched_fields"], ["value", "description"])
        self.assertEqual(result.data["components"][0]["mpn"], "ABC-42")
        self.assertEqual(self.read("search_components", query="[.*]").data["total_matches"], 8)
        self.assertEqual(self.read("search_components", query="[abc]").data["total_matches"], 0)
        self.assertEqual(self.read("search_components", query="sensor", fitted=True).data["total_matches"], 7)
        self.assertEqual(self.read("search_components", query="", nets=["U1"]).status, "invalid_request")

    def test_byte_bounded_search_pages_preserve_duplicate_references_and_bind_scope(self):
        self.board = fixture(120)
        label = "\U0001f9ea"*300
        self.board.components = [replace(item, reference=label, value=label) for item in self.board.components]
        self.board.component_definitions[0] = replace(self.board.component_definitions[0], generic_type=label[:100], mpn=label, manufacturer=label, name=label)
        self.board.footprint_definitions[0] = replace(self.board.footprint_definitions[0], name=label)
        self.board.nets.extend(Net(uuid.uuid4(), f"n{x}") for x in range(99))
        query = {"query": label[:200], "component_kind": label[:100], "nets": [str(net.id) for net in self.board.nets], "limit": 200}
        rows, cursor = [], None
        while True:
            result = self.read("search_components", **query, cursor=cursor)
            self.assertLess(len(json.dumps(result.data["components"], ensure_ascii=True).encode()), 24500)
            self.assertLess(len(json.dumps(packet(result), ensure_ascii=True).encode()), 24000)
            rows.extend(result.data["components"])
            cursor = result.data["next_cursor"]
            if cursor is None:
                break
            self.assertLess(len(cursor), 2048)
            self.assertEqual(self.read("search_components", **{**query, "query": "other"}, cursor=cursor).status, "invalid_request")
        self.assertEqual(len(rows), 120)
        self.assertEqual(len({row["uid"] for row in rows}), 120)
        self.assertTrue(all(set(row["truncated_fields"]) == {"ref", "value", "mpn", "manufacturer", "name", "footprint"} for row in rows))
        self.assertEqual(self.read("get_component", target=rows[0]["uid"]).data["component"]["ref"], label)

    def test_search_cursor_rejects_changed_filters_owner_board_revision_and_tampering(self):
        first = self.read("search_components", query="", limit=2)
        cursor = first.data["next_cursor"]
        for change in ({"fitted": True}, {"side": "top"}, {"limit": 3}, {"component_kind": "passive"}, {"nets": ["shared"]}):
            self.assertEqual(self.read("search_components", query="", **{"limit": 2, **change}, cursor=cursor).status, "invalid_request")
        self.assertEqual(self.read("search_components", query="", limit=2, cursor=cursor+"tamper").status, "invalid_request")
        self.assertEqual(self.read("search_components", board=fixture(), query="", limit=2, cursor=cursor).status, "invalid_request")
        self.board.revision = 2
        tools = ReadTools(BoardProjection(self.board), CursorCodec("inspection-test"))
        self.assertEqual(tools.execute(ReadRequest(expected_rev=2, tool="search_components", limit=2, cursor=cursor)).status, "invalid_request")

    def test_whole_net_aggregates_exact_widths_and_unique_physical_objects(self):
        front, back, net = self.routed_board()
        other = Net(uuid.uuid4(), "OTHER")
        self.board.nets.append(other)
        self.board.traces.append(replace(self.board.traces[0], id=uuid.uuid4(), net_id=other.id, width_nm=999999))
        first = self.read("get_routing_summary", target="shared", limit=1)
        self.assertEqual(first.status, "partial")
        totals = first.data["totals"]
        self.assertEqual(totals["centerline_length_mm"], 11)
        self.assertEqual((totals["width_min_nm"], totals["width_max_nm"]), (150001, 250003))
        self.assertEqual(totals["via_count"], 1)
        self.assertEqual(totals["physical_pad_count"], 8)
        second = self.read("get_routing_summary", target=str(net.id), layers=[str(back.id), "F.Cu"], limit=1, cursor=first.data["next_cursor"])
        self.assertEqual(second.status, "ok")
        self.assertEqual(second.data["totals"], totals)
        self.assertEqual(sum(row["via_count"] for row in first.data["layers"]+second.data["layers"]), 2)
        self.assertEqual(first.data["routing_status"], "not_evaluated")
        filtered = self.read("get_routing_summary", target="shared", layers=["F.Cu"]).data
        self.assertEqual(filtered["totals"]["centerline_length_mm"], 5)
        self.assertEqual(filtered["totals"]["trace_count"], 1)

    def test_region_clips_centerlines_and_counts_centers_at_closed_boundaries(self):
        self.routed_board()
        result = self.read("get_routing_summary", target="shared", layers=["F.Cu"], area_um=[1000, 1000, 2500, 3000]).data
        self.assertAlmostEqual(result["totals"]["centerline_length_mm"], 2.5)
        self.assertEqual(result["totals"]["via_count"], 1)
        self.assertEqual(result["totals"]["physical_pad_count"], 8)
        empty = self.read("get_routing_summary", target="shared", area_um=[10000, 10000, 11000, 11000]).data
        self.assertEqual(empty["totals"]["centerline_length_mm"], 0)
        self.assertIsNone(empty["totals"]["width_min_nm"])
        self.assertEqual(empty["totals"]["physical_pad_count"], 0)

    def test_zone_area_is_derived_union_not_outlines_or_double_counted_overlaps(self):
        front, back, net = self.routed_board()
        outline = Polygon((Point2D(2000000, 2000000), Point2D(8000000, 2000000), Point2D(8000000, 8000000), Point2D(2000000, 8000000)))
        zone = Zone(uuid.uuid4(), net.id, (front.id,), outline)
        self.board.zones = [zone]
        single = self.read("get_routing_summary", target="shared").data["totals"]["filled_zone_area_mm2"]
        self.assertGreater(single, 0)
        self.board.zones.append(replace(zone, id=uuid.uuid4()))
        self.assertAlmostEqual(self.read("get_routing_summary", target="shared").data["totals"]["filled_zone_area_mm2"], single)
        clipped = self.read("get_routing_summary", target="shared", area_um=[3000, 3000, 4000, 4000]).data["totals"]["filled_zone_area_mm2"]
        self.assertAlmostEqual(clipped, 1)
        self.board.zones = [replace(zone, keepout=True)]
        self.assertEqual(self.read("get_routing_summary", target="shared").data["totals"]["filled_zone_area_mm2"], 0)

    def test_routing_scope_and_cursors_reject_unknown_ambiguous_disabled_and_changed_inputs(self):
        front, back, net = self.routed_board()
        cursor = self.read("get_routing_summary", target="shared", limit=1).data["next_cursor"]
        for change in ({"layers": ["F.Cu"]}, {"area_um": [0, 0, 10000, 10000]}, {"limit": 2}):
            self.assertEqual(self.read("get_routing_summary", target="shared", **{"limit": 1, **change}, cursor=cursor).status, "invalid_request")
        for values in ({"target": "U1"}, {"target": "missing"}, {"target": "shared", "layers": ["Core"]}, {"target": "shared", "area_um": [0, 0, 0, 1]}):
            self.assertEqual(self.read("get_routing_summary", **values).status, "invalid_request")
        self.board.layers[2] = replace(back, name="F.Cu")
        self.assertEqual(self.read("get_routing_summary", target="shared", layers=["F.Cu"]).status, "invalid_request")
        self.assertEqual(self.read("get_routing_summary", target="shared", layers=[str(front.id)]).status, "ok")
        self.board.layers[0] = replace(front, enabled=False)
        self.assertEqual(self.read("get_routing_summary", target="shared", layers=[str(front.id)]).status, "invalid_request")

    def test_public_and_model_arguments_reject_boolean_coordinates_and_fitted_strings(self):
        for model, args in ((ReadRequest, {"expected_rev": 1, "tool": "get_routing_summary", "area_um": [False, 0, 1, 1]}),
                            (ReadRequest, {"expected_rev": 1, "tool": "search_components", "fitted": "false"}),
                            (RoutingSummaryArgs, {"target": "shared", "layers": [], "area_um": [0, 0, True, 1], "limit": 1, "cursor": None}),
                            (SearchComponentsArgs, {"query": "", "component_kind": None, "side": None, "fitted": 0, "nets": [], "limit": 1, "cursor": None})):
            with self.assertRaises(ValidationError):
                model.model_validate(args)

    def test_ten_thousand_components_return_a_bounded_inventory_page(self):
        self.board = fixture(10000)
        result = self.read("search_components", limit=50)
        self.assertEqual(result.data["total_matches"], 10000)
        self.assertLessEqual(len(result.data["components"]), 50)
        self.assertLess(len(json.dumps(packet(result)).encode()), 32000)
        self.assertEqual(len(result.data["components"][0].get("pins", [])), 0)
