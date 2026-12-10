from __future__ import annotations

import json
from pathlib import Path
import unittest

from jsonschema import ValidationError

from tools.saved_board_load_report_schema import SCHEMA_PATH, validate_saved_board_load_report

ROOT = Path(__file__).resolve().parents[2]


class SavedBoardLoadReportSchemaTests(unittest.TestCase):
    def test_schema_is_valid_and_all_saved_api_reports_conform(self) -> None:
        self.assertTrue(SCHEMA_PATH.is_file())
        reports = sorted((ROOT / "docs/assistant/evaluations").glob("scope-api-load-*.json"))
        self.assertGreaterEqual(len(reports), 2)
        for path in reports:
            with self.subTest(report=path.name):
                validate_saved_board_load_report(json.loads(path.read_text(encoding="utf-8")))

    def test_closed_report_schema_rejects_unknown_top_level_fields(self) -> None:
        report_path = ROOT / "docs/assistant/evaluations/scope-api-load-cached-20261202.json"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        validate_saved_board_load_report(report)
        report["unreviewed"] = True
        with self.assertRaises(ValidationError):
            validate_saved_board_load_report(report)

    def test_saved_production_browser_report_conforms(self) -> None:
        reports = sorted((ROOT / "docs/assistant/evaluations").glob("scope-browser-load-*.json"))
        self.assertGreaterEqual(len(reports), 1)
        for path in reports:
            with self.subTest(report=path.name):
                report = json.loads(path.read_text(encoding="utf-8"))
                validate_saved_board_load_report(report)
                self.assertTrue(report["browser"]["actual_ui_import_and_editor_reload"])
                self.assertEqual(report["browser"]["axe_violations"], 0)


if __name__ == "__main__":
    unittest.main()
