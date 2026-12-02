"""Reproducible catalog contracts; server semantic validators remain required."""
import json
from pathlib import Path

from server.assistant.spec_models import CreateSpecReview, SpecRevision
from server.assistant.catalog_review_check import ReviewCheckRequest, ReviewCheckResult
from server.assistant.catalog_lookup import SpecLookupRequest, SpecLookupResult
from server.assistant.catalog_search import CatalogSearchRequest, CatalogSearchResult
from server.assistant.catalog_tools import CatalogDetailArgs, CatalogDetailResult
from server.assistant.catalog_submissions import INPUT, SubmissionReceipt, SubmissionDetail, SubmissionPage, SubmissionDismissed
from server.assistant.catalog_compare import CatalogComparisonRequest, CatalogComparisonResult
from server.assistant.catalog_optimization import OptimizationRequest, OptimizationResult


def main():
    root = Path(__file__).resolve().parents[2]/"docs/assistant"
    for name, model, mode in [("catalog_submission_receipt", SubmissionReceipt, "validation"), ("catalog_submission_detail", SubmissionDetail, "serialization"), ("catalog_submission_page", SubmissionPage, "serialization"), ("catalog_submission_dismissed", SubmissionDismissed, "serialization"), ("component_spec", SpecRevision, "serialization"), ("component_spec_review", CreateSpecReview, "validation"), ("component_spec_check_request", ReviewCheckRequest, "validation"), ("component_spec_check_result", ReviewCheckResult, "serialization"), ("component_spec_lookup_request", SpecLookupRequest, "validation"), ("component_spec_lookup_result", SpecLookupResult, "serialization"), ("component_catalog_search_request", CatalogSearchRequest, "validation"), ("component_catalog_search_result", CatalogSearchResult, "serialization"), ("component_spec_detail_request", CatalogDetailArgs, "validation"), ("component_spec_detail_result", CatalogDetailResult, "serialization"), ("component_spec_comparison_request", CatalogComparisonRequest, "validation"), ("component_spec_comparison_result", CatalogComparisonResult, "serialization"), ("component_alternative_optimization_request", OptimizationRequest, "validation"), ("component_alternative_optimization_result", OptimizationResult, "serialization")]:
        schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": f"https://daedalus.local/schemas/{name}/1", **model.model_json_schema(by_alias=True, mode=mode)}
        (root/(name+".schema.json")).write_text(json.dumps(schema, ensure_ascii=True, indent=2)+"\n", encoding="utf-8")

    (root/"catalog_submission_input.schema.json").write_text(json.dumps({"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://daedalus.local/schemas/catalog_submission_input/1",**INPUT.json_schema(mode="validation",by_alias=True)},ensure_ascii=True,indent=2)+"\n",encoding="utf-8")

if __name__ == "__main__":
    main()
