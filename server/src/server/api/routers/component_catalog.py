"""Owned human review commands and immutable specification history/artifacts."""
from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import select, tuple_

from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.assistant.catalog_config import CatalogSettings
from server.assistant.catalog_store import CatalogStore, part_payload, revision_payload
from server.assistant.catalog_review_check import ReviewCheckRequest, ReviewCheckResult, check_review, review_options
from server.assistant.catalog_lookup import SpecLookupRequest, SpecLookupResult, lookup_specs, ExactPartText, exact_catalog_text
from server.assistant.catalog_search import CatalogSearchRequest, CatalogSearchResult, search_catalog
from server.assistant.catalog_compare import CatalogComparisonRequest, CatalogComparisonResult, compare_specs
from server.assistant.catalog_optimization import OptimizationRequest, OptimizationResult, optimize_specs
from server.assistant.catalog_submissions import SubmissionInput, SubmissionReceipt, SubmissionStore, SubmissionDetail, SubmissionPage, SubmissionDismissed, CommandResult
from server.core.config import settings
from server.assistant.spec_models import CreateSpecReview, WithdrawSpecReview
from server.models import ComponentCatalogPart, ComponentSpecRevision
from server.services.rate_limit_service import RateLimitExceeded

router = APIRouter(prefix="/assistant", tags=["component-catalog"])
config = CatalogSettings.from_environment()


def rate(limiter, user_id, *, write=False):
    try:
        limiter.check(namespace="component-catalog:write" if write else "component-catalog:read", subject=str(user_id), limit=config.write_rate_limit if write else config.read_rate_limit, window_seconds=60)
    except RateLimitExceeded as error:
        raise HTTPException(429, "Catalog request limit exceeded", headers={"Retry-After": str(error.retry_after_seconds)}) from None


@router.post("/boards/{board_id}/catalog/reviews", status_code=201)
def create_review(board_id: uuid.UUID, body: CreateSpecReview, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id, write=True)
    return CatalogStore(db, config).review(board_id, user.user_id, body)


@router.post("/boards/{board_id}/catalog/submissions", status_code=201, response_model=SubmissionDetail)
def prepare_submission(board_id: uuid.UUID, body: SubmissionInput, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    return SubmissionStore(db).prepare(board_id,user.user_id,body)


@router.get("/boards/{board_id}/catalog/submissions", response_model=SubmissionPage)
def list_submissions(board_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, before: uuid.UUID | None = None):
    rate(limiter,user.user_id)
    return SubmissionStore(db).page(board_id,user.user_id,before)


@router.get("/boards/{board_id}/catalog/submissions/{request_id}", response_model=SubmissionDetail)
def read_submission(board_id: uuid.UUID, request_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter,user.user_id)
    store=SubmissionStore(db)
    return store.payload(store.owned(board_id,user.user_id,request_id),True)


@router.post("/boards/{board_id}/catalog/submissions/{request_id}/execute", response_model=CommandResult)
def execute_submission(board_id: uuid.UUID, request_id: uuid.UUID, body: SubmissionReceipt, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    return SubmissionStore(db).execute(board_id,user.user_id,request_id,body)


@router.post("/boards/{board_id}/catalog/submissions/{request_id}/dismiss", response_model=SubmissionDismissed)
def dismiss_submission(board_id: uuid.UUID, request_id: uuid.UUID, body: SubmissionReceipt, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter,user.user_id,write=True)
    return SubmissionStore(db).dismiss(board_id,user.user_id,request_id,body)


@router.get("/boards/{board_id}/catalog/review-options")
def get_review_options(board_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    project = CatalogStore(db, config).documents.board_project(board_id, user.user_id)
    return review_options(project.project_id)


@router.post("/boards/{board_id}/catalog/reviews/check", response_model=ReviewCheckResult)
def check_review_draft(board_id: uuid.UUID, body: ReviewCheckRequest, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    return check_review(CatalogStore(db, config), board_id, user.user_id, body)


@router.get("/boards/{board_id}/catalog")
def list_parts(board_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, before: uuid.UUID | None = None, state: Literal["reviewed", "withdrawn"] | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 20, mpn: ExactPartText | None = None):
    rate(limiter, user.user_id)
    store = CatalogStore(db, config)
    project = store.documents.board_project(board_id, user.user_id)
    query = select(ComponentCatalogPart).where(ComponentCatalogPart.project_id == project.project_id, ComponentCatalogPart.owner_user_id == user.user_id, ComponentCatalogPart.version > 0)
    if mpn is not None:
        query = query.where(exact_catalog_text(ComponentCatalogPart.mpn,mpn))
    if before:
        # Cursor binding resolves against the same owned project independent
        # of a caller's state filter; UUIDs never escape their project scope.
        pivot = db.scalar(query.where(ComponentCatalogPart.part_id == before))
        if pivot is None:
            raise HTTPException(404, "Catalog cursor not found for this project")
        query = query.where(tuple_(ComponentCatalogPart.created_at, ComponentCatalogPart.part_id) < (pivot.created_at, pivot.part_id))
    if state is not None:
        query = query.where(ComponentCatalogPart.state == state)
    rows = list(db.scalars(query.order_by(ComponentCatalogPart.created_at.desc(), ComponentCatalogPart.part_id.desc()).limit(limit+1)))
    return {"parts": [part_payload(part) for part in rows[:limit]], "next_cursor": str(rows[limit-1].part_id) if len(rows) > limit else None, "limits": config.model_dump()}


@router.post("/boards/{board_id}/catalog/lookup", response_model=SpecLookupResult)
def lookup_catalog(board_id: uuid.UUID, body: SpecLookupRequest, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    return lookup_specs(CatalogStore(db, config), board_id, user.user_id, body)


@router.post("/boards/{board_id}/catalog/search", response_model=CatalogSearchResult)
def search_catalog_parts(board_id: uuid.UUID, body: CatalogSearchRequest, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    return search_catalog(CatalogStore(db, config), board_id, user.user_id, body, settings.jwt_secret_key)


@router.post("/boards/{board_id}/catalog/compare", response_model=CatalogComparisonResult)
def compare_catalog(board_id: uuid.UUID, body: CatalogComparisonRequest, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter,user.user_id)
    return compare_specs(CatalogStore(db,config),board_id,user.user_id,body)


@router.post("/boards/{board_id}/catalog/optimize", response_model=OptimizationResult)
def optimize_catalog(board_id: uuid.UUID, body: OptimizationRequest, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter,user.user_id)
    return optimize_specs(CatalogStore(db,config),board_id,user.user_id,body)


@router.get("/catalog/parts/{part_id}")
def get_part(part_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    return part_payload(CatalogStore(db, config).owned(part_id, user.user_id))


@router.post("/catalog/parts/{part_id}/withdraw", status_code=201)
def withdraw_part(part_id: uuid.UUID, body: WithdrawSpecReview, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id, write=True)
    return CatalogStore(db, config).withdraw(part_id, user.user_id, body)


@router.get("/catalog/parts/{part_id}/revisions")
def list_revisions(part_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency, before: uuid.UUID | None = None, limit: Annotated[int, Query(ge=1, le=50)] = 20):
    rate(limiter, user.user_id)
    store = CatalogStore(db, config)
    part = store.owned(part_id, user.user_id)
    query = select(ComponentSpecRevision).where(ComponentSpecRevision.part_id == part_id)
    if before:
        pivot = db.scalar(query.where(ComponentSpecRevision.revision_id == before))
        if pivot is None:
            raise HTTPException(404, "Revision cursor not found for this part")
        query = query.where(ComponentSpecRevision.version < pivot.version)
    rows = list(db.scalars(query.order_by(ComponentSpecRevision.version.desc()).limit(limit+1)))
    return {"revisions": [revision_payload(row) for row in rows[:limit]], "next_cursor": str(rows[limit-1].revision_id) if len(rows) > limit else None, "part": part_payload(part)}


@router.get("/catalog/parts/{part_id}/revisions/{revision_id}")
def get_revision(part_id: uuid.UUID, revision_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    store = CatalogStore(db, config)
    return store.response(*store.revision(part_id, revision_id, user.user_id))


@router.get("/catalog/parts/{part_id}/revisions/{revision_id}/artifact")
def get_revision_artifact(part_id: uuid.UUID, revision_id: uuid.UUID, user: CurrentUser, db: DbSession, limiter: RateLimiterDependency):
    rate(limiter, user.user_id)
    raw, _record, metadata = CatalogStore(db, config).record(part_id, revision_id, user.user_id)
    sha = metadata["revision"]["record_sha256"]
    return Response(raw, media_type="application/json", headers={"ETag": '"'+sha+'"', "Content-Disposition": f'attachment; filename="component-spec-{revision_id}.json"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
