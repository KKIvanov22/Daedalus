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
from .sessions import digest
from .retention_policy import unavailable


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


class GetProposalSpiceArgs(DcpModel):
    proposal_id: uuid.UUID
    pair_id: uuid.UUID
    phase: Literal["baseline","proposed","post_commit"]
    cursor: Annotated[str,Field(strict=True,max_length=2048)] | None=None
    limit: Annotated[int,Field(strict=True,ge=1,le=20)]=8


SELECT_OPERATIONS_DESCRIPTION=(
    "Select canonical operation kinds for the next step's propose_edit contract; call this alone. "
    "Choose only the kinds needed, including multiple kinds for one atomic mixed edit. The next step must create the draft with propose_edit before an answer can be finalized. "
    "Selection creates no draft and supplies no engineering evidence. Read exact saved target fields before preparing changes."
)
PROPOSE_EDIT_DESCRIPTION=(
    "Create one immutable unapproved edit draft against this turn's saved revision. "
    "Use only exact saved UUIDs and canonical integer nanometres, never rounded context coordinates. "
    "Optional fields use {present:false} to omit or {present:true,value:...} to supply; null is distinct from omission. "
    "Typed maps are arrays of unique key/value entries. New entity UUIDs are proposed identities, never authority. "
    "Supply rationale, claimed benefit and explicit risks; do not invent analyses, ratings, source pins or defaults. "
    "Canonical validation may refuse the draft. Cite this actual successful call and reference its returned proposal ID in finish_answer. New preview-only entities are not saved-board highlight or focus targets; use show_proposal to navigate to the draft. "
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

    def _spice(self,args,call_id,cursors,max_bytes):
        from sqlalchemy import select
        from server.models import AssistantEditTransaction, AssistantMessage, AssistantSession, AssistantProposalSpicePair
        from .proposal_sources import source_from_row, source_states
        from .proposal_spice import ProposalSpiceRead, ProposalSpiceStore, _lock_pair_evidence, pair_view

        scope=self.scope
        with self.session_factory() as db:
            current=db.get(AssistantMessage,scope.message_id)
            session=db.get(AssistantSession,current.session_id) if current else None
            store=ProposalStore(db);checked_at=store.clock()
            if (current is None or session is None or current.board_revision_id!=scope.revision_id
                or session.owner_user_id!=scope.user_id or session.board_id!=scope.board_id
                or current.status!="running" or current.cancel_requested or current.lease_expires_at is None or current.lease_expires_at<=checked_at
                or current.request_hash!=scope.request_sha256 or digest(current.request)!=scope.request_sha256 or current.model!=scope.model
                or unavailable(session,checked_at) or not session.provider_consent or session.provider_binding!=scope.provider_binding):
                raise HTTPException(404,"Proposal SPICE result not found for this assistant session")
            row=store.owned(args.proposal_id,scope.user_id,body=args.phase!="post_commit")
            source=source_from_row(row)
            if (row.board_id!=scope.board_id or source is None or source.session_id!=session.session_id
                or source_states(db,[row.proposal_id],checked_at).get(row.proposal_id)!="draft"):
                raise HTTPException(404,"Proposal SPICE result not found for this assistant session")
            transaction=db.scalar(select(AssistantEditTransaction).where(
                AssistantEditTransaction.proposal_id==row.proposal_id,AssistantEditTransaction.owner_user_id==scope.user_id,
                AssistantEditTransaction.project_id==row.project_id,AssistantEditTransaction.board_id==row.board_id))
            if args.phase=="post_commit":
                if transaction is None or transaction.committed_revision_id!=scope.revision_id:
                    raise HTTPException(404,"Saved SPICE result not found for this assistant session revision")
                committed=ProposalSpiceStore(db).committed_list(transaction,transaction.audit_json)
                pair=next((value for value in committed.pairs if value.pair_id==args.pair_id),None)
                if pair is None:raise HTTPException(404,"Proposal SPICE result not found")
                view=pair
            else:
                if (transaction is not None or row.base_revision_id!=scope.revision_id or row.payload_json is None
                    or row.expires_at<=checked_at):
                    raise HTTPException(404,"Proposal SPICE result not found for this assistant session revision")
                pair_row=db.scalar(_lock_pair_evidence(select(AssistantProposalSpicePair).where(
                    AssistantProposalSpicePair.pair_id==args.pair_id,AssistantProposalSpicePair.proposal_id==row.proposal_id,
                    AssistantProposalSpicePair.owner_user_id==scope.user_id)))
                if pair_row is None:raise HTTPException(404,"Proposal SPICE result not found")
                store.artifact(row,checked_at)
                view=pair_view(db,pair_row)
            evidence=(view.preview_evidence if args.phase in {"baseline","proposed"} else view.post_commit_evidence)
            result_hash=(view.preview_result_sha256 if args.phase in {"baseline","proposed"} else view.post_result_sha256)
            selected=(view.baseline if args.phase=="baseline" else view.proposed if args.phase=="proposed" else view.post_commit)
            if selected is None:raise HTTPException(404,"Requested proposal SPICE phase is unavailable")
            if evidence is not None:
                if args.phase=="baseline":selected=evidence.baseline
                elif args.phase=="proposed":selected=evidence.proposed
                else:selected=evidence.result
            summary=selected.summary
            raw_signals=summary.get("signals",[])
            if not isinstance(raw_signals,list):raise HTTPException(500,"Saved SPICE summary failed its closed contract")
            binding={"tool":"get_proposal_spice","owner":str(scope.user_id),"board":str(scope.board_id),
                "revision":str(scope.revision_id),"message":str(scope.message_id),"session":str(session.session_id),
                "proposal":str(row.proposal_id),"payload_sha256":row.payload_sha256,"pair":str(view.pair_id),
                "phase":args.phase,"input_sha256":selected.input_sha256,"result_sha256":result_hash,"limit":args.limit}
            try:offset=cursors.offset(args.cursor,binding)
            except ValueError:raise HTTPException(422,"Invalid or expired proposal SPICE cursor") from None
            if offset>len(raw_signals):raise HTTPException(422,"Cursor is outside the saved SPICE summary")
            results=[];end=offset
            def page(stop):
                complete=stop==len(raw_signals)
                tool_status="ok" if complete and selected.status=="completed" else "partial" if selected.status=="completed" else "queued" if selected.status in {"pending","running"} else "failed"
                data=ProposalSpiceRead.model_validate({"schema":"proposal_spice_read/1","proposal_id":str(row.proposal_id),"payload_sha256":row.payload_sha256,
                        "pair_id":str(view.pair_id),"phase":args.phase,"status":selected.status,"error_code":selected.error_code,
                        "scenario_id":str(view.scenario_id),"scenario_sha256":view.scenario_sha256,"run":view.run.model_dump(mode="json"),
                        "target_snapshot_sha256":selected.target_snapshot_sha256,
                        "target_revision_id":str(selected.target_revision_id) if selected.target_revision_id else None,
                        "input_sha256":selected.input_sha256,"result_sha256":result_hash,"artifact_sha256":selected.artifact_sha256,
                        "cache_hit":selected.cache_hit,"compute_milliseconds":selected.compute_milliseconds,
                        "usage_uncertain_seconds":selected.usage_uncertain_seconds,"summary":{**{key:value for key,value in summary.items() if key!="signals"},
                            "signals":results},"offset":offset,"total_signals":len(raw_signals),"page_complete":complete,
                        "next_cursor":None if complete else cursors.next(stop,binding)}).model_dump(mode="json",by_alias=True)
                value=ToolResult(call_id=call_id,tool="get_proposal_spice",board_id=str(scope.board_id),rev=scope.revision,
                    status=tool_status,data=data,
                    evidence=[f"proposal:{row.proposal_id}:{row.payload_sha256}",f"proposal_spice:{view.pair_id}:{args.phase}:{result_hash or selected.input_sha256}"],
                    warnings=["SPICE uses explicit user-supplied unverified models. A hypothetical preview phase is not the saved revision; only post_commit targets the committed revision."])
                return value
            def fits(stop):return len(json.dumps(packet(page(stop)),separators=(",",":"),ensure_ascii=True).encode())<=max_bytes
            for item in raw_signals[offset:offset+args.limit]:
                results.append(item)
                if not fits(end+1):results.pop();break
                end+=1
            if (not results and end<len(raw_signals)) or not fits(end):raise HTTPException(413,"The tool byte budget cannot fit one SPICE signal summary")
            return page(end)

    async def spice(self,args,*,call_id,check,cursors,max_bytes):
        args=GetProposalSpiceArgs.model_validate(args.model_dump(mode="python",warnings=False))
        await check()
        base=dict(call_id=call_id,tool="get_proposal_spice",board_id=str(self.scope.board_id),rev=self.scope.revision,evidence=[],warnings=[])
        try:result=await asyncio.to_thread(self._spice,args,call_id,cursors,max_bytes)
        except HTTPException as error:
            result=ToolResult(**base,status="invalid_request" if error.status_code<500 else "failed",
                data={"http_status":error.status_code,"error":error.detail if error.status_code<500 else "Proposal SPICE result is unavailable"})
        except (ValueError,KeyError,TypeError):
            result=ToolResult(**base,status="failed",data={"error":"Saved proposal SPICE result failed its integrity checks"})
        await check()
        return result
