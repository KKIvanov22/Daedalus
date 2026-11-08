"""Bounded owned catalog scans; source predicates are never applicability proofs."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal, Union
import uuid

from fastapi import HTTPException
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pydantic import AfterValidator, AwareDatetime, Field, model_validator
from sqlalchemy import select, tuple_

from server.models import ComponentCatalogPart
from .catalog_lookup import ConditionFilter, ExactPartText, LookupRecord, ReadQuantity, SpecFieldFilter, SpecLookupRequest, lookup_specs, exact_catalog_text
from .catalog_review_check import ReviewHead
from .dcp import DcpModel
from .spec_models import Number, Key, Label, RATING_BOUNDS, QuantityAttribute, clean_text, stable_digest
from .spec_units import Unit, canonical_quantity


class ConstraintScope(DcpModel):
    key: Key
    rating_kind: Literal["guaranteed", "absolute_maximum", "recommended_operating", "typical", "nominal", "informational"]
    condition_scope: ConditionFilter


class QuantityConstraint(ConstraintScope):
    kind: Literal["quantity"]
    bound: Literal["minimum", "maximum", "typical", "nominal", "exact"]
    relation: Literal["eq", "le", "lt", "ge", "gt"]
    value: Number
    unit: Unit

    @model_validator(mode="after")
    def qualified(self):
        if self.bound not in RATING_BOUNDS[self.rating_kind]:
            raise ValueError("The requested rating and bound are incompatible")
        canonical_quantity(self.value, self.unit)
        return self


class TextConstraint(ConstraintScope):
    kind: Literal["text"]
    rating_kind: Literal["informational"]
    relation: Literal["eq", "ne"]
    value: Annotated[str, Field(strict=True, min_length=1, max_length=2000), AfterValidator(clean_text)]


CatalogConstraint = Annotated[Union[QuantityConstraint, TextConstraint], Field(discriminator="kind")]


class CatalogSearchRequest(DcpModel):
    manufacturer: Label | None = None
    package: ExactPartText | None = None
    mpn_contains: ExactPartText | None = None
    constraints: Annotated[list[CatalogConstraint], Field(min_length=1, max_length=8)]
    limit: Annotated[int, Field(strict=True, ge=1, le=10)] = 5
    cursor: Annotated[str, Field(strict=True, max_length=2048)] | None = None

    @model_validator(mode="after")
    def bounded(self):
        if len(self.model_dump_json().encode()) > 131072:
            raise ValueError("Catalog search exceeds its JSON byte budget")
        keys = [stable_digest({**item.model_dump(mode="json"), "condition_scope":item.condition_scope.digest(),
            **({"quantity":canonical_quantity(item.value,item.unit), "value":None, "unit":None} if isinstance(item,QuantityConstraint) else {})}) for item in self.constraints]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate equivalent catalog constraints")
        return self


class ConstraintObservation(DcpModel):
    attribute_index: Annotated[int, Field(strict=True, ge=0, le=63)]
    kind: Literal["quantity", "text"]
    value: Annotated[str, Field(strict=True, max_length=2000)]
    unit: Unit | None
    canonical: ReadQuantity | None


class ConstraintCheck(DcpModel):
    constraint_index: Annotated[int, Field(strict=True, ge=0, le=7)]
    status: Literal["met", "not_met", "unknown"]
    reason: Literal["source_value", "declared_missing", "not_reviewed", "scope_not_reviewed", "withdrawn", "head_changed", "incompatible_dimension", "incompatible_type"]
    observation: ConstraintObservation | None = None


class SearchCandidate(DcpModel):
    head: ReviewHead
    record: LookupRecord | None
    status: Literal["met", "not_met", "unknown"]
    checks: Annotated[list[ConstraintCheck], Field(min_length=1, max_length=8)]


class CatalogSearchResult(DcpModel):
    schema_: Literal["component_catalog_search/1"] = Field(alias="schema", default="component_catalog_search/1")
    project_id: uuid.UUID
    read_started_at: AwareDatetime = Field(default_factory=lambda:datetime.now(timezone.utc))
    interpretation: Literal["human_reviewed_source_predicates_not_board_applicability"] = "human_reviewed_source_predicates_not_board_applicability"
    ordering: Literal["identity_created_descending_not_preference"] = "identity_created_descending_not_preference"
    query: CatalogSearchRequest
    candidates: Annotated[list[SearchCandidate], Field(max_length=10)] = Field(default_factory=list)
    scanned: Annotated[int, Field(strict=True, ge=0, le=10)] = 0
    complete: bool = True
    next_cursor: Annotated[str, Field(max_length=2048)] | None = None


def search_binding(request, project_id, board_id, user_id):
    return {"project":str(project_id), "board":str(board_id), "user":str(user_id),
        "query":stable_digest(request.model_dump(mode="json",exclude={"cursor"}))}


def search_position(cursor, binding, signer):
    if cursor is None:
        return None
    try:
        value = signer.loads(cursor,max_age=3600)
        if value["binding"] != binding:
            raise ValueError()
        created = datetime.fromisoformat(value["created_at"])
        if created.tzinfo is None or created.utcoffset() is None:
            raise ValueError()
        return created, uuid.UUID(value["part_id"])
    except (BadSignature, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(400,"Invalid or expired catalog search cursor for this query") from None


def evaluate_constraint(index, constraint, lookup):
    if lookup.status in {"withdrawn", "head_changed"}:
        return ConstraintCheck(constraint_index=index,status="unknown",reason=lookup.status)
    field = lookup.fields[index]
    if field.status != "matched":
        return ConstraintCheck(constraint_index=index,status="unknown",reason=field.status)
    # Fully specified rating, bound and condition scope identify at most one
    # claim in a valid immutable review. Never pick a favourable observation.
    attributes = [item for item in lookup.attributes if item.index in field.attribute_indices]
    if len(attributes) != 1:
        raise HTTPException(500,"Catalog constraint scope failed uniqueness checks")
    item = attributes[0]
    attribute = item.attribute
    quantity = isinstance(attribute,QuantityAttribute)
    observation = ConstraintObservation(attribute_index=item.index,kind="quantity" if quantity else "text",value=attribute.value,
        unit=attribute.unit if quantity else None,canonical=item.canonical)
    check = ConstraintCheck(constraint_index=index,status="unknown",reason="incompatible_type",observation=observation)
    if quantity != isinstance(constraint,QuantityConstraint):
        return check
    if quantity:
        expected = canonical_quantity(constraint.value,constraint.unit)
        if item.canonical.dimension != expected["dimension"]:
            check.reason = "incompatible_dimension"
            return check
        actual, target = Decimal(item.canonical.value), Decimal(expected["value"])
    else:
        actual, target = attribute.value, constraint.value
    relation = constraint.relation
    met = actual == target if relation == "eq" else actual != target if relation == "ne" else actual <= target if relation == "le" else actual < target if relation == "lt" else actual >= target if relation == "ge" else actual > target
    check.status, check.reason = "met" if met else "not_met", "source_value"
    return check


def search_catalog(store, board_id, user_id, request: CatalogSearchRequest, secret: str):
    project = store.documents.board_project(board_id,user_id)
    result = CatalogSearchResult(project_id=project.project_id,query=request)
    signer = URLSafeTimedSerializer(secret,salt="component-catalog-search-v1")
    binding = search_binding(request,project.project_id,board_id,user_id)
    position = search_position(request.cursor,binding,signer)
    query = select(ComponentCatalogPart).where(ComponentCatalogPart.project_id == project.project_id,ComponentCatalogPart.owner_user_id == user_id,ComponentCatalogPart.version > 0)
    if request.manufacturer is not None:
        query = query.where(exact_catalog_text(ComponentCatalogPart.manufacturer,request.manufacturer))
    if request.package is not None:
        query = query.where(exact_catalog_text(ComponentCatalogPart.package,request.package))
    if request.mpn_contains is not None:
        query = query.where(ComponentCatalogPart.mpn.collate("C").contains(request.mpn_contains,autoescape=True))
    if position:
        query = query.where(tuple_(ComponentCatalogPart.created_at,ComponentCatalogPart.part_id) < position)
    # Each request scans at most ten immutable records (under 3 MiB stored
    # input). Nonmatches and unknowns are returned, never silently skipped.
    parts = list(store.db.scalars(query.order_by(ComponentCatalogPart.created_at.desc(),ComponentCatalogPart.part_id.desc()).limit(request.limit+1)))
    filters = [{"key":item.key,"rating_kind":item.rating_kind,"condition_scope":item.condition_scope.model_dump(mode="json"),
        **({"bound":item.bound} if isinstance(item,QuantityConstraint) else {})} for item in request.constraints]
    # Different predicates may intentionally test the same fully qualified
    # field. Lookup rejects duplicate filters, so fetch unique scopes once.
    unique, digests, positions = [], [], []
    for item in filters:
        digest = SpecFieldFilter(**item).digest()
        if digest not in digests:
            unique.append(item)
            digests.append(digest)
        positions.append(digests.index(digest))
    for part in parts[:request.limit]:
        lookup = lookup_specs(store,board_id,user_id,SpecLookupRequest(selector={"kind":"part","part_id":part.part_id},expected_head_revision_id=part.head_revision_id,field_filter=unique))
        if lookup.current_head is None:
            raise HTTPException(500,"Catalog search failed head observation checks")
        if lookup.status == "matched":
            lookup.fields = [lookup.fields[position] for position in positions]
        checks = [evaluate_constraint(index,item,lookup) for index,item in enumerate(request.constraints)]
        status = "not_met" if any(check.status == "not_met" for check in checks) else "unknown" if any(check.status == "unknown" for check in checks) else "met"
        result.candidates.append(SearchCandidate(head=lookup.current_head,record=lookup.record,status=status,checks=checks))
    result.scanned = len(result.candidates)
    result.complete = len(parts) <= request.limit
    if not result.complete:
        last = parts[request.limit-1]
        result.next_cursor = signer.dumps({"binding":binding,"created_at":last.created_at.isoformat(),"part_id":str(last.part_id)})
    if len(result.model_dump_json(by_alias=True).encode()) > 512*1024:
        raise HTTPException(413,"Catalog search exceeds its response budget; request fewer constraints or a smaller page")
    return result
