"""Deterministic, source-pinned multi-case component alternative analysis.

This compares human-reviewed catalog claims. It does not simulate a candidate,
bind it to a board, or certify electrical/package interchangeability.
"""
from datetime import datetime, timezone
from typing import Annotated, Literal, Union
import uuid

from fastapi import HTTPException
from pydantic import AwareDatetime, Field, model_validator

from .catalog_compare import (
    CandidateComparison,
    ComparedCandidate,
    ComparisonCandidate,
    ComparisonCell,
    QuantityComparisonField,
    compare_candidates,
    comparison_cells,
    lookup_filter,
)
from .catalog_lookup import (
    Bound,
    ConditionFilter,
    LookupRecord,
    Rating,
    SpecFieldFilter,
    SpecLookupRequest,
    lookup_specs,
)
from .catalog_review_check import ReviewHead
from .catalog_search import (
    CatalogConstraint,
    ConstraintCheck,
    QuantityConstraint,
    TextConstraint,
    evaluate_constraint,
)
from .catalog_store import CatalogStore
from .dcp import DcpModel
from .spec_models import Key, Number, RATING_BOUNDS, clean_text, stable_digest
from .spec_units import Unit, canonical_quantity


class OptimizationCandidatePin(DcpModel):
    part_id: uuid.UUID
    revision_id: uuid.UUID
    expected_head_revision_id: uuid.UUID
    role: Literal["baseline", "alternative"]

    @model_validator(mode="after")
    def current_pin(self):
        if self.revision_id != self.expected_head_revision_id:
            raise ValueError("Optimization requires the explicitly observed current review pin")
        return self


class OptimizationObjective(DcpModel):
    key: Key
    rating_kind: Rating
    bound: Bound
    preference: Literal["lower", "higher"]
    target_unit: Unit | None = None

    @model_validator(mode="after")
    def qualified(self):
        if self.bound not in RATING_BOUNDS[self.rating_kind]:
            raise ValueError("The objective rating and bound are incompatible")
        return self


class OptimizationQuantityConstraint(DcpModel):
    kind: Literal["quantity"]
    key: Key
    rating_kind: Rating
    bound: Bound
    relation: Literal["eq", "le", "lt", "ge", "gt"]
    value: Number
    unit: Unit

    @model_validator(mode="after")
    def qualified(self):
        if self.bound not in RATING_BOUNDS[self.rating_kind]:
            raise ValueError("The constraint rating and bound are incompatible")
        canonical_quantity(self.value, self.unit)
        return self


class OptimizationTextConstraint(DcpModel):
    kind: Literal["text"]
    key: Key
    rating_kind: Literal["informational"]
    relation: Literal["eq", "ne"]
    value: Annotated[str, Field(strict=True, min_length=1, max_length=2000)]

    @model_validator(mode="after")
    def normalized(self):
        if clean_text(self.value) != self.value:
            raise ValueError("The text constraint must be NFC-normalized and trimmed")
        return self


OptimizationConstraint = Annotated[
    Union[OptimizationQuantityConstraint, OptimizationTextConstraint],
    Field(discriminator="kind"),
]


class OptimizationScenario(DcpModel):
    scenario_id: Annotated[str, Field(strict=True, min_length=1, max_length=32, pattern=r"^[a-z][a-z0-9_-]*$")]
    label: Annotated[str, Field(strict=True, min_length=1, max_length=100)]
    condition_scope: ConditionFilter
    constraints: Annotated[list[OptimizationConstraint], Field(min_length=1, max_length=4)]
    objectives: Annotated[list[OptimizationObjective], Field(min_length=1, max_length=4)]

    @model_validator(mode="after")
    def complete_scope(self):
        if self.condition_scope.status != "complete" or not self.condition_scope.conditions:
            raise ValueError("Each optimization scenario requires a complete, explicit source condition scope")
        if clean_text(self.label) != self.label:
            raise ValueError("Scenario labels must be NFC-normalized text without surrounding whitespace")
        objective_keys = [stable_digest({
            "key": item.key,
            "rating_kind": item.rating_kind,
            "bound": item.bound,
            "condition_scope": self.condition_scope.digest(),
        }) for item in self.objectives]
        if len(set(objective_keys)) != len(objective_keys):
            raise ValueError("Duplicate optimization objectives")
        constraint_keys = []
        for item in self.constraints:
            identity = {**item.model_dump(mode="json"), "condition_scope": self.condition_scope.digest()}
            if isinstance(item, OptimizationQuantityConstraint):
                identity["quantity"] = canonical_quantity(item.value, item.unit)
                identity["value"] = None
                identity["unit"] = None
            constraint_keys.append(stable_digest(identity))
        if len(set(constraint_keys)) != len(constraint_keys):
            raise ValueError("Duplicate equivalent optimization constraints")
        return self

    def comparison_fields(self):
        return [QuantityComparisonField(
            kind="quantity",
            key=item.key,
            rating_kind=item.rating_kind,
            bound=item.bound,
            condition_scope=self.condition_scope,
            target_unit=item.target_unit,
            preference=item.preference,
        ) for item in self.objectives]

    def catalog_constraints(self):
        return [constraint_for_scenario(item, self.condition_scope) for item in self.constraints]


class OptimizationRequest(DcpModel):
    candidates: Annotated[list[OptimizationCandidatePin], Field(min_length=2, max_length=4)]
    scenarios: Annotated[list[OptimizationScenario], Field(min_length=2, max_length=4)]

    @model_validator(mode="after")
    def bounded(self):
        if len(self.model_dump_json().encode()) > 131072:
            raise ValueError("Optimization query exceeds its JSON byte budget")
        if sum(item.role == "baseline" for item in self.candidates) != 1:
            raise ValueError("Select exactly one baseline candidate")
        if len({item.part_id for item in self.candidates}) != len(self.candidates):
            raise ValueError("Select each catalog part identity only once")
        if len({item.scenario_id for item in self.scenarios}) != len(self.scenarios):
            raise ValueError("Optimization scenario identifiers must be unique")
        if len({item.condition_scope.digest() for item in self.scenarios}) != len(self.scenarios):
            raise ValueError("Optimization scenarios must use distinct exact condition scopes")
        return self


class OptimizationCandidateEvaluation(DcpModel):
    candidate_index: Annotated[int, Field(strict=True, ge=0, le=3)]
    status: Literal["matched", "withdrawn", "head_changed"]
    record: LookupRecord | None
    current_head: ReviewHead
    is_current: bool | None
    constraint_status: Literal["passes", "fails", "unknown"]
    constraint_checks: Annotated[list[ConstraintCheck], Field(min_length=1, max_length=4)]
    objective_cells: Annotated[list[ComparisonCell], Field(min_length=1, max_length=4)]


class OptimizationScenarioResult(DcpModel):
    scenario_id: Annotated[str, Field(min_length=1, max_length=32)]
    label: Annotated[str, Field(min_length=1, max_length=100)]
    read_started_at: AwareDatetime
    condition_scope: ConditionFilter
    constraints: Annotated[list[CatalogConstraint], Field(min_length=1, max_length=4)]
    objectives: Annotated[list[OptimizationObjective], Field(min_length=1, max_length=4)]
    evaluations: Annotated[list[OptimizationCandidateEvaluation], Field(min_length=2, max_length=4)]
    pairs: Annotated[list[CandidateComparison], Field(max_length=6)]
    source_frontier: Annotated[list[Annotated[int, Field(strict=True, ge=0, le=3)]], Field(max_length=4)] | None
    frontier_status: Literal["complete_for_known_source_constraints", "insufficient_evidence"]


class OptimizationCandidateResult(DcpModel):
    requested: OptimizationCandidatePin
    baseline: bool


class OptimizationResult(DcpModel):
    schema_: Literal["component_alternative_optimization/1"] = Field(alias="schema", default="component_alternative_optimization/1")
    project_id: uuid.UUID
    read_started_at: AwareDatetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    interpretation: Literal["human_reviewed_source_frontier_not_board_applicability"] = "human_reviewed_source_frontier_not_board_applicability"
    candidates: Annotated[list[OptimizationCandidateResult], Field(min_length=2, max_length=4)]
    scenarios: Annotated[list[OptimizationScenarioResult], Field(min_length=2, max_length=4)]
    robust_source_frontier: Annotated[list[Annotated[int, Field(strict=True, ge=0, le=3)]], Field(max_length=4)] | None
    status: Literal["complete", "insufficient_evidence", "no_common_source_candidate"]
    limitations: Annotated[list[Annotated[str, Field(max_length=300)]], Field(min_length=1, max_length=8)] = Field(default_factory=lambda: [
        "Source constraints and Pareto preferences evaluate only the cited review claims under the exact requested conditions.",
        "This read does not bind catalog candidates to board components or prove fit, pinout, package, electrical, thermal, manufacturing, or scenario applicability.",
        "No candidate is modified or simulated; inspect exact source citations and run board-specific checks or solver analyses before approval.",
        "No weighted score is inferred. Pareto frontiers preserve explicit tradeoffs and baseline comparison.",
    ])


def constraint_filter(constraint, condition_scope):
    return SpecFieldFilter(
        key=constraint.key,
        rating_kind=constraint.rating_kind,
        bound=constraint.bound if isinstance(constraint, QuantityConstraint) else None,
        condition_scope=condition_scope,
    )


def constraint_for_scenario(constraint, condition_scope):
    if isinstance(constraint, OptimizationQuantityConstraint):
        return QuantityConstraint(**constraint.model_dump(mode="json"), condition_scope=condition_scope)
    return TextConstraint(**constraint.model_dump(mode="json"), condition_scope=condition_scope)


def classify_constraints(checks):
    if any(item.status == "not_met" for item in checks):
        return "fails"
    if any(item.status == "unknown" for item in checks):
        return "unknown"
    return "passes"


def _ordered_filters(scenario):
    objectives = scenario.comparison_fields()
    constraints = scenario.catalog_constraints()
    filters, positions = [], {}

    def position(item):
        digest = item.digest()
        if digest not in positions:
            positions[digest] = len(filters)
            filters.append(item)
        return positions[digest]

    objective_positions = [position(lookup_filter(item)) for item in objectives]
    constraint_positions = [position(constraint_filter(item, scenario.condition_scope)) for item in constraints]
    if len(filters) > 8:
        raise ValueError("Optimization scenario exceeds the supported unique field count")
    return objectives, constraints, filters, objective_positions, constraint_positions


def optimize_specs(store: CatalogStore, board_id, user_id, request: OptimizationRequest) -> OptimizationResult:
    project = store.documents.board_project(board_id, user_id)
    baseline_index = next(index for index, item in enumerate(request.candidates) if item.role == "baseline")
    candidate_results = [OptimizationCandidateResult(requested=item, baseline=index == baseline_index) for index, item in enumerate(request.candidates)]
    scenario_results = []

    for scenario in request.scenarios:
        started = datetime.now(timezone.utc)
        objectives, constraints, filters, objective_positions, constraint_positions = _ordered_filters(scenario)
        compared, evaluations = [], []
        for candidate_index, pin in enumerate(request.candidates):
            lookup = lookup_specs(store, board_id, user_id, SpecLookupRequest(
                selector={"kind": "part", "part_id": pin.part_id, "revision_id": pin.revision_id},
                expected_head_revision_id=pin.expected_head_revision_id,
                field_filter=filters,
            ))
            if lookup.current_head is None:
                raise HTTPException(500, "Optimization failed catalog-head observation checks")
            objective_lookup = lookup.model_copy(update={"fields": [lookup.fields[index] for index in objective_positions]})
            cells = comparison_cells(objective_lookup, objectives)
            constraint_lookup = lookup.model_copy(update={"fields": [lookup.fields[index] for index in constraint_positions]})
            checks = [evaluate_constraint(index, constraint, constraint_lookup) for index, constraint in enumerate(constraints)]
            constraint_status = "unknown" if lookup.status != "matched" else classify_constraints(checks)
            evaluations.append(OptimizationCandidateEvaluation(
                candidate_index=candidate_index,
                status=lookup.status,
                record=lookup.record,
                current_head=lookup.current_head,
                is_current=lookup.is_current,
                constraint_status=constraint_status,
                constraint_checks=checks,
                objective_cells=cells,
            ))
            compared.append(ComparedCandidate(
                requested=ComparisonCandidate(
                    part_id=pin.part_id,
                    revision_id=pin.revision_id,
                    expected_head_revision_id=pin.expected_head_revision_id,
                ),
                status=lookup.status,
                record=lookup.record,
                current_head=lookup.current_head,
                is_current=lookup.is_current,
                cells=cells,
            ))

        # Preserve every pair, including unknown and incompatible cells, so the
        # baseline comparison never silently drops a candidate with incomplete
        # evidence. Only the frontier below is restricted to fully eligible rows.
        pairs, _all_frontier, _all_status = compare_candidates(compared, objectives)

        passes = [
            index for index, evaluation in enumerate(evaluations)
            if evaluation.constraint_status == "passes"
            and evaluation.status == "matched"
            and all(cell.status == "matched" for cell in evaluation.objective_cells)
        ]
        eligible = [compared[index] for index in passes]
        _eligible_pairs, local_frontier, _local_status = compare_candidates(eligible, objectives)
        frontier_complete = all(item.constraint_status != "unknown" for item in evaluations)
        frontier_complete = frontier_complete and all(
            item.status != "matched" or item.constraint_status != "passes"
            or all(cell.status == "matched" for cell in item.objective_cells)
            for item in evaluations
        )
        frontier_complete = frontier_complete and all(
            cell.status == "matched" for cell in evaluations[baseline_index].objective_cells
        )
        source_frontier = [passes[index] for index in local_frontier] if frontier_complete and local_frontier is not None else None
        scenario_results.append(OptimizationScenarioResult(
            scenario_id=scenario.scenario_id,
            label=scenario.label,
            read_started_at=started,
            condition_scope=scenario.condition_scope,
            constraints=constraints,
            objectives=scenario.objectives,
            evaluations=evaluations,
            pairs=pairs,
            source_frontier=source_frontier,
            frontier_status="complete_for_known_source_constraints" if frontier_complete else "insufficient_evidence",
        ))

    complete = all(item.source_frontier is not None for item in scenario_results)
    if complete:
        frontier = set(scenario_results[0].source_frontier or [])
        for scenario in scenario_results[1:]:
            frontier.intersection_update(scenario.source_frontier or [])
        robust_frontier = sorted(frontier)
        status = "complete" if robust_frontier else "no_common_source_candidate"
    else:
        robust_frontier = None
        status = "insufficient_evidence"

    result = OptimizationResult(
        project_id=project.project_id,
        candidates=candidate_results,
        scenarios=scenario_results,
        robust_source_frontier=robust_frontier,
        status=status,
    )
    if len(result.model_dump_json(by_alias=True).encode()) > 1024 * 1024:
        raise HTTPException(413, "Optimization result exceeds its response budget; reduce candidates, scenarios, or fields")
    return result
