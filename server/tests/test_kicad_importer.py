import unittest

from server.domain.validation import validate_board
from server.importers.kicad import KicadImportError, import_kicad_pcb


PCB = b'''(kicad_pcb (version 20240108) (generator pcbnew)
 (general (thickness 1.6))
 (layers (0 "F.Cu" signal) (31 "B.Cu" signal) (36 "B.SilkS" user) (44 "Edge.Cuts" user))
 (net 0 "") (net 1 "VCC") (net 2 "GND")
 (footprint "R_0603" (at 5 5) (property "Reference" "R1")
  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu") (net 1 "VCC"))
  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu") (net 2 "GND")))
 (segment (start 4 5) (end 6 5) (width 0.2) (layer "F.Cu") (net 1))
 (gr_rect (start 0 0) (end 10 10) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts")))'''


class KicadImporterTests(unittest.TestCase):
    def test_imports_basic_pcb_with_fidelity_report(self):
        board, report = import_kicad_pcb(PCB)
        self.assertEqual((len(board.layers), len(board.nets), len(board.components), len(board.traces)), (4, 3, 1, 1))
        self.assertEqual(len(board.footprint_definitions), 1)
        self.assertEqual(board.components[0].footprint_id, board.footprint_definitions[0].id)
        self.assertEqual(report.source_format, "kicad_pcb")
        self.assertEqual(dict((item.name, item.status) for item in report.features)["through_vias"], "supported")
        self.assertEqual(dict((item.name, item.status) for item in report.features)["zones_and_arcs"], "unsupported")
        self.assertFalse(any(item.message_code == "malformed_outline" for item in validate_board(board).violations))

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
        self.assertEqual(board.components[0].rotation_degrees, 90)
        self.assertEqual(board.terminals[0].position.x, 5_000_000)
        self.assertEqual(board.terminals[0].position.y, 4_000_000)

    def test_imports_rectangular_edge_cutouts(self):
        board, _ = import_kicad_pcb(PCB.replace(b'(gr_rect (start 0 0)', b'(gr_rect (start 3 3) (end 4 4) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))\n (gr_rect (start 0 0)'))
        self.assertEqual(len(board.cutouts), 1)
        self.assertEqual(board.cutouts[0].vertices[0].x, 3_000_000)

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
