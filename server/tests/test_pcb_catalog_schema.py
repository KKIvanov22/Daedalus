import uuid
import unittest

from pydantic import ValidationError

from server.schemas.pcb_catalog import ComponentDefinitionPayload, FootprintDefinitionPayload


class PcbCatalogSchemaTests(unittest.TestCase):
    def test_component_rejects_duplicate_pin_numbers(self) -> None:
        pin = uuid.uuid4()
        with self.assertRaises(ValidationError):
            ComponentDefinitionPayload(generic_type="connector", pins=[{"pin_id": pin, "number": "1"}, {"pin_id": uuid.uuid4(), "number": "1"}])

    def test_component_rejects_control_characters(self) -> None:
        with self.assertRaises(ValidationError):
            ComponentDefinitionPayload(generic_type="bad\ncomponent", pins=[{"pin_id": uuid.uuid4(), "number": "1"}])

    def test_footprint_keeps_board_layer_mapping_independent(self) -> None:
        footprint = FootprintDefinitionPayload(name="SMD-2", pads=[{"pad_id": uuid.uuid4(), "number": "1", "x_nm": -500_000, "y_nm": 0, "size_x_nm": 1_000_000, "size_y_nm": 800_000, "copper_sides": ["top"]}])
        self.assertEqual(footprint.pads[0].copper_sides, ["top"])

    def test_footprint_rejects_invalid_drill_and_side(self) -> None:
        with self.assertRaises(ValidationError):
            FootprintDefinitionPayload(name="bad", pads=[{"pad_id": uuid.uuid4(), "number": "1", "x_nm": 0, "y_nm": 0, "size_x_nm": 1, "size_y_nm": 1, "drill_nm": 1, "copper_sides": ["inner"]}])
