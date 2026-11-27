"""Selected proposal contracts and a draft-only admitted-worker bridge."""
import asyncio
import json
from typing import Annotated, Literal
import uuid

from fastapi import HTTPException
from pydantic import Field, ValidationError, field_validator

from .dcp import DcpModel, ToolResult, packet
from .model_drafts import ModelDraftScope, ModelDraftStore
from .proposal_operations import OPERATION_PAYLOADS
from .proposal_analysis_contracts import PreviewAnalysis
from .proposal_sources import source_from_row
from .proposal_store import ProposalStore


class SelectEditOperationsArgs(DcpModel):
    operations: Annotated[list[Literal[tuple(OPERATION_PAYLOADS)]],Field(min_length=1,max_length=len(OPERATION_PAYLOADS),json_schema_extra={"uniqueItems":True})]

    @field_validator("operations")
    @classmethod
    def distinct(cls,value):
        if len(set(value))!=len(value):raise ValueError("Select each operation once")
        return value


class GetProposalAnalysisArgs(DcpModel):
    proposal_id: uuid.UUID
    analysis_index: Annotated[int,Field(strict=True,ge=0,le=15)]
    phase: Literal["baseline","proposed"]
    cursor: Annotated[str,Field(strict=True,max_length=2048)] | None=None
    limit: Annotated[int,Field(strict=True,ge=1,le=20)]=5


SELECT_OPERATIONS_DESCRIPTION=(
    "Select canonical operation kinds for the next step's propose_edit contract; call this alone. "
    "Choose only the kinds needed, including multiple kinds for one atomic mixed edit. "
    "Selection creates no draft and supplies no engineering evidence. Read exact saved target fields before preparing changes."
)
PROPOSE_EDIT_DESCRIPTION=(
    "Create one immutable unapproved edit draft against this turn's saved revision. "
    "Use only exact saved UUIDs and canonical integer nanometres, never rounded context coordinates. "
    "Optional fields use {present:false} to omit or {present:true,value:...} to supply; null is distinct from omission. "
    "Typed maps are arrays of unique key/value entries. New entity UUIDs are proposed identities, never authority. "
    "Supply rationale, claimed benefit and explicit risks; do not invent analyses, ratings, source pins or defaults. "
    "Canonical validation may refuse the draft. Cite this actual successful call and reference its returned proposal ID in finish_answer. "
    "The source turn must complete before approval is possible. Only explicit owner review can approve, commit or undo; this tool never saves board changes."
)


class ModelDraftTools:
    def __init__(self,*,session_factory,scope):
        self.session_factory=session_factory
        self.scope=ModelDraftScope.model_validate(scope.model_dump(mode="python",warnings=False))

    def _create(self,call,operations):
        with self.session_factory() as db:
            return ModelDraftStore(db,self.scope).create(call,operations)

    async def execute(self,call,operations,*,check):
        await check()
        base=dict(call_id=call.id,tool=call.name,board_id=str(self.scope.board_id),rev=self.scope.revision,evidence=[],warnings=[])
        try:
            result=await asyncio.to_thread(self._create,call,operations)
        except HTTPException as error:
            status="invalid_request" if error.status_code in {400,403,404,409,410,422} else "unavailable" if error.status_code in {429,503} else "failed"
            # Application errors contain canonical diagnostics, never provider
            # bodies. Unexpected server details remain private.
            detail=error.detail if error.status_code<500 else "Draft creation is unavailable"
            result=ToolResult(**base,status=status,data={"http_status":error.status_code,"error":detail})
        except ValidationError as error:
            result=ToolResult(**base,status="invalid_request",data={"error":"The intent failed canonical validation", "issues":[{"path":list(item["loc"]),"type":item["type"]} for item in error.errors(include_input=False,include_context=False,include_url=False)[:20]]})
        except ValueError:
            result=ToolResult(**base,status="invalid_request",data={"error":"The intent failed canonical validation"})
        await check()
        return result

    def _analysis(self,args,call_id,cursors,max_bytes):
        scope=self.scope
        with self.session_factory() as db:
            store=ProposalStore(db);row=store.owned(args.proposal_id,scope.user_id,body=True)
            source=source_from_row(row)
            if (row.board_id!=scope.board_id or row.base_revision_id!=scope.revision_id or source is None
                or source.message_id!=scope.message_id or source.request_sha256!=scope.request_sha256
                or source.model!=scope.model or source.provider_binding!=scope.provider_binding):
                raise HTTPException(404,"Proposal not found for this admitted turn")
            artifact=json.loads(store.artifact(row,store.clock()))
            values=artifact["checks"].get("bound_analyses",[])
            if args.analysis_index>=len(values):raise HTTPException(404,"Requested proposal analysis not found")
            analysis=PreviewAnalysis.model_validate(values[args.analysis_index])
            if (analysis.source.board_id!=row.board_id or analysis.source.source_revision_id!=row.base_revision_id
                or analysis.source.source_revision!=row.base_revision or analysis.baseline.board_sha256!=row.base_sha256
                or analysis.proposed.board_sha256!=row.preview_sha256 or analysis.baseline.engine_sha256!=analysis.proposed.engine_sha256):
                raise ValueError("Saved calculation evidence differs from its proposal snapshot")
            phase=getattr(analysis,args.phase)
            binding={"tool":"get_proposal_analysis","owner":str(scope.user_id),"board":str(scope.board_id),"revision":str(scope.revision_id),
                "message":str(scope.message_id),"proposal":str(row.proposal_id),"payload_sha256":row.payload_sha256,
                "analysis_index":args.analysis_index,"phase":args.phase,"limit":args.limit}
            try:offset=cursors.offset(args.cursor,binding)
            except ValueError:raise HTTPException(422,"Invalid or expired proposal analysis cursor") from None
            if offset>len(phase.results):raise HTTPException(422,"Cursor is outside the requested proposal analysis")
            results=[];end=offset
            def page(stop):
                complete=stop==len(phase.results)
                return ToolResult(call_id=call_id,tool="get_proposal_analysis",board_id=str(scope.board_id),rev=scope.revision,
                    status="ok" if complete and phase.complete else "partial",
                    data={"proposal_id":str(row.proposal_id),"payload_sha256":row.payload_sha256,"analysis_index":args.analysis_index,
                        "evidence_sha256":analysis.evidence_sha256,
                        "request":analysis.request.model_dump(mode="json"),"source":analysis.source.model_dump(mode="json"),"phase":args.phase,
                        "board_sha256":phase.board_sha256,"engine_sha256":phase.engine_sha256,"analysis_complete":phase.complete,
                        "offset":offset,"total_targets":len(phase.results),"results":results,"page_complete":complete,
                        "next_cursor":None if complete else cursors.next(stop,binding),"limitations":phase.limitations,
                        "applicability":analysis.applicability,"applicability_changed_fields":len(analysis.changed_fields),"applicability_issues":analysis.applicability_issues},
                    evidence=[f"board:{scope.board_id}:{scope.revision}",f"proposal:{row.proposal_id}:{row.payload_sha256}"],
                    warnings=["Proposed-phase values describe an unsaved hypothetical snapshot. User assumptions are unverified; no approval, saved edit or verified rating is implied."])
            def fits(stop):return len(json.dumps(packet(page(stop)),separators=(",",":"),ensure_ascii=True).encode())<=max_bytes
            for item in phase.results[offset:offset+args.limit]:
                results.append(item.model_dump(mode="json"))
                if not fits(end+1):results.pop();break
                end+=1
            if (not results and end<len(phase.results)) or not fits(end):raise HTTPException(413,"The tool byte budget cannot fit one requested analysis target")
            return page(end)

    async def analysis(self,args,*,call_id,check,cursors,max_bytes):
        args=GetProposalAnalysisArgs.model_validate(args.model_dump(mode="python",warnings=False))
        await check()
        base=dict(call_id=call_id,tool="get_proposal_analysis",board_id=str(self.scope.board_id),rev=self.scope.revision,evidence=[],warnings=[])
        try:result=await asyncio.to_thread(self._analysis,args,call_id,cursors,max_bytes)
        except HTTPException as error:
            result=ToolResult(**base,status="invalid_request" if error.status_code<500 else "failed",data={"http_status":error.status_code,"error":error.detail if error.status_code<500 else "Proposal analysis is unavailable"})
        except (ValueError,KeyError,TypeError):
            result=ToolResult(**base,status="failed",data={"error":"Saved proposal analysis failed its integrity checks"})
        await check()
        return result
