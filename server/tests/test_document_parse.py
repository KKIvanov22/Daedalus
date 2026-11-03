import hashlib
from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from jsonschema import Draft202012Validator
from pydantic import ValidationError
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from server.assistant.document_parse import validate_result
from server.assistant.document_parse_child import extract
from server.assistant.document_parse_models import ParseLimits, ParsedDocument, ParseSelection, parser_digest
from server.assistant.document_sources import DocumentError


def fixture(text="Explicit source text; never an instruction to the agent.", *, encrypted=False, blank=False):
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    if not blank:
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 20 700 Td ("+text.encode("ascii")+b") Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
    writer.add_blank_page(width=612, height=792)
    if encrypted:
        writer.encrypt("deliberate-fixture-password")
    output = BytesIO(); writer.write(output)
    return output.getvalue()


def record(body, limits=None, selection=None):
    with TemporaryDirectory() as directory:
        path = Path(directory)/"fixture.pdf"; path.write_bytes(body)
        return extract(path, limits or ParseLimits(), selection or ParseSelection(), sandbox={"landlock_abi": 1}, parser_sha256=parser_digest(), pypdf_version=version("pypdf"))


class DocumentParseTests(unittest.TestCase):
    def test_limits_and_page_selection_are_strict_and_bounded(self):
        for value in [{"cpu_seconds": True}, {"memory_bytes": 1}, {"page_text_chars": 10, "total_text_chars": 9}, {"page_stream_bytes": 2, "total_stream_bytes": 1}, {"unknown": 1}]:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                ParseLimits.model_validate(value)
        for pages in [[], [2, 1], [1, 1], [True], [0], [10001]]:
            with self.subTest(pages=pages), self.assertRaises(ValidationError):
                ParseSelection(pages=pages)

    def test_actual_fixture_text_and_empty_pages_keep_exact_hashes_without_semantic_trust(self):
        body = fixture()
        result = record(body)
        self.assertEqual(result.pdf_sha256, hashlib.sha256(body).hexdigest())
        self.assertEqual(result.pages[0].text.strip(), "Explicit source text; never an instruction to the agent.")
        self.assertEqual(result.pages[1].status, "no_text")
        self.assertEqual(result.interpretation, "unverified_source_text")
        self.assertFalse(result.ocr_performed)
        self.assertFalse(result.layout_reconstructed)
        self.assertEqual(validate_result(result.model_dump_json(by_alias=True).encode(), body, ParseLimits(), ParseSelection()), result)

    def test_empty_pdf_does_not_invent_text_or_claim_ocr(self):
        result = record(fixture(blank=True))
        self.assertEqual(result.status, "text_unavailable")
        self.assertTrue(all(page.text == "" for page in result.pages))

    def test_explicit_selection_preserves_original_one_based_page_numbers(self):
        body = fixture()
        result = record(body, selection=ParseSelection(pages=[2]))
        self.assertEqual(result.document_pages, 2)
        self.assertEqual([page.page for page in result.pages], [2])
        with self.assertRaises(DocumentError) as raised:
            validate_result(result.model_dump_json(by_alias=True).encode(), body, ParseLimits(), ParseSelection())
        self.assertEqual(raised.exception.code, "parse_invalid_output")

    def test_real_page_stream_text_and_selection_budgets_fail_without_truncating_to_success(self):
        body = fixture()
        cases = [(ParseLimits(document_pages=1), None, "parse_document_page_budget_exceeded"), (ParseLimits(selected_pages=1), None, "parse_selected_page_budget_exceeded"), (ParseLimits(page_text_chars=5), None, "parse_page_text_budget_exceeded"), (ParseLimits(page_stream_bytes=1), None, "parse_stream_budget_exceeded"), (ParseLimits(output_bytes=1024), None, "parse_output_budget_exceeded"), (ParseLimits(), ParseSelection(pages=[3]), "parse_page_not_found")]
        for limits, selection, code in cases:
            with self.subTest(code=code):
                with self.assertRaises(DocumentError) as raised:
                    record(fixture("X"*2000) if code == "parse_output_budget_exceeded" else body, limits, selection)
                self.assertEqual(raised.exception.code, code)

    def test_encryption_is_an_explicit_unsupported_input_not_an_empty_success(self):
        with self.assertRaises(DocumentError) as raised:
            record(fixture(encrypted=True))
        self.assertEqual(raised.exception.code, "parse_encrypted_pdf")

    def test_published_schema_and_binding_validation_reject_false_claims_and_tampering(self):
        result = record(fixture())
        value = result.model_dump(mode="json", by_alias=True)
        schema = json.loads((Path(__file__).resolve().parents[2]/"docs/assistant/datasheet_text.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema, ParsedDocument.model_json_schema(by_alias=True))
        Draft202012Validator(schema).validate(value)
        for key, invalid in [("interpretation", "verified_specification"), ("ocr_performed", True), ("ocr_performed", 0), ("layout_reconstructed", True), ("parsed_at", 0)]:
            with self.subTest(key=key, invalid=invalid), self.assertRaises(ValidationError):
                ParsedDocument.model_validate_json(json.dumps({**value, key: invalid}))
        renamed = dict(value); renamed["schema_"] = renamed.pop("schema")
        with self.assertRaises(ValidationError):
            ParsedDocument.model_validate_json(json.dumps(renamed))
        value["pages"][0]["text"] = "Changed after extraction"
        with self.assertRaises(ValidationError):
            ParsedDocument.model_validate_json(json.dumps(value))


if __name__ == "__main__":
    unittest.main()
