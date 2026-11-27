"""Pure calculations on exact snapshots; no database, network or model access."""
from functools import lru_cache
import hashlib
from importlib.metadata import version
from pathlib import Path

from server.domain.board_changes import content_hash
from server.domain.serialization import to_payload
from server.domain.validation_provenance import validation_engine_fingerprint
from .engineering import _analyze_components_validated, _analyze_trace_validated, validate_targets
from .proposal_analysis_contracts import AnalysisEvaluation, AnalysisSource, CalculationOutcome, ComponentCalculation, PostCommitAnalysis, ProposalAnalysisRequest, TraceCalculation


@lru_cache(maxsize=1)
def analysis_engine_fingerprint():
    folder=Path(__file__).resolve().parent
    digest=hashlib.sha256(content_hash({"validation":validation_engine_fingerprint(),"pydantic":version("pydantic")}).encode())
    for name in ("proposal_analysis_contracts.py","proposal_analysis_engine.py","engineering.py","scenario_rebinding.py","spice.py","dcp.py","spec_models.py"):
        digest.update(name.encode());digest.update((folder/name).read_bytes())
    return digest.hexdigest()


def evaluate_analysis(board,source,request,phase,*,validated=False):
    source=AnalysisSource.model_validate(source.model_dump(mode="python",warnings=False))
    request=ProposalAnalysisRequest.model_validate(request.model_dump(mode="python",warnings=False))
    if request.scenario_id!=source.reference.scenario_id:raise ValueError("Analysis source does not match the request")
    if source.reference.board_id!=board.id:raise ValueError("Analysis source belongs to another board")
    if source.reference.source_revision+(1 if phase=="post_commit" else 0)!=board.revision:raise ValueError("Analysis source revision does not match this evaluation phase")
    outcomes=[]
    try:
        if not validated:validate_targets(board,source.inputs)
        if request.analysis=="trace":
            raw=[_analyze_trace_validated(board,source.inputs,str(target)) for target in request.target_ids]
            limitations=["Only the requested saved trace geometries and unchanged explicit current/material assumptions were evaluated.","No safe-current, impedance, self-heating or transient thermal result is provided."]
        else:
            result=_analyze_components_validated(board,source.inputs,[str(value) for value in request.target_ids],thermal=request.analysis=="thermal")
            raw=result["results"]
            limitations=result["limitations"]
    except ValueError as error:
        outcomes=[CalculationOutcome(target_id=target,status="not_applicable",issues=[str(error)]) for target in request.target_ids]
        limitations=["The requested scenario could not be applied to this exact snapshot; no calculated outcome or engineering pass is claimed."]
    else:
        # Result contract failures are engine failures, never missing inputs.
        # Validate only after the applicability exception boundary above.
        for row in raw:
            if request.analysis=="trace":
                value=TraceCalculation.model_validate(row)
                outcomes.append(CalculationOutcome(target_id=value.trace_id,status=value.status,trace=value))
            else:
                value=ComponentCalculation.model_validate(row)
                outcomes.append(CalculationOutcome(target_id=value.component_id,status=value.status,component=value))
    return AnalysisEvaluation(phase=phase,board_sha256=content_hash(to_payload(board)),engine_sha256=analysis_engine_fingerprint(),results=outcomes,
        complete=all(value.status=="estimated" for value in outcomes),limitations=[*limitations,"Scenario inputs and their physical/electrical applicability are user assertions, not verified ratings or measured operating conditions."])


def evaluate_post_commit(board,requests,sources):
    indexed={value.reference.scenario_id:value for value in sources}
    if len(indexed)!=len(sources):raise ValueError("Repeated post-commit scenario source")
    values=[];validated=set()
    for request in requests:
        if request.scenario_id not in indexed:raise ValueError("Post-commit analysis source is missing")
        source=indexed[request.scenario_id]
        result=evaluate_analysis(board,source,request,"post_commit",validated=request.scenario_id in validated)
        # Only successful scenario applicability may skip repeated netlist and
        # target validation; missing or removed identities remain explicit.
        if not any(value.status=="not_applicable" for value in result.results):validated.add(request.scenario_id)
        values.append(PostCommitAnalysis(request=request,source=source.reference,evaluation=result))
    return values
