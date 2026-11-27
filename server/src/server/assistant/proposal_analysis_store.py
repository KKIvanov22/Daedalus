"""Owned saved inputs and immutable paired calculation evidence for previews."""
from fastapi import HTTPException
from sqlalchemy import select

from server.domain.board_changes import canonical_json, content_hash
from server.models import AssistantScenario, PcbBoard, PcbBoardRevision, Project
from .proposal_analysis_contracts import AnalysisSource, ScenarioReference, seal_analysis, validate_analysis_requests
from .proposal_analysis_engine import evaluate_analysis
from .scenario_rebinding import review_changes

MAX_SOURCE_BYTES=8*1024*1024


def load_analysis_sources(db,board_id,owner_id,base_revision_id,requests,*,lock=False):
    requests=validate_analysis_requests(requests)
    if not requests:return []
    identifiers={item.scenario_id for item in requests}
    query=select(AssistantScenario,PcbBoardRevision.revision).join(PcbBoardRevision,PcbBoardRevision.revision_id==AssistantScenario.board_revision_id).join(PcbBoard,PcbBoard.board_id==PcbBoardRevision.board_id).join(Project,Project.project_id==PcbBoard.project_id).where(
        AssistantScenario.scenario_id.in_(identifiers),AssistantScenario.board_revision_id==base_revision_id,PcbBoard.board_id==board_id,Project.owner_user_id==owner_id)
    if lock:query=query.with_for_update(read=True,key_share=True,of=AssistantScenario)
    rows=db.execute(query.order_by(AssistantScenario.scenario_id).execution_options(populate_existing=True,yield_per=1))
    sources=[];found=set();size=2
    try:
        for row,revision in rows:
            try:
                source=AnalysisSource(reference=ScenarioReference(scenario_id=row.scenario_id,board_id=board_id,source_revision_id=base_revision_id,
                    source_revision=revision,author_user_id=row.owner_user_id,input_sha256=row.input_sha256,name=row.inputs["name"]),inputs=row.inputs)
            except (ValueError,KeyError,TypeError):raise HTTPException(409,"Saved analysis scenario failed its immutable input binding") from None
            size+=len(canonical_json(source.model_dump(mode="json")).encode())+1
            if size>MAX_SOURCE_BYTES:raise HTTPException(413,"Selected analysis source inputs exceed the 8 MiB bounded execution input")
            sources.append(source);found.add(row.scenario_id)
    finally:
        rows.close()
    if found!=identifiers:raise HTTPException(404,"Analysis scenario not found for this exact owned base revision; review and explicitly reuse older inputs first")
    return sources


def preview_analyses(db,board_id,owner_id,base_revision_id,base,proposed,requests):
    requests=validate_analysis_requests(requests)
    sources={value.reference.scenario_id:value for value in load_analysis_sources(db,board_id,owner_id,base_revision_id,requests,lock=True)}
    results=[];reviews={};validated=set()
    for request in requests:
        source=sources[request.scenario_id]
        available={value.id for value in (base.traces if request.analysis=="trace" else base.components)}
        if not set(request.target_ids)<=available:raise HTTPException(422,"Requested analysis targets do not belong to the exact base snapshot")
        if request.scenario_id not in reviews:reviews[request.scenario_id]=review_changes(base,proposed,source.inputs)
        changes,issues=reviews[request.scenario_id]
        phases=[]
        for phase,board in [("baseline",base),("proposed",proposed)]:
            key=(phase,request.scenario_id)
            value=evaluate_analysis(board,source,request,phase,validated=key in validated)
            if not any(row.status=="not_applicable" for row in value.results):validated.add(key)
            phases.append(value)
        results.append(seal_analysis(request=request,source=source.reference,baseline=phases[0],proposed=phases[1],
            applicability_sha256=content_hash({"changes":changes,"issues":issues}),changed_fields=[{key:row[key] for key in ("entity_type","id","label","field")} for row in changes],applicability_issues=issues))
    return results
