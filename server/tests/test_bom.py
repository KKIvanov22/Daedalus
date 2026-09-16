import unittest
import uuid
from server.domain.bom import build_bom
from server.domain.commands import apply_operations
from server.domain.templates import rectangular_two_layer_board

class BomTests(unittest.TestCase):
    def test_groups_fitted_instances_by_definition_value_and_footprint(self):
        board = rectangular_two_layer_board("bom", 100_000_000, 80_000_000); definition, footprint = board.component_definitions[0], board.footprint_definitions[0]
        operations = [{"operation_id": str(uuid.uuid4()), "type": "place_component", "payload": {"component_id": str(uuid.uuid4()), "definition_id": str(definition.id), "footprint_id": str(footprint.id), "reference": reference, "position": {"x": 10_000_000 + index * 5_000_000, "y": 10_000_000}, "value": "10k"}} for index, reference in enumerate(("R2", "R1"))]
        lines = build_bom(apply_operations(board, operations))
        self.assertEqual(lines[0].quantity, 2); self.assertEqual(lines[0].references, ("R1", "R2"))
