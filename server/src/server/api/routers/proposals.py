"""Owned draft preview inspection; approval/commit are separate capabilities."""
from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.responses import JSONResponse
from sqlalchemy import select

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.assistant.proposal_operations import CreateProposalRequest
from server.assistant.proposal_artifacts import ArtifactTooLarge
from server.assistant.proposal_store import DismissPreviewRequest, ProposalPage, ProposalReceipt, ProposalSettings, ProposalStore
from server.assistant.proposal_authorization import ApprovalGrant, ApprovalStore, ApprovePreviewRequest, CommitPreviewRequest, TransactionResult, TransactionPage
from server.assistant.proposal_spice import ProposalSpiceRequest, ProposalSpicePairView, ProposalSpicePairsPage, ProposalSpiceStore
from server.assistant.proposal_postchecks import artifact as postcheck_artifact
from server.assistant.proposal_undo import UndoProposalRequest, create_undo
from server.domain.commands import CommandError
from server.services.pcb_service import StaleRevisionError
from server.services.rate_limit_service import RateLimitExceeded
from server.assistant.analysis_store import WAKE_QUEUE
from server.services.redis_client import get_redis_client
from server.models import AnalysisJob, AssistantProposalSpicePair

def no_cache(response:Response):
    response.headers["Cache-Control"]="no-store"


class PrivateValidationRoute(APIRoute):
    def get_route_handler(self):
        original=super().get_route_handler()
        async def handle(request):
            try:return await original(request)
            except RequestValidationError as error:
                return JSONResponse({"detail":[{key:item[key] for key in ("loc","msg","type") if key in item} for item in error.errors()]},status_code=422,headers={"Cache-Control":"no-store"})
        return handle


router = APIRouter(prefix="/assistant", tags=["edit-proposals"], dependencies=[Depends(no_cache)],route_class=PrivateValidationRoute)
config = ProposalSettings.from_environment()


def rate(limiter, user, *, write=False):
    try:
        limiter.check(namespace="edit-proposal:write" if write else "edit-proposal:read", subject=str(user),
            limit=config.write_rate_limit if write else config.read_rate_limit, window_seconds=60)
    except RateLimitExceeded as error:
        raise HTTPException(429, "Proposal request limit exceeded", headers={"Retry-After":str(error.retry_after_seconds)}) from None


@router.post("/boards/{board_id}/proposals", status_code=201, response_model=ProposalReceipt)
def create_preview(board_id:uuid.UUID, body:CreateProposalRequest, user:CurrentUser, db:DbSession, limiter:RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    try:
        return ProposalStore(db,config).create(board_id,user.user_id,body)
    except StaleRevisionError as error:
        raise HTTPException(409, {"code":"stale_revision", "current_revision_id":str(error.current_revision_id)}) from None
    except ArtifactTooLarge as error:
        raise HTTPException(413, str(error)) from None
    except (CommandError, ValueError) as error:
        raise HTTPException(422, str(error)) from None


@router.get("/boards/{board_id}/proposals", response_model=ProposalPage)
def list_previews(board_id:uuid.UUID, user:CurrentUser, db:DbSession, limiter:RateLimiterDependency,
                  before:uuid.UUID | None=None, limit:Annotated[int,Query(ge=1,le=20)]=10):
    rate(limiter,user.user_id)
    return ProposalStore(db,config).page(board_id,user.user_id,before,limit)


@router.get("/proposals/{proposal_id}", response_model=ProposalReceipt)
def read_preview(proposal_id:uuid.UUID, user:CurrentUser, db:DbSession, limiter:RateLimiterDependency):
    rate(limiter,user.user_id)
    store=ProposalStore(db,config)
    return store.summary(store.owned(proposal_id,user.user_id),store.clock())


@router.get("/proposals/{proposal_id}/artifact")
def download_preview(proposal_id:uuid.UUID, user:CurrentUser, db:DbSession, limiter:RateLimiterDependency):
    rate(limiter,user.user_id)
    store=ProposalStore(db,config)
    row=store.owned(proposal_id,user.user_id,body=True)
    return Response(store.artifact(row,store.clock()),media_type="application/json",headers={
        "Cache-Control":"no-store", "Content-Disposition":f'attachment; filename="edit-proposal-{proposal_id}.json"',
        "ETag":f'"{row.payload_sha256}"', "X-Content-Type-Options":"nosniff"})


@router.post("/proposals/{proposal_id}/dismiss", response_model=ProposalReceipt)
def dismiss_preview(proposal_id:uuid.UUID, body:DismissPreviewRequest, user:CurrentUser, db:DbSession, limiter:RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    return ProposalStore(db,config).dismiss(proposal_id,user.user_id,body.payload_sha256)


@router.get("/proposals/{proposal_id}/spice",response_model=ProposalSpicePairsPage)
def list_proposal_spice(proposal_id:uuid.UUID,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id)
    return ProposalSpiceStore(db).list(proposal_id,user.user_id)


@router.post("/proposals/{proposal_id}/spice",status_code=202,response_model=ProposalSpicePairView)
def create_proposal_spice(proposal_id:uuid.UUID,body:ProposalSpiceRequest,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    try:
        pair=ProposalSpiceStore(db).create(proposal_id,user.user_id,body)
    except ValueError as error:
        raise HTTPException(422,str(error)) from None
    try:
        redis=get_redis_client()
        for identifier in (pair.baseline.job_id,pair.proposed.job_id):redis.lpush(WAKE_QUEUE,str(identifier))
        redis.ltrim(WAKE_QUEUE,0,999)
    except Exception:pass
    return pair


@router.post("/proposals/{proposal_id}/spice/{pair_id}/cancel",response_model=ProposalSpicePairView)
def cancel_proposal_spice(proposal_id:uuid.UUID,pair_id:uuid.UUID,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    return ProposalSpiceStore(db).cancel(pair_id,user.user_id,proposal_id)


@router.get("/proposals/{proposal_id}/changes")
def list_changes(proposal_id:uuid.UUID, user:CurrentUser, db:DbSession, limiter:RateLimiterDependency,
                 offset:Annotated[int,Query(ge=0,le=1000000)]=0, limit:Annotated[int,Query(ge=1,le=100)]=50):
    rate(limiter,user.user_id)
    return ProposalStore(db,config).changes(proposal_id,user.user_id,offset=offset,limit=limit)


@router.get("/proposals/{proposal_id}/changes/{index}")
def read_change(proposal_id:uuid.UUID, index:Annotated[int,Path(ge=0,le=1000000)],
                user:CurrentUser, db:DbSession, limiter:RateLimiterDependency):
    rate(limiter,user.user_id)
    return ProposalStore(db,config).change(proposal_id,user.user_id,index)


@router.post("/proposals/{proposal_id}/approve",status_code=201,response_model=ApprovalGrant)
def approve_preview(proposal_id:uuid.UUID,body:ApprovePreviewRequest,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    try:return ApprovalStore(db).approve(proposal_id,user.user_id,body)
    except (CommandError,ValueError) as error:raise HTTPException(422,str(error)) from None


@router.get("/proposals/{proposal_id}/base")
def read_proposal_base(proposal_id:uuid.UUID,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id)
    row,text=ProposalStore(db,config).base_artifact(proposal_id,user.user_id)
    return Response(text,media_type="application/json",headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","ETag":f'"{row.base_sha256}"',
        "Content-Disposition":f'attachment; filename="edit-base-{proposal_id}.json"'})


@router.post("/proposals/{proposal_id}/commit",status_code=201,response_model=TransactionResult)
def commit_preview(proposal_id:uuid.UUID,body:CommitPreviewRequest,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    try:
        result=ApprovalStore(db).commit(proposal_id,user.user_id,body)
        jobs=list(db.scalars(select(AnalysisJob.job_id).join(AssistantProposalSpicePair,AssistantProposalSpicePair.pair_id==AnalysisJob.proposal_pair_id).where(
            AssistantProposalSpicePair.proposal_id==proposal_id,AnalysisJob.proposal_phase=="post_commit",AnalysisJob.status=="pending")))
        if jobs:
            try:
                redis=get_redis_client()
                for identifier in jobs:redis.lpush(WAKE_QUEUE,str(identifier))
                redis.ltrim(WAKE_QUEUE,0,999)
            except Exception:pass
        return result
    except StaleRevisionError as error:raise HTTPException(409,{"code":"stale_revision","current_revision_id":str(error.current_revision_id)}) from None
    except (CommandError,ValueError) as error:raise HTTPException(422,str(error)) from None


@router.post("/proposals/{proposal_id}/revoke-approval")
def revoke_approval(proposal_id:uuid.UUID,body:DismissPreviewRequest,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    return ApprovalStore(db).revoke(proposal_id,user.user_id,body.payload_sha256)


@router.get("/transactions/{transaction_id}",response_model=TransactionResult)
def read_transaction(transaction_id:uuid.UUID,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id)
    store=ApprovalStore(db)
    return store.response(store.owned_transaction(transaction_id,user.user_id))


@router.get("/transactions/{transaction_id}/spice",response_model=ProposalSpicePairsPage)
def read_transaction_spice(transaction_id:uuid.UUID,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id)
    row,audit_json=ApprovalStore(db).audit(transaction_id,user.user_id)
    return ProposalSpiceStore(db).committed_list(row,audit_json)


@router.get("/boards/{board_id}/transactions",response_model=TransactionPage)
def list_transactions(board_id:uuid.UUID,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency,
                      before:uuid.UUID|None=None,limit:Annotated[int,Query(ge=1,le=20)]=10):
    rate(limiter,user.user_id)
    return ApprovalStore(db).page(board_id,user.user_id,before,limit)


@router.post("/transactions/{transaction_id}/undo-proposals",status_code=201,response_model=ProposalReceipt)
def create_undo_preview(transaction_id:uuid.UUID,body:UndoProposalRequest,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    try:return create_undo(ApprovalStore(db),transaction_id,user.user_id,body)
    except StaleRevisionError as error:raise HTTPException(409,{"code":"stale_revision","current_revision_id":str(error.current_revision_id)}) from None
    except ArtifactTooLarge as error:raise HTTPException(413,str(error)) from None
    except (CommandError,ValueError) as error:raise HTTPException(422,str(error)) from None


@router.get("/transactions/{transaction_id}/audit")
def read_transaction_audit(transaction_id:uuid.UUID,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id)
    row,text=ApprovalStore(db).audit(transaction_id,user.user_id)
    return Response(text,media_type="application/json",headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff", "ETag":f'"{row.audit_sha256}"',
        "Content-Disposition":f'attachment; filename="edit-audit-{transaction_id}.json"'})


@router.get("/transactions/{transaction_id}/post-checks")
def read_post_checks(transaction_id:uuid.UUID,user:CurrentUser,db:DbSession,limiter:RateLimiterDependency):
    rate(limiter,user.user_id)
    transaction=ApprovalStore(db).owned_transaction(transaction_id,user.user_id)
    row,text=postcheck_artifact(db,transaction)
    return Response(text,media_type="application/json",headers={"Cache-Control":"no-store","X-Content-Type-Options":"nosniff","ETag":f'"{row.result_sha256}"',
        "Content-Disposition":f'attachment; filename="edit-post-checks-{transaction_id}.json"'})
