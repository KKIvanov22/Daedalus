import hashlib
import json
import unittest
from pathlib import Path

from server.domain.serialization import from_payload, to_payload
from server.domain.templates import rectangular_two_layer_board


class PackageLibraryTests(unittest.TestCase):
    def test_vendored_sources_and_notices_match_pinned_manifest(self):
        root = Path(__file__).resolve().parents[1] / "src/server/assets/packages"
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        records = [*manifest["license_notices"]]
        for package in manifest["packages"]:
            records.extend([package["footprint_source"], *(model["source"] for model in package["models"])])
            records.extend(package.get("assembly_sources", []))
            if package.get("documentation_source"):
                records.append(package["documentation_source"])
            if package["symbol_source"]:
                records.append(package["symbol_source"])
            self.assertTrue(package["footprint"]["models"])
            for model in package["models"]:
                self.assertTrue(model["runtime"]["license"])
                self.assertEqual(model["runtime"]["scale"], [1.0, 1.0, 1.0])
        for record in records:
            with self.subTest(source=record["path"]):
                self.assertEqual(hashlib.sha256((root / record["path"]).read_bytes()).hexdigest(), record["sha256"])
                self.assertEqual(len(record["revision"]), 40)
                if record.get("converted_path"):
                    self.assertEqual(hashlib.sha256((root / record["converted_path"]).read_bytes()).hexdigest(), record["converted_sha256"])

    def test_new_boards_use_real_packages_without_mutating_restored_versions(self):
        board = rectangular_two_layer_board("packages", 100_000_000, 100_000_000)
        resistor = next(item for item in board.footprint_definitions if item.name == "resistor_through_hole")
        self.assertEqual(resistor.pads[1].local_position.x, 7_620_000)
        self.assertTrue(resistor.models)
        self.assertIn("Resistor_THT:", resistor.display_name)
        payload = to_payload(board)
        payload["footprint_definitions"][0]["version"] = 1
        payload["footprint_definitions"][0]["pads"][1]["local_position"]["x"] = 123
        restored = from_payload(payload)
        self.assertEqual(restored.footprint_definitions[0].pads[1].local_position.x, 123)
        self.assertEqual(restored.footprint_definitions[0].version, 1)
        self.assertEqual(rectangular_two_layer_board("next", 100_000_000, 100_000_000).footprint_definitions[0].pads[1].local_position.x, 7_620_000)

    def test_pico_custom_ground_pads_and_physical_pin_names_are_preserved(self):
        board = rectangular_two_layer_board("packages", 100_000_000, 100_000_000)
        pico = next(item for item in board.component_definitions if item.generic_type == "raspberry_pi_pico")
        footprint = next(item for item in board.footprint_definitions if item.name == "raspberry_pi_pico_through_hole")
        self.assertEqual(next(pin.name for pin in pico.pins if pin.number == "40"), "VBUS")
        self.assertEqual(next(pin.name for pin in pico.pins if pin.number == "38"), "GND")
        self.assertTrue(any(pad.shape == "custom" and len(pad.custom_outline) > 3 for pad in footprint.pads))
        nano = next(item for item in board.component_definitions if item.generic_type == "arduino_nano")
        self.assertEqual(next(pin.name for pin in nano.pins if pin.number == "1"), "D1/TX")

    def test_esp32_is_the_doit_30_pin_micro_usb_with_source_pin_map_and_fitting_drills(self):
        board = rectangular_two_layer_board("esp32", 150_000_000, 100_000_000)
        definition = next(item for item in board.component_definitions if item.generic_type == "esp32_devkit_v1")
        footprint = next(item for item in board.footprint_definitions if item.name == "esp32_devkit_v1_through_hole")
        self.assertEqual(definition.manufacturer, "DOIT")
        self.assertIn("Micro-USB", definition.name)
        names = {pin.number: pin.name for pin in definition.pins}
        self.assertEqual({number: names[number] for number in ("1", "13", "15", "16", "18", "30")},
                         {"1": "EN", "13": "GPIO13", "15": "VIN", "16": "3V3", "18": "GPIO15", "30": "GPIO23"})
        self.assertNotIn("GPIO0", names.values())
        self.assertEqual({pad.local_position.x for pad in footprint.pads}, {-12_700_000, 12_700_000})
        self.assertEqual(len(footprint.pads), 30)
        self.assertTrue(all(pad.drill_nm == 1_000_000 for pad in footprint.pads))
        self.assertEqual(footprint.models[0].uri, "/models/packages/esp32-doit-30pin-micro-usb-v1-0.glb")
        self.assertIn("This product includes software developed by Victor Lamoine.", footprint.models[0].attribution)


if __name__ == "__main__":
    unittest.main()
