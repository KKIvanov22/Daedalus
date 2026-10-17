import unittest
import uuid
from dataclasses import replace

from pydantic import ValidationError

from server.domain.commands import apply_operation
from server.domain.serialization import from_payload, to_payload
from server.domain.templates import rectangular_two_layer_board
from server.importers.kicad_footprint import parse_footprint
from server.importers.kicad_sexpr import KicadImportError
from server.schemas.pcb_catalog import FootprintDefinitionPayload


SOURCE = b'''(footprint "Example" (version 20240108)
 (fp_line (start -2 -2) (end 2 -2) (stroke (width 0.12)) (layer "F.SilkS"))
 (fp_arc (start -1 0) (mid 0 -1) (end 1 0) (stroke (width 0.1)) (layer "F.Fab"))
 (fp_circle (center 0 0) (end 0 1.5) (stroke (width 0.1)) (layer "F.SilkS"))
 (fp_rect (start -3 -3) (end 3 3) (stroke (width 0.05)) (layer "F.CrtYd"))
 (property "Reference" "REF**" (at 0 -4 90) (layer "F.SilkS") (effects (font (size 1 1))))
 (pad "1" thru_hole rect (at -1 0 90) (size 2 3) (drill 0.8) (layers "*.Cu" "*.Mask"))
 (pad "1" smd roundrect (at 1 0) (size 1 2) (layers "F.Cu" "F.Paste") (roundrect_rratio 0.2))
 (pad "" np_thru_hole circle (at 0 2) (size 1 1) (drill 1) (layers "*.Cu" "*.Mask"))
 (model "${KICAD9_3DMODEL_DIR}/Test.3dshapes/Example.wrl"
  (offset (xyz 1 2 3)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 90))))'''


class KiCadFootprintTests(unittest.TestCase):
    def setUp(self):
        self.board = rectangular_two_layer_board("test", 30_000_000, 30_000_000)
        self.layers = {layer.name: layer.id for layer in self.board.layers if layer.name.endswith(".Cu")}
        self.namespace = uuid.uuid4()

    def test_preserves_graphics_drills_shapes_and_model_transforms(self):
        parsed = parse_footprint(SOURCE, self.namespace, self.layers)
        footprint = parsed.footprint
        self.assertEqual([pad.shape for pad in footprint.pads], ["rect", "roundrect", "circle"])
        self.assertEqual(footprint.pads[0].rotation_degrees, 270)
        self.assertEqual(footprint.pads[1].roundrect_ratio, 0.2)
        self.assertTrue(footprint.pads[1].paste_enabled)
        self.assertFalse(footprint.pads[2].plated)
        self.assertEqual(footprint.pads[2].copper_layer_ids, ())
        self.assertEqual(len({pad.id for pad in footprint.pads}), 3)
        self.assertEqual(parsed.model_references[0].translation_mm, (1, 2, 3))
        self.assertTrue(footprint.courtyard)
        self.assertGreater(len(footprint.graphics), 10)
        self.assertEqual(parse_footprint(SOURCE, self.namespace, self.layers), parsed)
        board = replace(self.board, footprint_definitions=[footprint])
        self.assertEqual(from_payload(to_payload(board)), board)

    def test_catalog_round_trip_and_placement_keep_duplicate_pads_and_holes(self):
        footprint = parse_footprint(SOURCE, self.namespace, self.layers).footprint
        definition_id, pin_id = uuid.uuid4(), uuid.uuid4()
        added = apply_operation(self.board, {"type": "add_catalog_library_entry", "payload": {
            "component_definition": {"id": str(definition_id), "generic_type": "test", "pins": [{"id": str(pin_id), "number": "1"}]},
            "footprint_definition": to_payload(footprint),
        }})
        self.assertEqual(added.footprint_definitions[-1], footprint)
        component_id = uuid.uuid4()
        placed = apply_operation(added, {"type": "place_component", "payload": {
            "component_id": str(component_id), "definition_id": str(definition_id), "footprint_id": str(footprint.id),
            "reference": "U1", "position": {"x": 10_000_000, "y": 10_000_000},
            "terminal_ids": {str(pad.id): str(uuid.uuid4()) for pad in footprint.pads if pad.copper_layer_ids},
        }})
        self.assertEqual(len(placed.terminals), 2)
        self.assertEqual({terminal.pin_id for terminal in placed.terminals}, {pin_id})

    def test_rejects_unsupported_copper_instead_of_silently_losing_it(self):
        for source in (SOURCE.replace(b"smd roundrect", b"smd custom"), SOURCE.replace(b"(drill 0.8)", b"(drill oval 0.8 1.2)"), SOURCE.replace(b"(xyz 1 1 1)", b"(xyz nan 1 1)")):
            with self.subTest(source=source), self.assertRaises(KicadImportError):
                parse_footprint(source, self.namespace, self.layers, strict=False)

    def test_reports_unsupported_graphics_and_never_reads_model_path(self):
        source = SOURCE.replace(b'(fp_line', b'(fp_bezier', 1)
        with self.assertRaisesRegex(KicadImportError, "graphic"):
            parse_footprint(source, self.namespace, self.layers)
        parsed = parse_footprint(source.replace(b"${KICAD9_3DMODEL_DIR}/Test.3dshapes/Example.wrl", b"../../private/model.wrl"), self.namespace, self.layers, strict=False)
        self.assertEqual(len(parsed.warnings), 1)
        self.assertEqual(parsed.model_references[0].path, "../../private/model.wrl")

    def test_legacy_center_start_sweep_arcs_keep_their_original_corner(self):
        source = b'''(module "Legacy" (fp_arc (start 12 -4) (end 14 -4) (angle -90) (layer F.SilkS) (width 0.12)))'''
        graphics = parse_footprint(source, self.namespace, self.layers).footprint.graphics
        self.assertEqual(graphics[0].points[0].x, 14_000_000)
        self.assertEqual(graphics[-1].points[-1].x, 12_000_000)
        self.assertEqual(graphics[-1].points[-1].y, -6_000_000)

    def test_schema_preserves_metadata_and_rejects_external_models(self):
        pad = {"pad_id": uuid.uuid4(), "number": "1", "x_nm": 0, "y_nm": 0, "size_x_nm": 2_000_000, "size_y_nm": 1_000_000, "copper_sides": ["top"], "shape": "oval"}
        payload = FootprintDefinitionPayload(name="example", pads=[pad], license="CC-BY-SA-4.0", graphics=[{"kind": "circle", "layer": "silkscreen", "points": [{"x": 0, "y": 0}], "radius_nm": 100_000}])
        self.assertEqual(payload.model_dump()["pads"][0]["shape"], "oval")
        with self.assertRaises(ValidationError):
            FootprintDefinitionPayload(name="bad", pads=[pad], models=[{"id": "test", "uri": "https://example.com/model.glb", "sha256": "0" * 64}])


if __name__ == "__main__":
    unittest.main()
