"""Owned exact catalog selection and immutable, scope-explicit field reads."""
from typing import Annotated, Literal, Union
from datetime import datetime, timezone
import uuid

from fastapi import HTTPException
from pydantic import AfterValidator, AwareDatetime, Field, model_validator
from sqlalchemy import func, select, tuple_

from server.models import ComponentCatalogPart
from .catalog_review_check import ReviewHead
from .catalog_store import CatalogStore
from .dcp import DcpModel
from .spec_models import Attribute, BoundSource, Citations, Condition, Key, Label, MissingAttribute, Note, PartIdentity, QuantityAttribute, RATING_BOUNDS, SourceReference, SpecRevision, clean_text, conditions_payload, stable_digest, validate_condition_scope
from .spec_units import Unit, UnitVersion, VERSION, canonical_quantity, convert_quantity

Rating = Literal["guaranteed", "absolute_maximum", "recommended_operating", "typical", "nominal", "informational"]
Bound = Literal["minimum", "maximum", "typical", "nominal", "exact"]
ExactPartText = Annotated[str, Field(strict=True, min_length=1, max_length=128), AfterValidator(clean_text)]


class MpnSelector(DcpModel):
    kind: Literal["mpn"]
    mpn: ExactPartText
    manufacturer: Label | None = None
    package: ExactPartText | None = None


class PartSelector(DcpModel):
    kind: Literal["part"]
    part_id: uuid.UUID
    revision_id: uuid.UUID | None = None


Selector = Annotated[Union[MpnSelector, PartSelector], Field(discriminator="kind")]


class ConditionFilter(DcpModel):
    status: Literal["complete", "partial", "unspecified", "not_applicable"]
    conditions: Annotated[list[Condition], Field(max_length=16)]

    @model_validator(mode="after")
    def scope(self):
        validate_condition_scope(self.status, self.conditions)
        return self

    def digest(self):
        return stable_digest({"status": self.status, "conditions": conditions_payload(self.conditions)})


class SpecFieldFilter(DcpModel):
    key: Key
    rating_kind: Rating | None = None
    bound: Bound | None = None
    condition_scope: ConditionFilter | None = None
    target_unit: Unit | None = None

    @model_validator(mode="after")
    def rating(self):
        if self.rating_kind and self.bound and self.bound not in RATING_BOUNDS[self.rating_kind]:
            raise ValueError("The requested rating and bound are incompatible")
        return self

    def digest(self):
        return stable_digest({**self.model_dump(mode="json"), "condition_scope": self.condition_scope.digest() if self.condition_scope else None})


class SpecLookupRequest(DcpModel):
    selector: Selector
    field_filter: Annotated[list[SpecFieldFilter], Field(max_length=16)] = Field(default_factory=list)
    expected_head_revision_id: uuid.UUID | None = None
    before: uuid.UUID | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=20)] = 20

    @model_validator(mode="after")
    def scope(self):
        if len(self.model_dump_json().encode()) > 131072:
            raise ValueError("Lookup query exceeds its JSON byte budget")
        if isinstance(self.selector, PartSelector) and self.before is not None:
            raise ValueError("Part selection has no candidate cursor")
        if len({field.digest() for field in self.field_filter}) != len(self.field_filter):
            raise ValueError("Duplicate equivalent field filters")
        return self


class ReadQuantity(DcpModel):
    dimension: Annotated[str, Field(max_length=64)]
    unit: Unit
    value: Annotated[str, Field(strict=True, max_length=128, pattern=r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$")]


class ReadAttribute(DcpModel):
    index: Annotated[int, Field(strict=True, ge=0, le=63)]
    attribute: Attribute
    canonical: ReadQuantity | None


class ReadConversion(DcpModel):
    attribute_index: Annotated[int, Field(strict=True, ge=0, le=63)]
    value: Annotated[str, Field(strict=True, max_length=128)] | None
    reason: Literal["incompatible_dimension", "not_quantity"] | None


class ReadField(DcpModel):
    request: SpecFieldFilter
    status: Literal["matched", "declared_missing", "scope_not_reviewed", "not_reviewed", "withdrawn"]
    attribute_indices: Annotated[list[int], Field(max_length=64)]
    declared_missing_index: Annotated[int, Field(strict=True, ge=0, le=63)] | None
    conversions: Annotated[list[ReadConversion], Field(max_length=64)]


class LookupRecord(DcpModel):
    part_id: uuid.UUID
    revision_id: uuid.UUID
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    record_bytes: Annotated[int, Field(strict=True, ge=1, le=294912)]
    version: Annotated[int, Field(strict=True, ge=1)]
    state: Literal["reviewed", "withdrawn"]
    identity: PartIdentity
    previous_revision_id: uuid.UUID | None
    previous_sha256: str | None


class LookupProvenance(DcpModel):
    interpretation: Literal["human_reviewed_source_claims"] = "human_reviewed_source_claims"
    units_version: UnitVersion = VERSION
    reviewed_by_user_id: uuid.UUID
    reviewed_at: AwareDatetime
    review_note: Note
    sources: Annotated[list[BoundSource], Field(min_length=1, max_length=8)]
    source_references: Annotated[list[SourceReference], Field(min_length=1, max_length=8)]
    identity_evidence: Citations


class SpecLookupResult(DcpModel):
    schema_: Literal["component_spec_lookup/1"] = Field(alias="schema", default="component_spec_lookup/1")
    project_id: uuid.UUID
    read_started_at: AwareDatetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    selector: Selector
    status: Literal["matched", "not_found", "ambiguous", "withdrawn", "head_changed"]
    candidate_count: Annotated[int, Field(strict=True, ge=0)]
    candidates: Annotated[list[ReviewHead], Field(max_length=20)] = Field(default_factory=list)
    next_cursor: uuid.UUID | None = None
    record: LookupRecord | None = None
    current_head: ReviewHead | None = None
    is_current: bool | None = None
    selection: Literal["unresolved", "current_head", "pinned_revision"] = "unresolved"
    attributes: Annotated[list[ReadAttribute], Field(max_length=64)] = Field(default_factory=list)
    fields: Annotated[list[ReadField], Field(max_length=16)] = Field(default_factory=list)
    declared_missing: Annotated[list[MissingAttribute], Field(max_length=64)] = Field(default_factory=list)
    provenance: LookupProvenance | None = None


def catalog_head(part):
    return ReviewHead(part_id=part.part_id, revision_id=part.head_revision_id, sha256=part.head_sha256, version=part.version, state=part.state,
        identity=PartIdentity(manufacturer=part.manufacturer, mpn=part.mpn, package=part.package))


def exact_catalog_text(column, value):
    # Keep the ordinary predicate usable by the catalog's existing MPN index,
    # then enforce byte-exact matching even under a nondeterministic default
    # collation. Reviewed identities are NFC; no alias/accent/case fold applies.
    return (column == value) & (column.collate("C") == value)


def project_fields(record: SpecRevision, filters: list[SpecFieldFilter]):
    if record.review is None:
        return [], [ReadField(request=field, status="withdrawn", attribute_indices=[], declared_missing_index=None, conversions=[]) for field in filters], [], None
    content = record.review.content
    selected, fields = set(), []
    missing = content.missing if not filters else [item for item in content.missing if any(field.key == item.key for field in filters)]
    missing_by_key = {item.key: index for index, item in enumerate(missing)}
    for field in filters:
        same_key = [(index, item) for index, item in enumerate(content.attributes) if item.key == field.key]
        matches = [(index, item) for index, item in same_key if (field.rating_kind is None or item.rating_kind == field.rating_kind)
            and (field.bound is None or getattr(item, "bound", None) == field.bound)
            and (field.condition_scope is None or item.condition_key() == field.condition_scope.digest())]
        indices = [index for index, _item in matches]
        selected.update(indices)
        status = "matched" if matches else "scope_not_reviewed" if same_key else "declared_missing" if field.key in missing_by_key else "not_reviewed"
        conversions = []
        if field.target_unit:
            for index, item in matches:
                value, reason = None, None
                if not isinstance(item, QuantityAttribute):
                    reason = "not_quantity"
                else:
                    try:
                        value = convert_quantity(item.value, item.unit, field.target_unit)["value"]
                    except ValueError:
                        reason = "incompatible_dimension"
                conversions.append(ReadConversion(attribute_index=index, value=value, reason=reason))
        fields.append(ReadField(request=field, status=status, attribute_indices=indices, declared_missing_index=missing_by_key.get(field.key), conversions=conversions))
    if not filters:
        selected.update(range(len(content.attributes)))
    attributes = [ReadAttribute(index=index, attribute=item, canonical=ReadQuantity(**canonical_quantity(item.value, item.unit)) if isinstance(item, QuantityAttribute) else None) for index, item in enumerate(content.attributes) if index in selected]
    provenance = LookupProvenance(units_version=record.review.units_version, reviewed_by_user_id=record.reviewed_by_user_id, reviewed_at=record.created_at, review_note=content.review_note, sources=record.review.sources,
        source_references=content.sources, identity_evidence=content.identity_evidence)
    return attributes, fields, missing, provenance


def lookup_specs(store: CatalogStore, board_id, user_id, request: SpecLookupRequest):
    project = store.documents.board_project(board_id, user_id)
    result = SpecLookupResult(project_id=project.project_id, selector=request.selector, status="not_found", candidate_count=0)
    if isinstance(request.selector, MpnSelector):
        selector = request.selector
        query = select(ComponentCatalogPart).where(ComponentCatalogPart.project_id == project.project_id, ComponentCatalogPart.owner_user_id == user_id,
            ComponentCatalogPart.version > 0, exact_catalog_text(ComponentCatalogPart.mpn, selector.mpn))
        if selector.manufacturer is not None:
            query = query.where(exact_catalog_text(ComponentCatalogPart.manufacturer, selector.manufacturer))
        if selector.package is not None:
            query = query.where(exact_catalog_text(ComponentCatalogPart.package, selector.package))
        count = store.db.scalar(select(func.count()).select_from(query.subquery()))
        result.candidate_count = count
        if request.before is not None:
            if count < 2:
                raise HTTPException(409, "Catalog candidate set changed; restart exact lookup")
            pivot = store.db.scalar(query.where(ComponentCatalogPart.part_id == request.before))
            if pivot is None:
                raise HTTPException(404, "Candidate cursor not found for this exact project query")
            query = query.where(tuple_(ComponentCatalogPart.created_at, ComponentCatalogPart.part_id) < (pivot.created_at, pivot.part_id))
        parts = list(store.db.scalars(query.order_by(ComponentCatalogPart.created_at.desc(), ComponentCatalogPart.part_id.desc()).limit(request.limit+1)))
        if not count:
            return result
        if count > 1 or len(parts) > 1:
            result.status = "ambiguous"
            result.candidate_count = max(count, len(parts))
            result.candidates = [catalog_head(part) for part in parts[:request.limit]]
            result.next_cursor = parts[request.limit-1].part_id if len(parts) > request.limit else None
            return result
        if not parts:
            result.status = "head_changed"
            return result
        part = parts[0]
        revision_id = part.head_revision_id
        historical = False
    else:
        part = store.owned(request.selector.part_id, user_id)
        if part.project_id != project.project_id:
            raise HTTPException(404, "Catalog part not found for this project")
        revision_id = request.selector.revision_id or part.head_revision_id
        historical = request.selector.revision_id is not None
        result.candidate_count = 1
    result.current_head = catalog_head(part)
    if request.expected_head_revision_id is not None and request.expected_head_revision_id != part.head_revision_id:
        result.status = "head_changed"
        return result
    _raw, record, metadata = store.record(part.part_id, revision_id, user_id)
    head = metadata["part"]
    result.current_head = ReviewHead(part_id=part.part_id, revision_id=head["head_revision_id"], sha256=head["head_sha256"], version=head["version"], state=head["state"], identity=head["identity"])
    if (not historical and not metadata["is_current"]) or (request.expected_head_revision_id is not None and request.expected_head_revision_id != result.current_head.revision_id):
        result.status = "head_changed"
        return result
    result.record = LookupRecord(part_id=record.part_id, revision_id=record.revision_id, sha256=metadata["revision"]["record_sha256"], record_bytes=metadata["revision"]["record_bytes"], version=record.version,
        state=record.state, identity=record.identity, previous_revision_id=record.previous_revision_id, previous_sha256=record.previous_sha256)
    result.status = "matched" if record.state == "reviewed" else "withdrawn"
    result.is_current = metadata["is_current"]
    result.selection = "pinned_revision" if historical else "current_head"
    result.attributes, result.fields, result.declared_missing, result.provenance = project_fields(record, request.field_filter)
    if len(result.model_dump_json(by_alias=True).encode()) > 512*1024:
        raise HTTPException(413, "The requested lookup exceeds its response budget; request fewer field scopes")
    return result
