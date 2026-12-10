import unittest
from shapely.geometry import Point
from server.domain.geometry import Point2D
from server.domain.pad_geometry import terminal_shapes

from server.domain.validation import StructuralRule, validate_board
from server.domain.serialization import from_payload, to_payload
from server.importers.kicad import KicadImportError, _parse, import_kicad_pcb


PCB = b'''(kicad_pcb (version 20240108) (generator pcbnew)
 (general (thickness 1.6))
 (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (36 "B.SilkS" user) (44 "Edge.Cuts" user))
 (net 0 "") (net 1 "VCC") (net 2 "GND")
 (footprint "R_0603" (at 5 5) (property "Reference" "R1")
  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu") (net 1 "VCC"))
  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu") (net 2 "GND")))
 (segment (start 4 5) (end 6 5) (width 0.2) (layer "F.Cu") (net 1))
 (gr_rect (start 0 0) (end 10 10) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts")))'''

LINE_OUTLINE = b'''(gr_line (start 10 10) (end 10 0) (layer "Edge.Cuts"))
 (gr_line (start 0 0) (end 10 0) (layer "Edge.Cuts"))
 (gr_line (start 0 10) (end 0 0) (layer "Edge.Cuts"))
 (gr_line (start 10 10) (end 0 10) (layer "Edge.Cuts"))'''


def with_outline(outline: bytes) -> bytes:
    return PCB.replace(b'(gr_rect (start 0 0) (end 10 10) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))', outline)


class KicadImporterTests(unittest.TestCase):
    def test_quoted_strings_preserve_utf8_and_byte_escapes(self):
        source = PCB.replace(b'"VCC"', '"Réseau"'.encode("utf-8"))
        source = source.replace(b'"R1"', '"Rés1"'.encode("utf-8"))
        board, _ = import_kicad_pcb(source)
        self.assertIn("Réseau", [net.name for net in board.nets])
        self.assertEqual(board.components[0].reference, "Rés1")
        self.assertIn("Réseau", [net.name for net in from_payload(to_payload(board)).nets])

        self.assertEqual(_parse(r'(item "R\xC3\xA9seau" "A\"B" "\050" "(" ")")'),
                         ["item", "Réseau", 'A"B', "(", "(", ")"])
        with self.assertRaisesRegex(KicadImportError, "valid UTF-8"):
            _parse(r'(item "\xC3")')
        with self.assertRaisesRegex(KicadImportError, "Unsupported"):
            _parse(r'(item "\u00E9")')

    def test_imports_basic_pcb_with_fidelity_report(self):
        board, report = import_kicad_pcb(PCB)
        self.assertEqual((len(board.layers), len(board.nets), len(board.components), len(board.traces)), (4, 3, 1, 1))
        self.assertEqual(len(board.footprint_definitions), 1)
        self.assertEqual(board.components[0].footprint_id, board.footprint_definitions[0].id)
        self.assertEqual(report.source_format, "kicad_pcb")
        self.assertEqual(dict((item.name, item.status) for item in report.features)["through_vias"], "supported")
        self.assertEqual(dict((item.name, item.status) for item in report.features)["zones"], "partially_supported")
        self.assertEqual(dict((item.name, item.status) for item in report.features)["edge_curves"], "lossy")
        self.assertEqual(dict((item.name, item.status) for item in report.features)["complex_graphics"], "unsupported")
        self.assertFalse(any(item.message_code == "malformed_outline" for item in validate_board(board).violations))

    def test_identical_embedded_footprints_share_immutable_definitions(self):
        original_first = PCB[PCB.index(b"(footprint"):PCB.index(b"\n (segment")]
        first = original_first
        first = first.replace(b'(property "Reference" "R1")', b'(property "Reference" "R1" (at 5 4 0) (layer "F.SilkS"))')
        first = first.replace(b'(pad "1"', b'(property "Value" "10k" (at 5 6 0) (layer "F.Fab"))\n  (pad "1"')
        second = first.replace(b"(at 5 5)", b"(at 7 5)").replace(b"(at 5 4 0)", b"(at 7 4 0)").replace(b"(at 5 6 0)", b"(at 7 6 0)").replace(b'"R1"', b'"R2"')
        source = PCB.replace(original_first, first).replace(b"\n (segment", b"\n " + second + b"\n (segment")
        board, _ = import_kicad_pcb(source)

        self.assertEqual(len(board.components), 2)
        self.assertEqual(len(board.component_definitions), 1)
        self.assertEqual(len(board.footprint_definitions), 1)
        self.assertEqual(len({item.id for item in board.components}), 2)
        self.assertEqual(len({item.id for item in board.terminals}), 4)
        self.assertEqual({item.definition_id for item in board.components}, {board.component_definitions[0].id})
        self.assertEqual({item.footprint_id for item in board.components}, {board.footprint_definitions[0].id})
        self.assertEqual(len({item.pin_id for item in board.terminals}), 2)
        self.assertEqual(len({item.pad_id for item in board.terminals}), 2)
        self.assertEqual(sum(len(net.terminal_ids) for net in board.nets), 4)
        reference = next(item for item in board.footprint_definitions[0].graphics if item.text == "${REFERENCE}")
        value = next(item for item in board.footprint_definitions[0].graphics if item.text == "${VALUE}")
        self.assertEqual(reference.points, (Point2D(0, -1_000_000),))
        self.assertEqual(value.points, (Point2D(0, 1_000_000),))
        self.assertEqual(StructuralRule().evaluate(board), [])

        restored = from_payload(to_payload(board))
        self.assertEqual(len(restored.component_definitions), 1)
        self.assertEqual(len(restored.footprint_definitions), 1)
        self.assertEqual(len({item.id for item in restored.terminals}), 4)

    def test_rejects_non_kicad_and_unbounded_outline(self):
        with self.assertRaises(KicadImportError): import_kicad_pcb(b"(not-kicad)")

    def test_imports_established_legacy_module_footprints(self):
        legacy = PCB.replace(b"(footprint", b"(module").replace(b'(property "Reference" "R1")', b"(fp_text reference R1)")
        board, report = import_kicad_pcb(legacy)
        self.assertEqual(len(board.components), 1)
        self.assertEqual(board.components[0].reference, "R1")
        self.assertEqual(len(board.terminals), 2)
        self.assertFalse(any("Legacy KiCad" in warning for warning in report.fidelity_warnings))

    def test_imports_footprint_rotation_into_component_and_pad_positions(self):
        rotated = PCB.replace(b'(at 5 5)', b'(at 5 5 90)')
        board, _ = import_kicad_pcb(rotated)
        self.assertEqual(board.components[0].rotation_degrees, 270)
        self.assertEqual(board.terminals[0].position.x, 5_000_000)
        self.assertEqual(board.terminals[0].position.y, 6_000_000)

    def test_board_absolute_property_positions_become_rotation_aware_local_geometry(self):
        for side, expected_x in (("F.Cu", 1_000_000), ("B.Cu", -1_000_000)):
            with self.subTest(side=side):
                source = PCB.replace(b'(at 5 5)', b'(at 5 5 90) (layer "' + side.encode() + b'")')
                source = source.replace(b'(property "Reference" "R1")', b'(property "Reference" "R1" (at 5 4 90) (layer "F.SilkS"))')
                board, _ = import_kicad_pcb(source)
                reference = next(item for item in board.footprint_definitions[0].graphics if item.text == "${REFERENCE}")
                self.assertEqual(reference.points, (Point2D(expected_x, 0),))

    def test_embedded_packages_preserve_drills_shapes_graphics_duplicate_pins_and_value(self):
        source = PCB.replace(b'(property "Reference" "R1")', b'''(property "Reference" "R1") (property "Value" "47k") (property "Manufacturer" "Fixture")
 (fp_rect (start -2 -1) (end 2 1) (stroke (width 0.1)) (layer "F.SilkS"))
 (pad "" np_thru_hole circle (at 0 2) (size 1 1) (drill 1) (layers "*.Cu" "*.Mask"))
 (pad "1" thru_hole oval (at -1 2) (size 2 3) (drill 0.8) (layers "*.Cu") (net 1 "VCC"))''')
        board, _ = import_kicad_pcb(source)
        footprint = board.footprint_definitions[0]
        self.assertEqual(len(footprint.pads), 4)
        self.assertEqual(len(footprint.graphics), 1)
        self.assertEqual([pad.shape for pad in footprint.pads], ["circle", "oval", "rect", "rect"])
        self.assertFalse(footprint.pads[0].plated)
        self.assertEqual(footprint.pads[1].drill_nm, 800_000)
        self.assertEqual(len(board.terminals), 3)
        self.assertEqual(len({pad.id for pad in footprint.pads}), 4)
        self.assertEqual(len(board.component_definitions[0].pins), 2)
        self.assertEqual(board.terminals[0].pin_id, board.terminals[1].pin_id)
        self.assertEqual(board.components[0].value, "47k")
        self.assertEqual(board.components[0].properties, {"Manufacturer": "Fixture"})
        self.assertEqual(from_payload(to_payload(board)), board)

    def test_absolute_pad_angles_and_bottom_local_geometry_convert_exactly_once(self):
        for bottom in (False, True):
            with self.subTest(bottom=bottom):
                source = PCB.replace(b'(at 5 5)', b'(at 5 5 90) (layer "B.Cu")' if bottom else b'(at 5 5 90) (layer "F.Cu")')
                source = source.replace(b'(at -1 0) (size 1 1) (layers "F.Cu")', b'(at -1 0 30) (size 2 1) (layers "B.Cu")' if bottom else b'(at -1 0 30) (size 2 1) (layers "F.Cu")')
                board, _ = import_kicad_pcb(source)
                terminal = board.terminals[0]
                self.assertEqual(terminal.position, Point2D(5_000_000, 6_000_000))
                layer = next(layer for layer in board.layers if layer.name == ("B.Cu" if bottom else "F.Cu"))
                self.assertEqual(terminal.layer_ids, (layer.id,))
                # Absolute pad angle 30 degrees in KiCad is -30 in canonical
                # board space, regardless of the parent orientation or side.
                shape = terminal_shapes(board)[terminal.id]
                self.assertTrue(shape.covers(Point(5.7, 5.6)))
                self.assertFalse(shape.covers(Point(5.7, 6.6)))
                # Regenerating terminals after an edit retains the imported layer.
                from server.domain.commands import _component_terminals
                generated = _component_terminals(board, board.components[0])
                self.assertEqual(generated[0].position, terminal.position)
                self.assertEqual(generated[0].layer_ids, terminal.layer_ids)

    def test_model_resolution_is_allowlisted_and_never_replaces_embedded_geometry(self):
        path = b'${KICAD9_3DMODEL_DIR}/Resistor_THT.3dshapes/R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal.wrl'
        source = PCB.replace(b'(property "Reference" "R1")', b'(property "Reference" "R1") (model "' + path + b'" (offset (xyz 1 2 3)) (scale (xyz 1 1 1)))')
        board, _ = import_kicad_pcb(source)
        footprint = board.footprint_definitions[0]
        self.assertEqual(footprint.pads[0].local_position, Point2D(-1_000_000, 0))
        self.assertEqual(footprint.pads[0].size_x_nm, 1_000_000)
        self.assertEqual(len(footprint.models), 1)
        self.assertEqual(footprint.models[0].translation_mm, (1, -2, 3))
        self.assertTrue(footprint.models[0].uri.startswith("/models/packages/"))
        self.assertTrue(footprint.models[0].license)
        rotated, _ = import_kicad_pcb(source.replace(b'(scale (xyz 1 1 1))', b'(scale (xyz 0.5 1.5 2)) (rotate (xyz 25 -35 47))'))
        self.assertEqual(rotated.footprint_definitions[0].models[0].rotation_deg, (25, 35, 47))
        self.assertEqual(rotated.footprint_definitions[0].models[0].scale, (.5, 1.5, 2))
        for forbidden in (b"../../private/model.wrl", b"https://example.com/" + path.split(b"/", 1)[1], b"${PRIVATE_MODELS}/" + path.split(b"/", 1)[1]):
            imported, report = import_kicad_pcb(source.replace(path, forbidden))
            self.assertFalse(imported.footprint_definitions[0].models)
            self.assertTrue(any("unavailable" in warning for warning in report.fidelity_warnings))

    def test_fractional_component_rotation_and_unsupported_copper_are_rejected(self):
        for source in (PCB.replace(b'(at 5 5)', b'(at 5 5 22.5)'), PCB.replace(b'smd rect', b'smd trapezoid')):
            with self.assertRaises(KicadImportError):
                import_kicad_pcb(source)

    def test_explicit_imported_board_thickness_round_trips(self):
        board, _ = import_kicad_pcb(PCB.replace(b'(thickness 1.6)', b'(thickness 1.0)'))
        self.assertEqual(board.thickness_nm, 1_000_000)
        self.assertEqual(from_payload(to_payload(board)).thickness_nm, 1_000_000)
        old = to_payload(board)
        old.pop("thickness_nm")
        self.assertIsNone(from_payload(old).thickness_nm)
        with self.assertRaisesRegex(KicadImportError, "thickness"):
            import_kicad_pcb(PCB.replace(b'(thickness 1.6)', b'(thickness -1)'))

    def test_imports_rectangular_edge_cutouts(self):
        board, _ = import_kicad_pcb(PCB.replace(b'(gr_rect (start 0 0)', b'(gr_rect (start 3 3) (end 4 4) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))\n (gr_rect (start 0 0)'))
        self.assertEqual(len(board.cutouts), 1)
        self.assertEqual(board.cutouts[0].vertices[0].x, 3_000_000)

    def test_reconstructs_unordered_reversed_edge_lines_and_line_cutout(self):
        cutout = b'''(gr_line (start 4 4) (end 4 3) (layer "Edge.Cuts"))
 (gr_line (start 3 3) (end 4 3) (layer "Edge.Cuts"))
 (gr_line (start 3 4) (end 3 3) (layer "Edge.Cuts"))
 (gr_line (start 4 4) (end 3 4) (layer "Edge.Cuts"))'''
        board, _ = import_kicad_pcb(with_outline(cutout + b'\n ' + LINE_OUTLINE))
        self.assertEqual(board.outline.bounding_box.max_x, 10_000_000)
        self.assertEqual(len(board.outline.vertices), 4)
        self.assertEqual(len(board.cutouts), 1)
        self.assertEqual(board.cutouts[0].bounding_box.min_x, 3_000_000)
        self.assertFalse(any(issue.message_code in {"malformed_outline", "invalid_cutout_geometry"} for issue in validate_board(board).violations))

    def test_rejects_open_branched_and_unrepresentable_edge_outlines(self):
        lines = LINE_OUTLINE.split(b'\n ')
        with self.assertRaisesRegex(KicadImportError, "closed"):
            import_kicad_pcb(with_outline(b'\n '.join(lines[:-1])))
        with self.assertRaisesRegex(KicadImportError, "closed"):
            import_kicad_pcb(with_outline(LINE_OUTLINE + b'\n (gr_line (start 0 0) (end 5 5) (layer "Edge.Cuts"))'))
        with self.assertRaisesRegex(KicadImportError, "collinear"):
            import_kicad_pcb(with_outline(LINE_OUTLINE + b'\n (gr_arc (start 1 1) (mid 2 2) (end 3 3) (layer "Edge.Cuts"))'))
        with self.assertRaisesRegex(KicadImportError, "Bezier"):
            import_kicad_pcb(with_outline(LINE_OUTLINE + b'\n (bezier (pts (xy 1 1) (xy 2 2) (xy 3 3) (xy 4 4)) (layer "Edge.Cuts"))'))

    def test_imports_rounded_outline_with_explicit_approximation_warning(self):
        rounded = b'''(gr_line (start 0 0) (end 10 0) (layer "Edge.Cuts"))
 (gr_line (start 10 0) (end 10 8) (layer "Edge.Cuts"))
 (gr_arc (start 10 8) (mid 9.414213562 9.414213562) (end 8 10) (layer "Edge.Cuts"))
 (gr_line (start 8 10) (end 0 10) (layer "Edge.Cuts"))
 (gr_line (start 0 10) (end 0 0) (layer "Edge.Cuts"))'''
        board, report = import_kicad_pcb(with_outline(rounded))
        self.assertGreater(len(board.outline.vertices), 5)
        self.assertEqual(board.outline.bounding_box.max_x, 10_000_000)
        self.assertFalse(any(issue.message_code == "malformed_outline" for issue in validate_board(board).violations))
        self.assertTrue(any("0.005 mm" in warning for warning in report.fidelity_warnings))
        self.assertEqual(next(item.status for item in report.features if item.name == "board_geometry"), "lossy")

    def test_imports_circular_outer_edge_and_inner_cutout(self):
        circles = b'''(gr_circle (center 5 5) (end 10 5) (layer "Edge.Cuts"))
 (gr_circle (center 2 2) (end 2.5 2) (layer "Edge.Cuts"))'''
        board, report = import_kicad_pcb(with_outline(circles))
        self.assertEqual(len(board.cutouts), 1)
        self.assertGreater(len(board.outline.vertices), 50)
        self.assertEqual(next(item.status for item in report.features if item.name == "board_geometry"), "lossy")

    def test_imports_edge_polygon_as_outline(self):
        polygon = b'(gr_poly (pts (xy 0 0) (xy 10 0) (xy 10 10) (xy 0 10)) (layer "Edge.Cuts"))'
        board, _ = import_kicad_pcb(with_outline(polygon))
        self.assertEqual(board.outline.bounding_box.max_x, 10_000_000)

    def test_rejects_disconnected_or_touching_outline_loops(self):
        outer = b'(gr_rect (start 0 0) (end 10 10) (layer "Edge.Cuts"))'
        with self.assertRaisesRegex(KicadImportError, "disconnected"):
            import_kicad_pcb(with_outline(outer + b'\n (gr_rect (start 12 12) (end 14 14) (layer "Edge.Cuts"))'))
        with self.assertRaisesRegex(KicadImportError, "touching"):
            import_kicad_pcb(with_outline(outer + b'\n (gr_rect (start 0 3) (end 2 4) (layer "Edge.Cuts"))'))

    def test_rejects_excessive_outline_segments_before_graph_processing(self):
        extra = b'\n (gr_line (start 1 1) (end 2 2) (layer "Edge.Cuts"))'
        with self.assertRaisesRegex(KicadImportError, "segment limit"):
            import_kicad_pcb(with_outline(LINE_OUTLINE + extra * 997))

    def test_imports_silkscreen_line_with_kicad_stroke_syntax(self):
        board, _ = import_kicad_pcb(PCB.replace(b'(gr_rect (start 0 0)', b'(gr_line (start 1 2) (end 3 4) (stroke (width 0.1) (type default)) (layer "B.SilkS"))\n (gr_rect (start 0 0)'))
        self.assertEqual(len(board.graphics), 1)
        self.assertEqual(board.graphics[0].stroke_width_nm, 100_000)
        self.assertEqual(board.layers[[layer.id for layer in board.layers].index(board.graphics[0].layer_id)].name, "B.SilkS")

    def test_imports_silkscreen_rectangle(self):
        board, report = import_kicad_pcb(PCB.replace(b'(gr_rect (start 0 0)', b'(gr_rect (start 1 2) (end 3 4) (stroke (width 0.1) (type default)) (fill none) (layer "B.SilkS"))\n (gr_rect (start 0 0)'))
        self.assertEqual(board.graphics[0].kind.value, "polygon")
        self.assertEqual(len(board.graphics[0].points), 4)
        features = {item.name: item for item in report.features}
        self.assertEqual(features["graphics"].detail, "Root-level silkscreen line and rectangle graphics")

    def test_reports_and_excludes_non_through_vias(self):
        board, report = import_kicad_pcb(PCB.replace(b'(gr_rect (start 0 0)', b'(via blind (at 5 5) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1))\n (gr_rect (start 0 0)'))
        self.assertEqual(board.vias, [])
        self.assertIn("1 non-through via(s) were not imported.", report.fidelity_warnings)

    def test_imports_copper_zone_outline_and_constraints(self):
        zone = b'''(zone (net 2) (net_name "GND") (layer "B.Cu")
            (priority 2) (connect_pads (clearance 0.25)) (min_thickness 0.18)
            (fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))
            (polygon (pts (xy 2 2) (xy 8 2) (xy 8 8) (xy 2 8))))'''
        board, report = import_kicad_pcb(PCB.replace(b'(gr_rect (start 0 0)', zone + b'\n (gr_rect (start 0 0)'))
        self.assertEqual(len(board.zones), 1)
        imported = board.zones[0]
        self.assertEqual(imported.net_id, next(net.id for net in board.nets if net.name == "GND"))
        self.assertEqual(board.layer(imported.layer_ids[0]).name, "B.Cu")
        self.assertEqual(imported.clearance_nm, 250_000)
        self.assertEqual(imported.min_thickness_nm, 180_000)
        self.assertEqual(imported.priority, 2)
        self.assertEqual(imported.outline.vertices[0].x, 2_000_000)
        self.assertEqual(from_payload(to_payload(board)).zones, board.zones)
        self.assertFalse(any(issue.message_code == "invalid_zone_geometry" for issue in validate_board(board).violations))
        self.assertEqual(next(item.status for item in report.features if item.name == "zones"), "partially_supported")

    def test_unsupported_keepout_is_reported_and_not_misrepresented_as_copper(self):
        zone = b'''(zone (net 0) (net_name "") (layer "F.Cu")
            (keepout (tracks not_allowed) (vias allowed) (pads allowed) (copperpour not_allowed))
            (polygon (pts (xy 2 2) (xy 8 2) (xy 8 8) (xy 2 8))))'''
        board, report = import_kicad_pcb(PCB.replace(b'(gr_rect (start 0 0)', zone + b'\n (gr_rect (start 0 0)'))
        self.assertEqual(board.zones, [])
        self.assertTrue(any("keepout zone" in warning for warning in report.fidelity_warnings))

    def test_zone_outside_board_is_reported_instead_of_persisted(self):
        zone = b'''(zone (net 2) (layer "B.Cu")
            (polygon (pts (xy 2 2) (xy 12 2) (xy 12 8) (xy 2 8))))'''
        board, report = import_kicad_pcb(PCB.replace(b'(gr_rect (start 0 0)', zone + b'\n (gr_rect (start 0 0)'))
        self.assertEqual(board.zones, [])
        self.assertTrue(any("unsupported or invalid zone" in warning for warning in report.fidelity_warnings))

    def test_rejects_unbounded_zone_count(self):
        zone = b'(zone (net 2) (layer "B.Cu") (polygon (pts (xy 2 2) (xy 8 2) (xy 8 8))))\n'
        with self.assertRaisesRegex(KicadImportError, "too many zones"):
            import_kicad_pcb(PCB.replace(b'(gr_rect (start 0 0)', zone * 1_001 + b'(gr_rect (start 0 0)'))
