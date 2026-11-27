"""Closed contracts for exact scenario calculations on proposal snapshots."""
from typing import Annotated, Literal
import uuid

from pydantic import Field, StrictBool, TypeAdapter, model_validator

from .dcp import DcpModel
from .engineering import ComponentOperatingPoint, ScenarioInput, TraceOperatingPoint, scenario_digest
from .spec_models import Sha256
from server.domain.board_changes import content_hash

AnalysisKind=Literal["power","thermal","trace"]
Reason=Annotated[str,Field(min_length=1,max_length=4000)]
Reasons=Annotated[list[Reason],Field(max_length=64)]
Scalar=Annotated[float,Field(strict=True)]
Nonnegative=Annotated[float,Field(strict=True,ge=0)]


class ProposalAnalysisRequest(DcpModel):
    analysis: AnalysisKind
    scenario_id: uuid.UUID
    target_ids: Annotated[list[uuid.UUID],Field(min_length=1,max_length=20,json_schema_extra={"uniqueItems":True})]

    @model_validator(mode="after")
    def unique_targets(self):
        if len(set(self.target_ids))!=len(self.target_ids):raise ValueError("Analysis targets must be distinct")
        return self


class ScenarioReference(DcpModel):
    scenario_id: uuid.UUID
    board_id: uuid.UUID
    source_revision_id: uuid.UUID
    source_revision: Annotated[int,Field(strict=True,ge=1)]
    author_user_id: uuid.UUID
    input_sha256: Sha256
    name: Annotated[str,Field(min_length=1,max_length=120)]
    input_provenance: Literal["user_supplied_unverified"]="user_supplied_unverified"


AnalysisRequests=Annotated[list[ProposalAnalysisRequest],Field(max_length=16)]


def validate_analysis_requests(value):
    values=TypeAdapter(AnalysisRequests).validate_python([item.model_dump(mode="python",warnings=False) if isinstance(item,ProposalAnalysisRequest) else item for item in value])
    identities=[(item.analysis,item.scenario_id,tuple(sorted(item.target_ids))) for item in values]
    if len(set(identities))!=len(identities):raise ValueError("Repeated analysis request")
    return values


class AnalysisSource(DcpModel):
    reference: ScenarioReference
    inputs: ScenarioInput

    @model_validator(mode="after")
    def exact_input(self):
        if self.reference.name!=self.inputs.name or self.reference.input_sha256!=scenario_digest(self.inputs):
            raise ValueError("Saved analysis inputs failed their immutable binding")
        return self


class ComponentCalculation(DcpModel):
    component_id: uuid.UUID
    reference: str
    status: Literal["estimated","insufficient_inputs"]
    missing_inputs: Reasons
    dissipation_w: Nonnegative | None=None
    load_loss_w: Nonnegative | None=None
    ground_loss_w: Nonnegative | None=None
    delivered_output_w: Nonnegative | None=None
    formula: Reason | None=None
    limitations: Reasons=Field(default_factory=list)
    inputs: ComponentOperatingPoint | None=None
    junction_estimate_c: Scalar | None=None
    temperature_rise_c: Nonnegative | None=None
    thermal_formula: Reason | None=None
    thermal_limit_status: Literal["not_evaluated"] | None=None
    scenario_threshold_status: Literal["not_evaluated","within","exceeded"] | None=None
    scenario_threshold_margin_c: Scalar | None=None
    method_reference: str | None=None

    @model_validator(mode="after")
    def actual_estimate(self):
        if self.status=="estimated":
            if self.missing_inputs or self.inputs is None or self.inputs.power is None or self.dissipation_w is None:raise ValueError("Estimated component needs actual supplied inputs and dissipation")
        elif not self.missing_inputs:raise ValueError("An incomplete component estimate needs explicit missing inputs")
        return self


class TraceCalculation(DcpModel):
    trace_id: uuid.UUID
    net_id: uuid.UUID
    layer_id: uuid.UUID
    status: Literal["estimated","insufficient_inputs"]
    engine_version: Literal["scenario-calculators/1"]
    scenario_sha256: Sha256
    missing_inputs: Reasons
    length_m: Nonnegative
    width_m: Scalar
    copper_thickness_nm: Annotated[int,Field(strict=True)] | None
    thickness_source: Literal["scenario","saved_stackup"] | None
    current_capacity_status: Literal["not_evaluated"]
    impedance_status: Literal["not_evaluated"]
    limitations: Reasons
    inputs: TraceOperatingPoint | None=None
    input_provenance: Literal["user_supplied_unverified"] | None=None
    resistance_ohm: Nonnegative | None=None
    voltage_drop_v: Scalar | None=None
    dissipation_w: Nonnegative | None=None
    formula: Reason | None=None

    @model_validator(mode="after")
    def actual_estimate(self):
        if self.status=="estimated":
            if self.missing_inputs or self.inputs is None or any(value is None for value in (self.resistance_ohm,self.voltage_drop_v,self.dissipation_w)) or self.length_m<=0 or self.width_m<=0 or self.copper_thickness_nm is None or self.copper_thickness_nm<=0:
                raise ValueError("Estimated trace needs actual supplied inputs and positive conductor geometry")
        elif not self.missing_inputs:raise ValueError("An incomplete trace estimate needs explicit missing inputs")
        return self


class CalculationOutcome(DcpModel):
    target_id: uuid.UUID
    status: Literal["estimated","insufficient_inputs","not_applicable"]
    component: ComponentCalculation | None=None
    trace: TraceCalculation | None=None
    issues: Reasons=Field(default_factory=list)

    @model_validator(mode="after")
    def exact_target(self):
        if self.status=="not_applicable":
            if self.component is not None or self.trace is not None or not self.issues:raise ValueError("Inapplicable inputs cannot provide a calculated result")
        else:
            values=[value for value in (self.component,self.trace) if value is not None]
            if len(values)!=1:raise ValueError("Each calculated target needs exactly one result")
            value=values[0];identity=value.component_id if self.component is not None else value.trace_id
            if identity!=self.target_id or value.status!=self.status:raise ValueError("Calculation target/status differs")
        return self


class AnalysisEvaluation(DcpModel):
    phase: Literal["baseline","proposed","post_commit"]
    board_sha256: Sha256
    engine_sha256: Sha256
    results: Annotated[list[CalculationOutcome],Field(min_length=1,max_length=20)]
    complete: StrictBool
    limitations: Reasons

    @model_validator(mode="after")
    def exact_completeness(self):
        if self.complete!=all(value.status=="estimated" for value in self.results):raise ValueError("Analysis completeness differs from its outcomes")
        if len({value.target_id for value in self.results})!=len(self.results):raise ValueError("Repeated calculated target")
        return self


class ApplicabilityChange(DcpModel):
    entity_type: Literal["component","trace","net","layer","net_class","board"]
    id: uuid.UUID
    label: str
    field: Annotated[str,Field(min_length=1,max_length=80)]


class PreviewAnalysisBody(DcpModel):
    request: ProposalAnalysisRequest
    source: ScenarioReference
    baseline: AnalysisEvaluation
    proposed: AnalysisEvaluation
    applicability_sha256: Sha256
    changed_fields: Annotated[list[ApplicabilityChange],Field(max_length=10000)]
    applicability_issues: Reasons
    applicability: Literal["unverified_user_assumptions"]="unverified_user_assumptions"

    @model_validator(mode="after")
    def exact_request(self):
        if self.request.scenario_id!=self.source.scenario_id or self.baseline.phase!="baseline" or self.proposed.phase!="proposed":raise ValueError("Preview analysis source/phase differs")
        for phase in (self.baseline,self.proposed):
            if [value.target_id for value in phase.results]!=self.request.target_ids:raise ValueError("Calculated targets differ from the selected request")
            validate_requested_evaluation(self.request,phase,self.source.input_sha256)
        return self


class PreviewAnalysis(PreviewAnalysisBody):
    evidence_sha256: Sha256

    @model_validator(mode="after")
    def exact_evidence(self):
        if self.evidence_sha256!=content_hash(self.model_dump(mode="json",exclude={"evidence_sha256"})):
            raise ValueError("Requested analysis evidence failed its immutable digest")
        return self


def seal_analysis(**value):
    body=PreviewAnalysisBody.model_validate(value).model_dump(mode="json")
    return PreviewAnalysis.model_validate({**body,"evidence_sha256":content_hash(body)})


class PostCommitAnalysis(DcpModel):
    request: ProposalAnalysisRequest
    source: ScenarioReference
    evaluation: AnalysisEvaluation

    @model_validator(mode="after")
    def exact_request(self):
        if self.request.scenario_id!=self.source.scenario_id or self.evaluation.phase!="post_commit" or [value.target_id for value in self.evaluation.results]!=self.request.target_ids:
            raise ValueError("Post-commit analysis source/phase/targets differ")
        validate_requested_evaluation(self.request,self.evaluation,self.source.input_sha256)
        return self


def validate_requested_evaluation(request,evaluation,source_hash):
    for outcome in evaluation.results:
        if outcome.status=="not_applicable":continue
        if request.analysis=="trace":
            if outcome.trace is None or outcome.trace.scenario_sha256!=source_hash:raise ValueError("Trace evidence differs from the requested scenario")
        elif outcome.component is None:raise ValueError("Component evidence differs from the requested analysis")
        elif request.analysis=="thermal" and outcome.status=="estimated" and (outcome.component.junction_estimate_c is None or outcome.component.inputs is None or outcome.component.inputs.thermal is None):
            raise ValueError("Estimated thermal result needs actual thermal inputs and a temperature")
