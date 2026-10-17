import unittest

from server.domain.serialization import from_payload, to_payload
from server.domain.templates import rectangular_two_layer_board


class McuModuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.board = rectangular_two_layer_board("modules", 120_000_000, 100_000_000)

    def test_built_in_modules_have_complete_unique_pin_to_pad_mappings(self) -> None:
        expected = {"esp32_devkit_v1": 30, "raspberry_pi_pico": 40, "arduino_nano": 30}
        for kind, count in expected.items():
            with self.subTest(kind=kind):
                definition = next(item for item in self.board.component_definitions if item.generic_type == kind)
                footprint = next(item for item in self.board.footprint_definitions if item.name == f"{kind}_through_hole")
                self.assertEqual(len(definition.pins), count)
                self.assertEqual(len(footprint.pads), count)
                self.assertEqual({pin.pad_number for pin in definition.pins}, {pad.number for pad in footprint.pads})
                self.assertEqual(len({pin.number for pin in definition.pins}), count)
                self.assertEqual(len({pad.number for pad in footprint.pads}), count)
                self.assertTrue(definition.source_url)
                self.assertTrue(footprint.graphics)

    def test_module_metadata_round_trips_without_changing_old_board_fields(self) -> None:
        restored = from_payload(to_payload(self.board))
        pico = next(item for item in restored.component_definitions if item.generic_type == "raspberry_pi_pico")
        asset = next(item for item in restored.footprint_definitions if item.name == "raspberry_pi_pico_through_hole").models[0]
        self.assertEqual(pico.version, 3)
        assert asset is not None
        self.assertEqual(asset.format, "glb")
        self.assertEqual(asset.scale, (1.0, 1.0, 1.0))
        self.assertIn("adc", next(pin for pin in pico.pins if pin.name == "GPIO26_ADC0").capabilities)
        self.assertEqual(restored.schema_version, 1)

    def test_pico_uses_a_versioned_locally_bundled_asset_descriptor(self) -> None:
        pico = next(item for item in self.board.component_definitions if item.generic_type == "raspberry_pi_pico")
        asset = next(item for item in self.board.footprint_definitions if item.name == "raspberry_pi_pico_through_hole").models[0]
        self.assertIsNotNone(asset)
        assert asset is not None
        self.assertEqual(asset.uri, "/models/packages/raspberry-pi-pico-kicad9-v1-0.glb")
        self.assertEqual(asset.format, "glb")
        self.assertEqual(len(asset.sha256), 64)
        self.assertEqual(asset.license, "MIT-0 OR CC0-1.0")

    def test_nano_uses_a_versioned_cc0_asset_descriptor(self) -> None:
        nano = next(item for item in self.board.component_definitions if item.generic_type == "arduino_nano")
        asset = next(item for item in self.board.footprint_definitions if item.name == "arduino_nano_through_hole").models[0]
        self.assertIsNotNone(asset)
        assert asset is not None
        self.assertEqual(asset.uri, "/models/packages/arduino-nano-kicad9-v1-0.glb")
        self.assertEqual(asset.format, "glb")
        self.assertEqual(asset.scale, (1.0, 1.0, 1.0))
        self.assertEqual(asset.license, "CC0-1.0")
