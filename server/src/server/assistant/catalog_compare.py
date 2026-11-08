"""Pinned source comparisons; explicit preferences never certify replacements."""
from datetime import datetime, timezone
from decimal import Context, Decimal, localcontext
from itertools import combinations
from typing import Annotated, Literal, Union
import uuid

from fastapi import HTTPException
from pydantic import AwareDatetime, Field, model_validator

from .catalog_lookup import Bound, ConditionFilter, LookupRecord, Rating, ReadQuantity, SpecFieldFilter, SpecLookupRequest, lookup_specs
from .catalog_review_check import ReviewHead
from .catalog_search import ConstraintObservation
from .dcp import DcpModel
from .spec_models import Key, MissingAttribute, QuantityAttribute, RATING_BOUNDS
from .spec_units import Unit, decimal_text


class ComparisonCandidate(DcpModel):
    part_id: uuid.UUID
    revision_id: uuid.UUID
    expected_head_revision_id: uuid.UUID | None = None


class QuantityComparisonField(DcpModel):
    kind: Literal["quantity"]
    key: Key
    rating_kind: Rating
    bound: Bound
    condition_scope: ConditionFilter
    target_unit: Unit | None = None
    preference: Literal["lower","higher","none"] = "none"

    @model_validator(mode="after")
    def qualification(self):
        if self.bound not in RATING_BOUNDS[self.rating_kind]:
            raise ValueError("The requested rating and bound are incompatible")
        return self


class TextComparisonField(DcpModel):
    kind: Literal["text"]
    key: Key
    rating_kind: Literal["informational"]
    condition_scope: ConditionFilter
    preference: Literal["none"] = "none"


ComparisonField = Annotated[Union[QuantityComparisonField,TextComparisonField],Field(discriminator="kind")]


def lookup_filter(field):
    return SpecFieldFilter(key=field.key,rating_kind=field.rating_kind,condition_scope=field.condition_scope,
        **({"bound":field.bound,"target_unit":field.target_unit} if isinstance(field,QuantityComparisonField) else {}))


class CatalogComparisonRequest(DcpModel):
    candidates: Annotated[list[ComparisonCandidate],Field(min_length=2,max_length=4)]
    fields: Annotated[list[ComparisonField],Field(min_length=1,max_length=8)]

    @model_validator(mode="after")
    def bounded(self):
        if len(self.model_dump_json().encode())>131072:
            raise ValueError("Comparison query exceeds its JSON byte budget")
        if len({(item.part_id,item.revision_id) for item in self.candidates})!=len(self.candidates):
            raise ValueError("Duplicate comparison revision pins")
        signatures=[(item.kind,lookup_filter(item).model_copy(update={"target_unit":None}).digest()) for item in self.fields]
        if len(set(signatures))!=len(signatures):
            raise ValueError("Duplicate equivalent comparison fields")
        return self


class ComparisonCell(DcpModel):
    field_index: Annotated[int,Field(strict=True,ge=0,le=7)]
    status: Literal["matched","declared_missing","not_reviewed","scope_not_reviewed","withdrawn","head_changed","incompatible_type","incompatible_target_unit"]
    observation: ConstraintObservation | None = None
    source_scope: ConditionFilter | None = None
    converted_value: Annotated[str,Field(max_length=128)] | None = None
    declared_missing: MissingAttribute | None = None


class ComparedCandidate(DcpModel):
    requested: ComparisonCandidate
    status: Literal["matched","withdrawn","head_changed"]
    record: LookupRecord | None
    current_head: ReviewHead
    is_current: bool | None
    cells: Annotated[list[ComparisonCell],Field(min_length=1,max_length=8)]


class FieldComparison(DcpModel):
    field_index: Annotated[int,Field(strict=True,ge=0,le=7)]
    relation: Literal["equal","less","greater","different","incomparable"]
    reason: Literal["source_values","missing_or_unreviewed_scope","incompatible_dimension","incompatible_type","incompatible_target_unit"]
    preference_result: Literal["left","right","tie","not_requested","unknown"]
    left_minus_right: ReadQuantity | None = None


class CandidateComparison(DcpModel):
    left_index: Annotated[int,Field(strict=True,ge=0,le=3)]
    right_index: Annotated[int,Field(strict=True,ge=0,le=3)]
    fields: Annotated[list[FieldComparison],Field(min_length=1,max_length=8)]
    preference_result: Literal["left_dominates","right_dominates","tie","tradeoff","not_requested","insufficient_evidence"]


class CatalogComparisonResult(DcpModel):
    schema_: Literal["component_spec_comparison/1"] = Field(alias="schema",default="component_spec_comparison/1")
    project_id: uuid.UUID
    read_started_at: AwareDatetime = Field(default_factory=lambda:datetime.now(timezone.utc))
    interpretation: Literal["human_reviewed_source_comparison_not_board_applicability"] = "human_reviewed_source_comparison_not_board_applicability"
    fields: Annotated[list[ComparisonField],Field(min_length=1,max_length=8)]
    candidates: Annotated[list[ComparedCandidate],Field(min_length=2,max_length=4)] = Field(default_factory=list)
    pairs: Annotated[list[CandidateComparison],Field(max_length=6)] = Field(default_factory=list)
    preferred_frontier: Annotated[list[Annotated[int,Field(strict=True,ge=0,le=3)]],Field(max_length=4)] | None = None
    frontier_status: Literal["not_requested","insufficient_evidence","complete_for_requested_preferences"] = "not_requested"


def comparison_cells(lookup,fields):
    cells=[]
    for index,field in enumerate(fields):
        if lookup.status in {"withdrawn","head_changed"}:
            cells.append(ComparisonCell(field_index=index,status=lookup.status));continue
        read=lookup.fields[index]
        cell=ComparisonCell(field_index=index,status=read.status)
        if read.declared_missing_index is not None:
            cell.declared_missing=lookup.declared_missing[read.declared_missing_index]
        if read.status == "matched":
            values=[item for item in lookup.attributes if item.index in read.attribute_indices]
            if len(values)!=1:raise HTTPException(500,"Comparison field scope failed uniqueness checks")
            item=values[0];attribute=item.attribute
            quantity=isinstance(attribute,QuantityAttribute)
            cell.observation=ConstraintObservation(attribute_index=item.index,kind=attribute.kind,value=attribute.value,unit=attribute.unit if quantity else None,canonical=item.canonical)
            cell.source_scope=ConditionFilter(status=attribute.conditions_status,conditions=attribute.conditions)
            if quantity != isinstance(field,QuantityComparisonField):
                cell.status="incompatible_type"
            elif isinstance(field,QuantityComparisonField) and field.target_unit:
                conversion=read.conversions[0]
                if conversion.reason is not None:cell.status="incompatible_target_unit"
                else:cell.converted_value=conversion.value
        cells.append(cell)
    return cells


def compare_field(index,field,left,right):
    result=FieldComparison(field_index=index,relation="incomparable",reason="missing_or_unreviewed_scope",preference_result="unknown" if field.preference!="none" else "not_requested")
    if left.status!="matched" or right.status!="matched":
        for reason in ["incompatible_type","incompatible_target_unit"]:
            if reason in {left.status,right.status}:result.reason=reason;break
        return result
    a,b=left.observation,right.observation
    if isinstance(field,QuantityComparisonField):
        if a.canonical.dimension!=b.canonical.dimension:
            result.reason="incompatible_dimension";return result
        av,bv=Decimal(a.canonical.value),Decimal(b.canonical.value)
        result.relation="equal" if av==bv else "less" if av<bv else "greater"
        with localcontext(Context(prec=96)):
            delta=av-bv
        temperature=a.canonical.dimension=="temperature"
        result.left_minus_right=ReadQuantity(dimension="temperature_difference" if temperature else a.canonical.dimension,unit="delta_K" if temperature else a.canonical.unit,value=decimal_text(delta))
        if field.preference!="none":
            result.preference_result="tie" if av==bv else "left" if (av<bv)==(field.preference=="lower") else "right"
    else:
        result.relation="equal" if a.value==b.value else "different"
    result.reason="source_values"
    return result


def compare_candidates(candidates,fields):
    pairs=[]
    preferred=[index for index,field in enumerate(fields) if field.preference!="none"]
    for left,right in combinations(range(len(candidates)),2):
        comparisons=[compare_field(index,field,candidates[left].cells[index],candidates[right].cells[index]) for index,field in enumerate(fields)]
        choices={comparisons[index].preference_result for index in preferred}
        status="not_requested" if not preferred else "insufficient_evidence" if "unknown" in choices else "tradeoff" if {"left","right"}.issubset(choices) else "left_dominates" if "left" in choices else "right_dominates" if "right" in choices else "tie"
        pairs.append(CandidateComparison(left_index=left,right_index=right,fields=comparisons,preference_result=status))
    if not preferred:return pairs,None,"not_requested"
    if any(pair.preference_result=="insufficient_evidence" for pair in pairs):return pairs,None,"insufficient_evidence"
    dominated={pair.right_index if pair.preference_result=="left_dominates" else pair.left_index for pair in pairs if pair.preference_result in {"left_dominates","right_dominates"}}
    return pairs,[index for index in range(len(candidates)) if index not in dominated],"complete_for_requested_preferences"


def compare_specs(store,board_id,user_id,request:CatalogComparisonRequest):
    project=store.documents.board_project(board_id,user_id)
    result=CatalogComparisonResult(project_id=project.project_id,fields=request.fields)
    # Different field kinds can intentionally target the same key/scope. Fetch
    # each equivalent lookup scope once, then evaluate the explicit type.
    unique,digests,positions=[],[],[]
    for field in request.fields:
        item=lookup_filter(field);digest=item.digest()
        if digest not in digests:unique.append(item);digests.append(digest)
        positions.append(digests.index(digest))
    for candidate in request.candidates:
        lookup=lookup_specs(store,board_id,user_id,SpecLookupRequest(selector={"kind":"part","part_id":candidate.part_id,"revision_id":candidate.revision_id},expected_head_revision_id=candidate.expected_head_revision_id,field_filter=unique))
        if lookup.current_head is None:raise HTTPException(500,"Comparison failed head observation checks")
        if lookup.status=="matched":lookup.fields=[lookup.fields[index] for index in positions]
        result.candidates.append(ComparedCandidate(requested=candidate,status=lookup.status,record=lookup.record,current_head=lookup.current_head,is_current=lookup.is_current,cells=comparison_cells(lookup,request.fields)))
    result.pairs,result.preferred_frontier,result.frontier_status=compare_candidates(result.candidates,request.fields)
    if len(result.model_dump_json(by_alias=True).encode())>1024*1024:
        raise HTTPException(413,"Comparison exceeds its response budget; request fewer fields or candidates")
    return result
