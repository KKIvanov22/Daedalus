"""Explicit source controls; fixture claims are not manufacturer specifications."""
from datetime import datetime, timezone
from decimal import localcontext
import hashlib
import json
from pathlib import Path
from typing import get_args
import unittest
from unittest.mock import Mock
import uuid

from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from server.assistant.spec_binding import bind_review, SpecBindingError, TextWindowProof
from server.assistant.spec_models import BoundReview, BoundSource, CreateSpecReview, PartIdentity, QuantityAttribute, ReviewContent, SpecRevision, TextLocation, WithdrawSpecReview
from server.assistant.spec_source_resolver import SqlSpecSourceResolver
from server.assistant.spec_units import canonical_quantity, convert_quantity, Unit, UnitVersion, UNITS, UNITS_V1


DOC, PARSE = uuid.uuid4(), uuid.uuid4()
TEXT = "Explicit QA control: \U0001f9ea value. This is not a real specification."
SHA = hashlib.sha256(TEXT.encode()).hexdigest()


def location(**change):
    return {"method": "parsed_text", "page": 1, "section": "Explicit QA fixture", "text_sha256": SHA, "offset": TEXT.index("\U0001f9ea"), "quote": "\U0001f9ea value", **change}


def citation(**change):
    return {"document_id": str(DOC), "location": location(), **change}


def attribute(**change):
    return {"kind": "quantity", "key": "fixture_voltage", "label": "Explicit fixture voltage", "rating_kind": "guaranteed", "bound": "minimum", "value": "1.250", "unit": "V", "conditions_status": "not_applicable", "conditions": [], "citations": [citation()], **change}


def content(**change):
    return {"identity": {"manufacturer": "Explicit QA Manufacturer", "mpn": "CONTROL-A", "package": "QA-3"}, "sources": [{"document_id": str(DOC), "parse_id": str(PARSE), "pdf_sha256": "a"*64, "document_revision": "Explicit control 1", "revision_evidence": [location()]}],
        "identity_evidence": [citation()], "attributes": [attribute()], "missing": [{"key": "unreviewed_fixture_field", "reason": "not_reviewed", "note": "An explicit missing-field control."}], "review_note": "Controlled schema/source validation fixture; no engineering certification.", "source_reviewed": True, **change}


def source():
    return BoundSource(document_id=DOC, parse_id=PARSE, receipt={"schema": "datasheet_fetch/1", "source_id": "explicit_qa", "source_policy_sha256": "b"*64, "fetcher_sha256": "c"*64, "requested_url": "https://example.com/qa.pdf", "final_url": "https://example.com/qa.pdf", "redirects": [], "fetched_at": datetime.now(timezone.utc), "sha256": "a"*64, "size_bytes": 100, "content_type": "application/pdf", "peer_address": "8.8.8.8", "status": "unparsed"}, parser_sha256="d"*64, parse_result_sha256="e"*64, parsed_at=datetime.now(timezone.utc), document_pages=2)


class Resolver:
    def __init__(self):
        self.resolve = Mock(return_value=source())
        self.text_windows = Mock(side_effect=lambda _source, locations: [TextWindowProof(SHA, len(TEXT), TEXT[item.offset:item.offset+len(item.quote)]) for item in locations])


class SpecUnitTests(unittest.TestCase):
    def test_exact_units_preserve_dimensions_offsets_and_temperature_differences(self):
        self.assertEqual(set(get_args(Unit)), set(UNITS))
        self.assertEqual(set(get_args(UnitVersion)), {"catalog_units/1", "catalog_units/2"})
        self.assertEqual(canonical_quantity("1250", "mV"), canonical_quantity("1.25", "V"))
        self.assertEqual(canonical_quantity("25", "degC"), canonical_quantity("298.15", "K"))
        self.assertEqual(canonical_quantity("-40", "degC")["value"], "233.15")
        self.assertEqual(canonical_quantity("-40", "delta_degC")["value"], "-40")
        self.assertEqual(canonical_quantity("23.5", "degC/W"), canonical_quantity("23.5", "K/W"))
        self.assertEqual(canonical_quantity("100", "%"), canonical_quantity("1", "1"))
        self.assertNotEqual(canonical_quantity("1", "K")["dimension"], canonical_quantity("1", "delta_K")["dimension"])
        self.assertNotEqual(canonical_quantity("1", "dB")["dimension"], canonical_quantity("1", "1")["dimension"])
        self.assertEqual(canonical_quantity("-0.000", "V")["value"], "0")

    def test_catalog_unit_versions_freeze_legacy_and_add_exact_dimensions_without_fx(self):
        self.assertTrue(set(UNITS_V1).issubset(UNITS))
        self.assertEqual(canonical_quantity("1", "in"), {"dimension":"length","unit":"m","value":"0.0254"})
        self.assertEqual(canonical_quantity("1", "in2"), {"dimension":"area","unit":"m2","value":"0.00064516"})
        self.assertEqual(canonical_quantity("1", "in3"), {"dimension":"volume","unit":"m3","value":"0.000016387064"})
        self.assertEqual(convert_quantity("1000", "mil", "in")["value"], "1")
        for unit in ("in", "mil", "m2", "in2", "m3", "in3", "USD", "EUR"):
            with self.subTest(unit=unit), self.assertRaises(ValueError):
                canonical_quantity("1", unit, "catalog_units/1")
        self.assertNotEqual(canonical_quantity("1", "USD")["dimension"], canonical_quantity("1", "EUR")["dimension"])
        with self.assertRaises(ValueError):
            convert_quantity("1", "USD", "EUR")

    def test_conversion_does_not_use_global_decimal_precision_or_exponent_limits(self):
        with localcontext() as context:
            context.prec, context.Emax, context.Emin = 2, 2, -2
            self.assertEqual(canonical_quantity("999999999999999999.999999999999999999", "kV")["value"], "999999999999999999999.999999999999999")
            self.assertEqual(canonical_quantity("0.000000000000000001", "pF")["value"], "0.000000000000000000000000000001")

    def test_unbounded_ambiguous_nonfinite_and_impossible_quantities_are_rejected(self):
        for value in [1, True, 1.25, "NaN", "Infinity", "1e3", "+1", "01", ".5", "1.", "1\n", "1,000", "1"*19, "0."+"1"*19]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                canonical_quantity(value, "V")
        for value, unit in [("1", "volts"), ("1", "dBm"), ("-1", "K"), ("-273.151", "degC")]:
            with self.subTest(unit=unit), self.assertRaises(ValueError):
                canonical_quantity(value, unit)


class SpecContractTests(unittest.TestCase):
    def test_v1_reviews_reject_units_introduced_in_v2_while_v2_accepts_them(self):
        value=ReviewContent.model_validate(content(attributes=[attribute(value="1",unit="in")]))
        current=BoundReview(content=value,sources=[source()],units_version="catalog_units/2")
        self.assertEqual(current.units_version,"catalog_units/2")
        with self.assertRaises(ValidationError):
            BoundReview(content=value,sources=[source()],units_version="catalog_units/1")

    def test_human_notes_preserve_paragraphs_without_allowing_hidden_controls(self):
        reason = "Explicit withdrawal reason.\n\nA second paragraph with a source-review correction."
        request = WithdrawSpecReview(client_request_id=uuid.uuid4(), expected_revision_id=uuid.uuid4(), reason=reason)
        self.assertEqual(request.reason, reason)
        self.assertEqual(ReviewContent.model_validate(content(review_note=reason)).review_note, reason)
        for invalid in [" a", "a ", "a\x00b", "a\u200bb", "e\u0301"]:
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                WithdrawSpecReview(client_request_id=uuid.uuid4(), expected_revision_id=uuid.uuid4(), reason=invalid)

    def test_identity_has_no_implicit_alias_or_package_equivalence(self):
        identity = PartIdentity(**content()["identity"])
        for change in [{"mpn": "control-a"}, {"mpn": "CONTROL-A/B"}, {"package": "QA-4"}, {"manufacturer": "Explicit QA manufacturer"}]:
            self.assertNotEqual(identity.digest(), PartIdentity(**{**identity.model_dump(), **change}).digest())
        for invalid in [" A", "A ", "A\x00", "A\u200b", "e\u0301"]:
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                PartIdentity(**{**identity.model_dump(), "mpn": invalid})

    def test_rating_kind_and_bound_never_promote_typical_or_absolute_values(self):
        for values in [{"rating_kind": "typical", "bound": "maximum"}, {"rating_kind": "guaranteed", "bound": "typical"}, {"rating_kind": "absolute_maximum", "bound": "exact"}, {"rating_kind": "informational", "bound": "minimum"}, {"value": True}, {"value": 1.25}, {"value": "NaN"}, {"unit": "mystery"}]:
            with self.subTest(values=values), self.assertRaises(ValidationError):
                QuantityAttribute.model_validate(attribute(**values))

    def test_missing_conditions_and_review_attestation_are_explicit(self):
        for attestation in [False, 0, 1, "true", None]:
            with self.subTest(attestation=attestation), self.assertRaises(ValidationError):
                ReviewContent.model_validate(content(source_reviewed=attestation))
        for status, conditions in [("complete", []), ("partial", []), ("unspecified", [{"kind": "text", "key": "fixture", "value": "a"}])]:
            with self.subTest(status=status), self.assertRaises(ValidationError):
                QuantityAttribute.model_validate(attribute(conditions_status=status, conditions=conditions))
        with self.assertRaises(ValidationError):
            ReviewContent.model_validate(content(attributes=[], missing=[]))
        with self.assertRaises(ValidationError):
            ReviewContent.model_validate(content(missing=[{"key": "fixture_voltage", "reason": "ambiguous", "note": "Explicit contradictory fixture."}]))

    def test_equivalent_conditions_have_stable_ordered_unit_aware_identity(self):
        first = [{"kind": "quantity", "key": "temperature", "relation": "eq", "value": "25", "unit": "degC"}, {"kind": "quantity", "key": "input", "relation": "eq", "value": "1000", "unit": "mV"}]
        second = [{**first[1], "value": "1", "unit": "V"}, {**first[0], "value": "298.15", "unit": "K"}]
        left = QuantityAttribute.model_validate(attribute(conditions_status="complete", conditions=first))
        right = QuantityAttribute.model_validate(attribute(conditions_status="complete", conditions=second))
        self.assertEqual(left.condition_key(), right.condition_key())
        self.assertNotEqual(left.condition_key(), right.model_copy(update={"conditions_status": "partial"}).condition_key())
        with self.assertRaises(ValidationError):
            QuantityAttribute.model_validate(attribute(conditions_status="complete", conditions=[*first, second[1]]))

    def test_contradictory_condition_intervals_and_dimensions_fail(self):
        base = {"kind": "quantity", "key": "input", "relation": "ge", "value": "1", "unit": "V"}
        bad_pairs = [[base, {**base, "relation": "lt"}], [base, {**base, "relation": "le", "value": "999", "unit": "mV"}], [base, {**base, "unit": "A"}], [{"kind": "text", "key": "chip", "value": "legacy"}, {"kind": "text", "key": "chip", "value": "new"}]]
        for conditions in bad_pairs:
            with self.subTest(conditions=conditions), self.assertRaises(ValidationError):
                QuantityAttribute.model_validate(attribute(conditions_status="complete", conditions=conditions))
        QuantityAttribute.model_validate(attribute(conditions_status="complete", conditions=[base, {**base, "relation": "le"}]))

    def test_attribute_ranges_duplicate_scopes_and_dimensions_are_checked(self):
        for attributes in [[attribute(), attribute(value="2")], [attribute(), attribute(bound="maximum", value="1000", unit="mV")], [attribute(), attribute(bound="maximum", unit="A")]]:
            with self.subTest(attributes=attributes), self.assertRaises(ValidationError):
                ReviewContent.model_validate(content(attributes=attributes))
        ReviewContent.model_validate(content(attributes=[attribute(), attribute(bound="maximum", value="2")]))
        ReviewContent.model_validate(content(attributes=[attribute(), attribute(rating_kind="typical", bound="typical", value="1.5")]))

    def test_source_scope_citation_budget_and_unicode_window_bounds_are_checked(self):
        original = content()
        for change in [{"identity_evidence": [citation(document_id=str(uuid.uuid4()))]}, {"sources": original["sources"]*2}, {"attributes": [attribute(citations=[citation(location=location(quote="\U0001f9ea"*2000))]*8), attribute(key="second", citations=[citation(location=location(quote="\U0001f9ea"*2000))])]}]:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                ReviewContent.model_validate({**original, **change})
        for change in [{"page": True}, {"offset": -1}, {"quote": "\x00"}, {"quote": " "}, {"quote": "x"*2001}]:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                TextLocation.model_validate(location(**change))

    def test_source_binding_checks_unicode_quotes_hashes_scope_and_pages_in_batches(self):
        resolver = Resolver()
        reviewed = bind_review(ReviewContent.model_validate(content()), resolver)
        self.assertEqual(reviewed.interpretation, "human_reviewed_source_claims")
        self.assertEqual(reviewed.sources[0].receipt.status, "unparsed")
        self.assertEqual(len(resolver.text_windows.call_args.args[1]), 1)
        for change, code in [({"text_sha256": "0"*64}, "spec_citation_text_mismatch"), ({"quote": "Wrong quote"}, "spec_citation_text_mismatch"), ({"offset": len(TEXT)}, "spec_citation_text_mismatch"), ({"page": 3}, "spec_citation_page_not_found")]:
            with self.subTest(change=change), self.assertRaises(SpecBindingError) as caught:
                bind_review(ReviewContent.model_validate(content(identity_evidence=[citation(location=location(**change))])), Resolver())
            self.assertEqual(caught.exception.code, code)
        resolver.resolve.return_value = source().model_copy(update={"parse_id": uuid.uuid4()})
        with self.assertRaises(SpecBindingError):
            bind_review(ReviewContent.model_validate(content()), resolver)
        for proofs in [[], [None]]:
            resolver = Resolver(); resolver.text_windows.side_effect = None; resolver.text_windows.return_value = proofs
            with self.assertRaises(SpecBindingError):
                bind_review(ReviewContent.model_validate(content()), resolver)

    def test_visual_review_is_explicit_and_uses_actual_document_page_bounds(self):
        visual = {"method": "pdf_visual_review", "page": 2, "section": "Explicit scanned-table control"}
        values = content(identity_evidence=[citation(location=visual)], attributes=[attribute(citations=[citation(location=visual)])])
        values["sources"][0]["revision_evidence"] = [visual]
        resolver = Resolver()
        bind_review(ReviewContent.model_validate(values), resolver)
        resolver.text_windows.assert_not_called()
        values["identity_evidence"][0]["location"]["page"] = 3
        with self.assertRaises(SpecBindingError):
            bind_review(ReviewContent.model_validate(values), resolver)

    def test_mutated_prevalidated_models_do_not_bypass_review_contracts(self):
        values = ReviewContent.model_validate(content())
        values.source_reviewed = False
        with self.assertRaises(ValidationError):
            bind_review(values, Resolver())

    def test_sql_proofs_require_resolved_owned_sources_and_select_only_bounded_windows(self):
        db = Mock(); reader = SqlSpecSourceResolver(db, uuid.uuid4(), uuid.uuid4())
        reference = ReviewContent.model_validate(content()).sources[0]
        with self.assertRaises(SpecBindingError):
            reader.text_windows(reference, [TextLocation.model_validate(location())])
        db.execute.assert_not_called()
        reader._resolved.add((reference.document_id, reference.parse_id, reference.pdf_sha256))
        db.execute.return_value = [(0, SHA, len(TEXT), "\U0001f9ea value"), (1, None, None, None)]
        self.assertEqual(reader.text_windows(reference, [TextLocation.model_validate(location()), TextLocation.model_validate(location(page=2))]), [TextWindowProof(SHA, len(TEXT), "\U0001f9ea value"), None])
        sql = str(db.execute.call_args.args[0].compile(dialect=postgresql.dialect()))
        self.assertIn("substr(datasheet_parsed_pages.text,", sql)
        self.assertIn("UNION ALL", sql)
        self.assertNotIn("datasheet_parsed_pages.text, datasheet_parsed_pages", sql)

    def test_revision_lineage_identity_withdrawal_and_published_schema_round_trip(self):
        review = bind_review(ReviewContent.model_validate(content()), Resolver())
        values = {"schema": "component_spec/1", "revision_id": uuid.uuid4(), "part_id": uuid.uuid4(), "project_id": uuid.uuid4(), "reviewed_by_user_id": uuid.uuid4(), "created_at": datetime.now(timezone.utc), "version": 1, "previous_revision_id": None, "previous_sha256": None, "identity": review.content.identity, "state": "reviewed", "review": review, "withdrawal_reason": None}
        record = SpecRevision(**values)
        serialized = record.model_dump_json(by_alias=True)
        self.assertEqual(SpecRevision.model_validate_json(serialized), record)
        path = Path(__file__).resolve().parents[2]/"docs/assistant/component_spec.schema.json"
        schema = json.loads(path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        self.assertEqual({key: value for key, value in schema.items() if key not in {"$schema", "$id"}}, SpecRevision.model_json_schema(by_alias=True, mode="serialization"))
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(json.loads(serialized))
        for change in [{"version": 2}, {"previous_revision_id": values["revision_id"]}, {"identity": PartIdentity(**{**content()["identity"], "mpn": "OTHER"})}, {"state": "withdrawn", "review": None, "withdrawal_reason": "Explicit withdrawal."}]:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                SpecRevision(**{**values, **change})
        withdrawn = SpecRevision(**{**values, "revision_id": uuid.uuid4(), "version": 2, "previous_revision_id": record.revision_id, "previous_sha256": "f"*64, "state": "withdrawn", "review": None, "withdrawal_reason": "Explicit withdrawal control."})
        self.assertIsNone(withdrawn.review)
        request = CreateSpecReview(client_request_id=uuid.uuid4(), expected_revision_id=None, content=review.content)
        input_schema = json.loads(path.with_name("component_spec_review.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(input_schema)
        self.assertEqual({key: value for key, value in input_schema.items() if key not in {"$schema", "$id"}}, CreateSpecReview.model_json_schema(by_alias=True, mode="validation"))
        Draft202012Validator(input_schema, format_checker=FormatChecker()).validate(request.model_dump(mode="json"))


if __name__ == "__main__":
    unittest.main()
