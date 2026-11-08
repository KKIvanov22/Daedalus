from types import SimpleNamespace
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
import uuid

from fastapi import HTTPException
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from server.assistant.catalog_review_check import ReviewCheckRequest, ReviewCheckResult, check_review, review_options
from server.assistant.spec_binding import SpecBindingError
from server.assistant.spec_models import PartIdentity, ReviewContent, stable_digest
from server.assistant.spec_units import UNITS
from test_spec_contracts import content


class CatalogReviewCheckTests(unittest.TestCase):
    def setUp(self):
        self.board, self.user, self.project = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        self.store = Mock()
        self.store.documents.board_project.return_value = SimpleNamespace(project_id=self.project)
        self.store.db.scalar.return_value = None

    def check(self, values=None, expected=None):
        return check_review(self.store, self.board, self.user, ReviewCheckRequest(expected_revision_id=expected, content=content() if values is None else values))

    def test_options_come_from_the_actual_contract_and_exact_unit_registry(self):
        result = review_options(self.project)
        self.assertEqual({item["unit"] for item in result["units"]}, set(UNITS))
        self.assertEqual(next(item for item in result["units"] if item["unit"] == "degC")["offset"], "273.15")
        self.assertNotEqual(next(item for item in result["units"] if item["unit"] == "delta_degC")["dimension"], "temperature")
        Draft202012Validator.check_schema(result["content_schema"])
        Draft202012Validator(result["content_schema"]).validate(content())

    def test_invalid_form_is_bounded_without_echoing_inputs_or_promoting_authority(self):
        values = {**content(), "source_reviewed": False, "review_note": "PRIVATE_QA_INPUT"+"\x00"}
        result = self.check(values)
        self.assertFalse(result.valid)
        self.assertIsNone(result.content_sha256)
        self.assertTrue(any(issue.path == ["source_reviewed"] for issue in result.issues))
        self.assertNotIn("PRIVATE_QA_INPUT", result.model_dump_json())
        self.store.db.scalar.assert_not_called()
        result = self.check({f"field_{i}": "PRIVATE_QA_INPUT" for i in range(30)})
        self.assertEqual(len(result.issues), 20)
        self.assertTrue(result.issues_truncated)
        with self.assertRaises(ValidationError):
            ReviewCheckRequest(expected_revision_id=None, content=[], owner_user_id=str(self.user))

    def test_board_ownership_is_checked_before_any_validation_feedback(self):
        self.store.documents.board_project.side_effect = HTTPException(404, "Board not found")
        with self.assertRaises(HTTPException) as caught:
            self.check({})
        self.assertEqual(caught.exception.status_code, 404)
        self.store.db.scalar.assert_not_called()

    def test_success_binds_a_detached_valid_review_without_any_admission_or_write(self):
        bound = Mock()
        bound.model_dump_json.return_value = '{"explicit":"QA"}'
        with patch("server.assistant.catalog_review_check.bind_review", return_value=bound) as bind:
            result = self.check()
        self.assertTrue(result.valid)
        self.assertEqual(result.publication, "not_created")
        self.assertIs(result.admission_checked, False)
        self.assertEqual(result.content_sha256, stable_digest(ReviewContent.model_validate(content()).model_dump(mode="json")))
        self.assertEqual(result.bound_review_bytes, len(bound.model_dump_json.return_value))
        self.assertIsInstance(bind.call_args.args[0], ReviewContent)
        self.store.review.assert_not_called()
        self.store._parents.assert_not_called()
        for method in ["add", "add_all", "flush", "commit"]:
            getattr(self.store.db, method).assert_not_called()
        sql = str(self.store.db.scalar.call_args.args[0].compile(dialect=postgresql.dialect()))
        self.assertNotIn("FOR UPDATE", sql)
        self.assertIn("owner_user_id", sql)
        self.assertIn("project_id", sql)
        for name, model, case, mode in [("component_spec_check_request", ReviewCheckRequest, ReviewCheckRequest(expected_revision_id=None, content=content()), "validation"), ("component_spec_check_result", ReviewCheckResult, result, "serialization")]:
            schema = json.loads((Path(__file__).resolve().parents[2]/"docs/assistant"/(name+".schema.json")).read_text(encoding="utf-8"))
            Draft202012Validator.check_schema(schema)
            self.assertEqual({key: value for key, value in schema.items() if key not in {"$schema", "$id"}}, model.model_json_schema(by_alias=True, mode=mode))
            serialized = case.model_dump_json(by_alias=True)
            Draft202012Validator(schema, format_checker=FormatChecker()).validate(json.loads(serialized))
            self.assertEqual(model.model_validate_json(serialized), case)

    def test_stale_head_is_reported_and_never_automatically_rebased(self):
        identity = PartIdentity(**content()["identity"])
        head = uuid.uuid4()
        self.store.db.scalar.return_value = SimpleNamespace(part_id=uuid.uuid4(), head_revision_id=head, head_sha256="a"*64, version=3, state="withdrawn", **identity.model_dump())
        with patch("server.assistant.catalog_review_check.bind_review") as bind:
            result = self.check()
            self.assertFalse(result.valid)
            self.assertEqual(result.issues[0].code, "catalog_head_changed")
            self.assertEqual(result.current_head.revision_id, head)
            self.assertIsNone(result.expected_revision_id)
            bind.assert_not_called()

    def test_source_failures_are_fixed_and_database_outages_are_not_successful_checks(self):
        for error, code in [(SpecBindingError("spec_citation_text_mismatch"), "spec_citation_text_mismatch"), (HTTPException(404, "PRIVATE_QA_DETAIL"), "spec_source_not_found")]:
            with self.subTest(code=code), patch("server.assistant.catalog_review_check.bind_review", side_effect=error):
                result = self.check()
                self.assertEqual(result.issues[0].code, code)
                self.assertNotIn("PRIVATE_QA_DETAIL", result.model_dump_json())
        with patch("server.assistant.catalog_review_check.bind_review", side_effect=HTTPException(503, "unavailable")), self.assertRaises(HTTPException):
            self.check()
        with self.assertRaises(ValidationError):
            ReviewCheckResult(project_id=self.project, expected_revision_id=None, valid=True, content_sha256=None, bound_review_bytes=None, current_head=None, issues=[])


if __name__ == "__main__":
    unittest.main()
