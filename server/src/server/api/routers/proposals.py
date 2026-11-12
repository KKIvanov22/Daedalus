"""Owned draft preview inspection; approval/commit are separate capabilities."""
from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.assistant.proposal_operations import CreateProposalRequest
from server.assistant.proposal_artifacts import ArtifactTooLarge
from server.assistant.proposal_store import DismissPreviewRequest, ProposalPage, ProposalReceipt, ProposalSettings, ProposalStore
from server.domain.commands import CommandError
from server.services.pcb_service import StaleRevisionError
from server.services.rate_limit_service import RateLimitExceeded

def no_cache(response:Response):
    response.headers["Cache-Control"]="no-store"


router = APIRouter(prefix="/assistant", tags=["edit-proposals"], dependencies=[Depends(no_cache)])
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
