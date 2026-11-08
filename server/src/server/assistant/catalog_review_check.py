"""Advisory source-bound preflight. Never admits or publishes a review."""
from typing import Any, Annotated, Literal
import uuid

from fastapi import HTTPException
from pydantic import Field, ValidationError, model_validator
from sqlalchemy import select

from server.models import ComponentCatalogPart
from .catalog_store import CatalogStore
from .dcp import DcpModel
from .spec_binding import bind_review, SpecBindingError
from .spec_models import PartIdentity, ReviewContent, RATING_BOUNDS, stable_digest
from .spec_source_resolver import SqlSpecSourceResolver
from .spec_units import DECIMAL_PATTERN, UNITS, VERSION


class ReviewCheckRequest(DcpModel):
    expected_revision_id: uuid.UUID | None
    # Incomplete form fields must produce bounded actionable issues, without
    # weakening ReviewContent or promoting an unchecked acknowledgement.
    content: Annotated[dict[str, Any], Field(strict=True)]


class ReviewIssue(DcpModel):
    code: Annotated[str, Field(max_length=100)]
    path: Annotated[list[str | int], Field(max_length=12)]
    message: Annotated[str, Field(max_length=500)]


class ReviewHead(DcpModel):
    part_id: uuid.UUID
    revision_id: uuid.UUID
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    version: Annotated[int, Field(strict=True, ge=1)]
    state: Literal["reviewed", "withdrawn"]
    identity: PartIdentity


class ReviewCheckResult(DcpModel):
    schema_: Literal["component_spec_check/1"] = Field(alias="schema", default="component_spec_check/1")
    project_id: uuid.UUID
    expected_revision_id: uuid.UUID | None
    valid: bool
    publication: Literal["not_created"] = "not_created"
    admission_checked: Literal[False] = False
    content_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None
    bound_review_bytes: Annotated[int, Field(strict=True, ge=1, le=262144)] | None
    current_head: ReviewHead | None
    issues: Annotated[list[ReviewIssue], Field(max_length=20)]
    issues_truncated: bool = False

    @model_validator(mode="after")
    def result_binding(self):
        if self.valid != (not self.issues and not self.issues_truncated):
            raise ValueError("Validity must describe the reported issues")
        if self.valid != (self.content_sha256 is not None and self.bound_review_bytes is not None):
            raise ValueError("Only a successful check has bound content metadata")
        if not self.valid and (self.content_sha256 is not None or self.bound_review_bytes is not None):
            raise ValueError("Rejected content cannot have successful bound metadata")
        if self.valid and (self.current_head.revision_id if self.current_head else None) != self.expected_revision_id:
            raise ValueError("A successful check must match its exact expected head")
        return self


def review_options(project_id):
    return {"schema": "component_spec_form/1", "project_id": str(project_id), "units_version": VERSION,
        "quantity_pattern": DECIMAL_PATTERN,
        "rating_bounds": {rating: list(bounds) for rating, bounds in RATING_BOUNDS.items()},
        "units": [{"unit": name, "dimension": dimension, "canonical_unit": canonical, "scale": str(scale), "offset": str(offset)} for name, (dimension, canonical, scale, offset) in UNITS.items()],
        "content_schema": ReviewContent.model_json_schema(mode="validation")}


def check_review(store: CatalogStore, board_id, user_id, request: ReviewCheckRequest):
    project = store.documents.board_project(board_id, user_id)
    result = {"project_id": project.project_id, "expected_revision_id": request.expected_revision_id,
        "valid": False, "content_sha256": None, "bound_review_bytes": None, "current_head": None, "issues": []}

    def reject(code, message, path=None):
        result["issues"] = [{"code": code, "message": message, "path": path or []}]
        return ReviewCheckResult(**result)

    try:
        content = ReviewContent.model_validate(request.content)
    except ValidationError as error:
        errors = error.errors(include_input=False, include_url=False, include_context=False)
        result["issues"] = [{"code": item["type"][:100], "path": [str(value)[:160] if isinstance(value, str) else value for value in item["loc"][:12]], "message": item["msg"][:500]} for item in errors[:20]]
        result["issues_truncated"] = len(errors) > 20
        return ReviewCheckResult(**result)

    part = store.db.scalar(select(ComponentCatalogPart).where(ComponentCatalogPart.project_id == project.project_id,
        ComponentCatalogPart.owner_user_id == user_id, ComponentCatalogPart.identity_sha256 == content.identity.digest()))
    if part is not None:
        identity = PartIdentity(manufacturer=part.manufacturer, mpn=part.mpn, package=part.package)
        if identity != content.identity:
            return reject("catalog_identity_conflict", "The saved exact identity does not match this review.", ["identity"])
        result["current_head"] = ReviewHead(part_id=part.part_id, revision_id=part.head_revision_id, sha256=part.head_sha256, version=part.version, state=part.state, identity=identity)
    if (part.head_revision_id if part is not None else None) != request.expected_revision_id:
        return reject("catalog_head_changed", "The expected review is not current. Inspect the current record before choosing a new base.")

    try:
        review = bind_review(content, SqlSpecSourceResolver(store.db, user_id, project.project_id))
    except SpecBindingError as error:
        return reject(error.code, "Source evidence could not be bound. Check the retained document, extraction, page and exact quote.", ["sources"])
    except ValidationError:
        return reject("spec_bound_source_invalid", "Bound source metadata or the complete review exceeds its supported contract. Check the source records and review size.", ["sources"])
    except HTTPException as error:
        # Preserve database/service failures. Missing/foreign sources share one
        # fixed issue and never disclose which owned/project lookup failed.
        if error.status_code != 404:
            raise
        return reject("spec_source_not_found", "A source was not found in this owned project.", ["sources"])
    result.update(valid=True, content_sha256=stable_digest(content.model_dump(mode="json")), bound_review_bytes=len(review.model_dump_json(by_alias=True).encode()))
    return ReviewCheckResult(**result)
