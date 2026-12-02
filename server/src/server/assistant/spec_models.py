"""Human-reviewed source claims; extraction alone never constructs these."""
import hashlib
import json
from decimal import Decimal
from types import MappingProxyType
from typing import Annotated, Literal, Union
import unicodedata
import uuid

from pydantic import AfterValidator, AwareDatetime, ConfigDict, Field, field_validator, model_validator

from .dcp import DcpModel
from .document_parse_models import PageNumber, Sha256
from .document_sources import DocumentReceipt
from .spec_units import DECIMAL_PATTERN, PREVIOUS_VERSION, UNITS_V1, Unit, UnitVersion, VERSION, canonical_quantity


def clean_text(value: str) -> str:
    if value != value.strip() or not value or unicodedata.normalize("NFC", value) != value:
        raise ValueError("Use nonempty NFC text without surrounding whitespace")
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value):
        raise ValueError("Control and formatting characters are not allowed")
    return value


def clean_note(value: str) -> str:
    if value != value.strip() or not value or unicodedata.normalize("NFC", value) != value:
        raise ValueError("Use nonempty NFC text without surrounding whitespace")
    if any(char not in "\t\n\r" and unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value):
        raise ValueError("Hidden control and formatting characters are not allowed")
    return value


Label = Annotated[str, Field(strict=True, min_length=1, max_length=160), AfterValidator(clean_text)]
Note = Annotated[str, Field(strict=True, min_length=1, max_length=4000), AfterValidator(clean_note)]
Key = Annotated[str, Field(strict=True, pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Number = Annotated[str, Field(strict=True, max_length=38, pattern="^"+DECIMAL_PATTERN+"$")]
RATING_BOUNDS = MappingProxyType({"guaranteed": ("minimum", "maximum", "exact"), "absolute_maximum": ("minimum", "maximum"), "recommended_operating": ("minimum", "maximum", "nominal"), "typical": ("typical",), "nominal": ("nominal",), "informational": ("exact",)})


def stable_digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class PartIdentity(DcpModel):
    manufacturer: Label
    mpn: Annotated[str, Field(strict=True, min_length=1, max_length=128), AfterValidator(clean_text)]
    package: Annotated[str, Field(strict=True, min_length=1, max_length=128), AfterValidator(clean_text)]

    def digest(self):
        # No inferred aliases, punctuation removal, case folding or package
        # family substitution. Explicitly reviewed identities remain distinct.
        return stable_digest(self.model_dump())


class TextLocation(DcpModel):
    method: Literal["parsed_text"]
    page: PageNumber
    section: Label
    text_sha256: Sha256
    offset: Annotated[int, Field(strict=True, ge=0, le=200000)]
    quote: Annotated[str, Field(strict=True, min_length=1, max_length=2000)]

    @field_validator("quote")
    @classmethod
    def source_text(cls, value):
        if not value.strip() or any(char not in "\t\n\r" and unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value):
            raise ValueError("Use nonempty normalized source text")
        return value


class VisualLocation(DcpModel):
    method: Literal["pdf_visual_review"]
    page: PageNumber
    section: Label


Location = Annotated[Union[TextLocation, VisualLocation], Field(discriminator="method")]


class Citation(DcpModel):
    document_id: uuid.UUID
    location: Location


Citations = Annotated[list[Citation], Field(min_length=1, max_length=8)]


class SourceReference(DcpModel):
    document_id: uuid.UUID
    parse_id: uuid.UUID
    pdf_sha256: Sha256
    document_revision: Label
    revision_evidence: Annotated[list[Location], Field(min_length=1, max_length=4)]


class QuantityCondition(DcpModel):
    kind: Literal["quantity"]
    key: Key
    relation: Literal["eq", "le", "lt", "ge", "gt"]
    value: Number
    unit: Unit

    @model_validator(mode="after")
    def quantity(self):
        canonical_quantity(self.value, self.unit)
        return self


class TextCondition(DcpModel):
    kind: Literal["text"]
    key: Key
    value: Annotated[str, Field(strict=True, min_length=1, max_length=500), AfterValidator(clean_text)]


Condition = Annotated[Union[QuantityCondition, TextCondition], Field(discriminator="kind")]


def conditions_payload(conditions):
    result = []
    for condition in conditions:
        data = condition.model_dump()
        if isinstance(condition, QuantityCondition):
            data.pop("value"); data.pop("unit")
            data.update(canonical_quantity(condition.value, condition.unit))
        result.append(data)
    return sorted(result, key=lambda value: json.dumps(value, sort_keys=True))


def consistent_bounds(items):
    lower = upper = None
    for relation, text in items:
        value = Decimal(text)
        inclusive = relation in {"eq", "ge", "le"}
        if relation in {"eq", "ge", "gt"}:
            if lower is None or value > lower[0]:
                lower = (value, inclusive)
            elif value == lower[0]:
                lower = (value, lower[1] and inclusive)
        if relation in {"eq", "le", "lt"}:
            if upper is None or value < upper[0]:
                upper = (value, inclusive)
            elif value == upper[0]:
                upper = (value, upper[1] and inclusive)
    if lower is not None and upper is not None and (lower[0] > upper[0] or lower[0] == upper[0] and not (lower[1] and upper[1])):
        raise ValueError("Contradictory quantity bounds")


def validate_condition_scope(status, raw_conditions):
    if status in {"complete", "partial"} and not raw_conditions or status in {"unspecified", "not_applicable"} and raw_conditions:
        raise ValueError("Condition status must describe the supplied conditions")
    conditions = conditions_payload(raw_conditions)
    if len({stable_digest(value) for value in conditions}) != len(conditions):
        raise ValueError("Duplicate equivalent conditions")
    types, quantities, labels = {}, {}, {}
    for item in conditions:
        signature = (item["kind"], item.get("dimension"))
        if item["key"] in types and types[item["key"]] != signature:
            raise ValueError("Condition keys must have consistent types and dimensions")
        types[item["key"]] = signature
        if item["kind"] == "quantity":
            quantities.setdefault(item["key"], []).append((item["relation"], item["value"]))
        elif item["key"] in labels and labels[item["key"]] != item["value"]:
            raise ValueError("Contradictory text conditions")
        else:
            labels[item["key"]] = item["value"]
    for bounds in quantities.values():
        consistent_bounds(bounds)


class AttributeBase(DcpModel):
    key: Key
    label: Label
    conditions_status: Literal["complete", "partial", "unspecified", "not_applicable"]
    conditions: Annotated[list[Condition], Field(max_length=16)]
    citations: Citations

    @model_validator(mode="after")
    def conditions_binding(self):
        validate_condition_scope(self.conditions_status, self.conditions)
        return self

    def condition_key(self):
        return stable_digest({"status": self.conditions_status, "conditions": conditions_payload(self.conditions)})


class QuantityAttribute(AttributeBase):
    kind: Literal["quantity"]
    rating_kind: Literal["guaranteed", "absolute_maximum", "recommended_operating", "typical", "nominal", "informational"]
    bound: Literal["minimum", "maximum", "typical", "nominal", "exact"]
    value: Number
    unit: Unit

    @model_validator(mode="after")
    def rating_binding(self):
        if self.bound not in RATING_BOUNDS[self.rating_kind]:
            raise ValueError("The bound is incompatible with the rating kind")
        canonical_quantity(self.value, self.unit)
        return self


class TextAttribute(AttributeBase):
    kind: Literal["text"]
    rating_kind: Literal["informational"]
    value: Annotated[str, Field(strict=True, min_length=1, max_length=2000), AfterValidator(clean_text)]


Attribute = Annotated[Union[QuantityAttribute, TextAttribute], Field(discriminator="kind")]


class MissingAttribute(DcpModel):
    key: Key
    reason: Literal["not_specified", "not_reviewed", "ambiguous", "unreadable", "not_applicable"]
    note: Note


class ReviewContent(DcpModel):
    identity: PartIdentity
    sources: Annotated[list[SourceReference], Field(min_length=1, max_length=8)]
    identity_evidence: Citations
    attributes: Annotated[list[Attribute], Field(max_length=64)]
    missing: Annotated[list[MissingAttribute], Field(max_length=64)]
    review_note: Note
    source_reviewed: Literal[True]

    @field_validator("source_reviewed", mode="before")
    @classmethod
    def explicit_review(cls, value):
        if value is not True:
            raise ValueError("Explicit human source review is required")
        return value

    def citations(self):
        return [*self.identity_evidence, *(citation for attribute in self.attributes for citation in attribute.citations), *(Citation(document_id=source.document_id, location=location) for source in self.sources for location in source.revision_evidence)]

    @model_validator(mode="after")
    def scope_binding(self):
        documents = {source.document_id for source in self.sources}
        if len(documents) != len(self.sources) or len({source.parse_id for source in self.sources}) != len(self.sources):
            raise ValueError("Each document/parse source must be unique")
        citations = self.citations()
        if len(citations) > 256 or sum(len(item.location.quote.encode()) for item in citations if isinstance(item.location, TextLocation)) > 65536:
            raise ValueError("Citation budget exceeded")
        claim_citations = [*self.identity_evidence, *(citation for attribute in self.attributes for citation in attribute.citations)]
        if any(item.document_id not in documents for item in citations) or {item.document_id for item in claim_citations} != documents:
            raise ValueError("Citations must reference the declared sources")
        signatures, dimensions, bounds = set(), {}, {}
        for attribute in self.attributes:
            dimension = canonical_quantity(attribute.value, attribute.unit)["dimension"] if isinstance(attribute, QuantityAttribute) else "text"
            if attribute.key in dimensions and dimensions[attribute.key] != dimension:
                raise ValueError("Attribute keys must have consistent types and dimensions")
            dimensions[attribute.key] = dimension
            signature = (attribute.key, attribute.rating_kind, getattr(attribute, "bound", None), attribute.condition_key())
            if signature in signatures:
                raise ValueError("Duplicate attribute/rating/bound/condition scope")
            signatures.add(signature)
            if isinstance(attribute, QuantityAttribute) and attribute.bound in {"minimum", "maximum", "exact", "nominal"}:
                group = (attribute.key, attribute.rating_kind, attribute.condition_key())
                relation = {"minimum": "ge", "maximum": "le", "exact": "eq", "nominal": "eq"}[attribute.bound]
                bounds.setdefault(group, []).append((relation, canonical_quantity(attribute.value, attribute.unit)["value"]))
        for values in bounds.values():
            consistent_bounds(values)
        missing = [item.key for item in self.missing]
        if len(set(missing)) != len(missing) or set(missing) & dimensions.keys():
            raise ValueError("Missing attributes must be unique and cannot also be supplied")
        if not self.attributes and not self.missing:
            raise ValueError("Record reviewed attributes or explicit missing fields")
        if len(self.model_dump_json().encode()) > 131072:
            raise ValueError("Review content exceeds the JSON budget")
        return self


class CreateSpecReview(DcpModel):
    client_request_id: uuid.UUID
    expected_revision_id: uuid.UUID | None
    content: ReviewContent


class WithdrawSpecReview(DcpModel):
    client_request_id: uuid.UUID
    expected_revision_id: uuid.UUID
    reason: Note


class BoundSource(DcpModel):
    document_id: uuid.UUID
    parse_id: uuid.UUID
    receipt: DocumentReceipt
    parser_sha256: Sha256
    parse_result_sha256: Sha256
    parsed_at: Annotated[AwareDatetime, Field(strict=True)]
    document_pages: PageNumber


class BoundReview(DcpModel):
    content: ReviewContent
    sources: Annotated[list[BoundSource], Field(min_length=1, max_length=8)]
    interpretation: Literal["human_reviewed_source_claims"] = "human_reviewed_source_claims"
    units_version: UnitVersion = VERSION

    @model_validator(mode="after")
    def source_binding(self):
        if self.units_version == PREVIOUS_VERSION:
            for item in self.content.attributes:
                if isinstance(item, QuantityAttribute) and item.unit not in UNITS_V1:
                    raise ValueError("catalog_units/1 review contains a unit introduced in catalog_units/2")
                if any(isinstance(condition, QuantityCondition) and condition.unit not in UNITS_V1 for condition in item.conditions):
                    raise ValueError("catalog_units/1 review conditions contain a unit introduced in catalog_units/2")
        requested = {source.document_id: source for source in self.content.sources}
        if len(self.sources) != len(requested) or {source.document_id for source in self.sources} != set(requested):
            raise ValueError("Bound sources must match the reviewed source scope")
        for source in self.sources:
            selected = requested[source.document_id]
            if source.parse_id != selected.parse_id or source.receipt.sha256 != selected.pdf_sha256:
                raise ValueError("Bound source identity mismatch")
        pages = {source.document_id: source.document_pages for source in self.sources}
        if any(item.location.page > pages[item.document_id] for item in self.content.citations()):
            raise ValueError("Citation page exceeds its bound source")
        if len(self.model_dump_json(by_alias=True).encode()) > 262144:
            raise ValueError("Bound review exceeds the JSON budget")
        return self


class SpecRevision(DcpModel):
    model_config = ConfigDict(populate_by_name=False, validate_by_name=False, validate_by_alias=True)
    schema_: Literal["component_spec/1"] = Field(alias="schema")
    revision_id: uuid.UUID
    part_id: uuid.UUID
    project_id: uuid.UUID
    reviewed_by_user_id: uuid.UUID
    created_at: Annotated[AwareDatetime, Field(strict=True)]
    version: Annotated[int, Field(strict=True, ge=1)]
    previous_revision_id: uuid.UUID | None
    previous_sha256: Sha256 | None
    identity: PartIdentity
    state: Literal["reviewed", "withdrawn"]
    review: BoundReview | None
    withdrawal_reason: Note | None

    @model_validator(mode="after")
    def revision_binding(self):
        if self.previous_revision_id == self.revision_id:
            raise ValueError("A revision cannot refer to itself")
        if (self.version == 1) != (self.previous_revision_id is None and self.previous_sha256 is None) or (self.previous_revision_id is None) != (self.previous_sha256 is None):
            raise ValueError("Revision lineage is incomplete")
        if self.state == "reviewed":
            if self.review is None or self.withdrawal_reason is not None or self.review.content.identity != self.identity:
                raise ValueError("Reviewed content must bind the exact part identity")
        elif self.review is not None or self.withdrawal_reason is None or self.version == 1:
            raise ValueError("Withdrawal requires a prior review and a reason")
        return self
