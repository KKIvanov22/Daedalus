"""Authenticated PCB import, board, and deterministic validation read APIs."""
from __future__ import annotations
import re
import uuid
from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select
from server.api.dependencies import CurrentUser, DbSession, RateLimiterDependency
from server.api.routers.projects import owned_project_or_404
from server.importers.kicad import KicadImportError, MAX_INPUT_BYTES
from server.services.pcb_service import CommitIdReuseError, PcbService, StaleRevisionError
from server.services.rate_limit_service import RateLimitExceeded
from server.core.config import settings
from server.domain.commands import CommandError
from server.domain.templates import MIN_BOARD_DIMENSION_NM, MAX_BOARD_DIMENSION_NM
from server.schemas.pcb import CommitBoardRequest, CreateBoardRequest, PreviewBoardRequest, RenameBoardRequest
from server.schemas.pcb_catalog import CreateComponentDefinitionRequest, CreateFootprintDefinitionRequest, ComponentDefinitionVersionRequest, FootprintDefinitionVersionRequest
from server.models import ValidationRun
from server.models import ProjectComponentDefinitionVersion, ProjectFootprintDefinitionVersion
from server.services.pcb_catalog_service import CatalogNotFoundError, PcbCatalogService
from server.domain.bom import build_bom
from server.domain.connectivity import connectivity_payload
from server.domain.serialization import from_payload, to_payload, CanonicalPayloadError
from server.domain.simulation import simulate_dc
from server.domain.validation import Severity, validate_board

router = APIRouter(tags=["pcb"])
_NAME = re.compile(r"^[^/\\\x00]{1,255}$")


def preview_rate_cost(operation_count: int) -> int:
    return max(1, (operation_count + 99) // 100)


def _component_version_payload(version: ProjectComponentDefinitionVersion) -> dict[str, object]:
    return {"component_definition_id": str(version.component_definition_id), "component_definition_version_id": str(version.component_definition_version_id), "name": version.definition.name, "version": version.version, "payload": version.canonical_payload, "created_at": version.created_at.isoformat()}


def _footprint_version_payload(version: ProjectFootprintDefinitionVersion) -> dict[str, object]:
    return {"footprint_definition_id": str(version.footprint_definition_id), "footprint_definition_version_id": str(version.footprint_definition_version_id), "name": version.definition.name, "version": version.version, "payload": version.canonical_payload, "created_at": version.created_at.isoformat()}

async def _bounded_body(request: Request) -> bytes:
    chunks: list[bytes] = []; size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_INPUT_BYTES: raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Import exceeds 25 MiB limit")
        chunks.append(chunk)
    return b"".join(chunks)

@router.post("/projects/{project_id}/imports", status_code=status.HTTP_201_CREATED)
async def import_kicad(project_id: uuid.UUID, request: Request, current_user: CurrentUser, db: DbSession):
    owned_project_or_404(project_id, current_user, db)
    filename = request.headers.get("X-Source-Filename", "board.kicad_pcb").strip()
    if not _NAME.fullmatch(filename) or not filename.lower().endswith(".kicad_pcb"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "X-Source-Filename must be a safe .kicad_pcb filename")
    try: board, revision, run = PcbService(db).import_kicad(project_id, filename, await _bounded_body(request))
    except KicadImportError as error: raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error
    return {"import_id": str(revision.revision_id), "board_id": str(board.board_id), "revision": revision.revision, "validation_run_id": str(run.validation_run_id), "import_report": revision.import_report}


@router.get("/projects/{project_id}/component-definitions")
def list_component_definitions(project_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    owned_project_or_404(project_id, current_user, db)
    return [_component_version_payload(item) for item in PcbCatalogService(db).component_versions(project_id)]


@router.post("/projects/{project_id}/component-definitions", status_code=status.HTTP_201_CREATED)
def create_component_definition(project_id: uuid.UUID, body: CreateComponentDefinitionRequest, current_user: CurrentUser, db: DbSession):
    owned_project_or_404(project_id, current_user, db)
    return _component_version_payload(PcbCatalogService(db).create_component(project_id, body.name, body.payload))


@router.post("/projects/{project_id}/component-definitions/{definition_id}/versions", status_code=status.HTTP_201_CREATED)
def create_component_definition_version(project_id: uuid.UUID, definition_id: uuid.UUID, body: ComponentDefinitionVersionRequest, current_user: CurrentUser, db: DbSession):
    owned_project_or_404(project_id, current_user, db)
    try:
        return _component_version_payload(PcbCatalogService(db).add_component_version(project_id, definition_id, body.payload))
    except CatalogNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error


@router.get("/projects/{project_id}/footprint-definitions")
def list_footprint_definitions(project_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    owned_project_or_404(project_id, current_user, db)
    return [_footprint_version_payload(item) for item in PcbCatalogService(db).footprint_versions(project_id)]


@router.post("/projects/{project_id}/footprint-definitions", status_code=status.HTTP_201_CREATED)
def create_footprint_definition(project_id: uuid.UUID, body: CreateFootprintDefinitionRequest, current_user: CurrentUser, db: DbSession):
    owned_project_or_404(project_id, current_user, db)
    return _footprint_version_payload(PcbCatalogService(db).create_footprint(project_id, body.name, body.payload))


@router.post("/projects/{project_id}/footprint-definitions/{definition_id}/versions", status_code=status.HTTP_201_CREATED)
def create_footprint_definition_version(project_id: uuid.UUID, definition_id: uuid.UUID, body: FootprintDefinitionVersionRequest, current_user: CurrentUser, db: DbSession):
    owned_project_or_404(project_id, current_user, db)
    try:
        return _footprint_version_payload(PcbCatalogService(db).add_footprint_version(project_id, definition_id, body.payload))
    except CatalogNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from error

@router.post("/projects/{project_id}/boards", status_code=status.HTTP_201_CREATED)
def create_board(project_id: uuid.UUID, body: CreateBoardRequest, current_user: CurrentUser, db: DbSession):
    owned_project_or_404(project_id, current_user, db)
    board, revision, run = PcbService(db).create_board(project_id, body.name, body.width_nm, body.height_nm)
    return {"board_id": str(board.board_id), "revision_id": str(revision.revision_id), "revision": revision.revision, "validation_run_id": str(run.validation_run_id), "board": revision.canonical_payload}

@router.get("/projects/{project_id}/boards")
def list_boards(project_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    owned_project_or_404(project_id, current_user, db)
    return [{"board_id": str(board.board_id), "name": board.name, "current_revision": board.current_revision, "archive_status": revision.archive_status, "created_at": board.created_at.isoformat(), "updated_at": board.updated_at.isoformat()} for board, revision in PcbService(db).board_summaries_for_project(project_id)]

@router.get("/boards/{board_id}")
def get_board(board_id: uuid.UUID, request: Request, current_user: CurrentUser, db: DbSession):
    service = PcbService(db); board = service.board_for_owner(board_id, current_user.user_id)
    revision_id = service.current_revision_id_for_board(board) if board else None
    if revision_id is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    etag = f'"{revision_id}"'
    if request.headers.get("if-none-match") == etag: return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag, "Cache-Control": "private, max-age=0, must-revalidate"})
    revision = service.revision_by_id_for_board(board, revision_id)
    if revision is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    from fastapi.responses import JSONResponse
    try: connectivity = connectivity_payload(from_payload(revision.canonical_payload))
    except CanonicalPayloadError as error: raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Stored board revision is invalid") from error
    payload = {"board_id": str(board.board_id), "project_id": str(board.project_id), "name": board.name, "archive_status": revision.archive_status, "revision_id": str(revision.revision_id), "revision": revision.revision, "board": revision.canonical_payload, "connectivity": connectivity}
    if revision.import_report:
        payload["import_report"] = revision.import_report
    return JSONResponse(payload, headers={"ETag": etag, "Cache-Control": "private, max-age=0, must-revalidate"})

@router.get("/boards/{board_id}/revisions")
def get_revisions(board_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = PcbService(db); board = service.board_for_owner(board_id, current_user.user_id)
    if board is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    return {"board_id": str(board.board_id), "current_revision": board.current_revision, "revisions": [{"revision_id": str(item.revision_id), "revision": item.revision, "parent_revision_id": str(item.parent_revision_id) if item.parent_revision_id else None, "source_format": item.source_format, "created_at": item.created_at.isoformat()} for item in service.revisions_for_board(board)]}


@router.get("/boards/{board_id}/package-library")
def package_library(board_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = PcbService(db)
    board = service.board_for_owner(board_id, current_user.user_id)
    revision = service.revision_for_board(board) if board else None
    if revision is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    from server.domain.templates import built_in_library
    definitions, footprints = built_in_library(from_payload(revision.canonical_payload).layers)
    return {"packages": [{"component_definition": to_payload(definition), "footprint_definition": to_payload(footprint)}
                         for definition, footprint in zip(definitions, footprints, strict=True) if footprint.models]}

@router.get("/boards/{board_id}/editor")
def load_editor(board_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    service = PcbService(db); board = service.board_for_owner(board_id, current_user.user_id)
    revision = service.revision_for_board(board) if board else None
    if revision is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    run = db.scalar(select(ValidationRun).where(ValidationRun.board_revision_id == revision.revision_id).order_by(ValidationRun.created_at.desc()))
    return {"board": {"board_id": str(board.board_id), "project_id": str(board.project_id), "name": board.name, "archive_status": revision.archive_status, "revision_id": str(revision.revision_id), "revision": revision.revision}, "canonical_document": revision.canonical_payload, "validation_summary": {"validation_run_id": str(run.validation_run_id) if run else None, "status": run.status if run else "unavailable", "issue_count": len(run.violations) if run else 0}, "capabilities": {"through_vias": True, "blind_vias": False, "kicad_import": True, "three_d_view": True}}


@router.patch("/boards/{board_id}")
def rename_board(board_id: uuid.UUID, body: RenameBoardRequest, current_user: CurrentUser, db: DbSession):
    service = PcbService(db); board = service.board_for_owner(board_id, current_user.user_id)
    if board is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    board = service.rename(board, body.name)
    return {"board_id": str(board.board_id), "project_id": str(board.project_id), "name": board.name, "current_revision": board.current_revision, "created_at": board.created_at.isoformat(), "updated_at": board.updated_at.isoformat()}


@router.delete("/boards/{board_id}", status_code=status.HTTP_202_ACCEPTED)
def delete_board(board_id: uuid.UUID, current_user: CurrentUser, db: DbSession) -> None:
    service = PcbService(db); board = service.board_for_owner(board_id, current_user.user_id)
    if board is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    service.delete(board)

@router.get("/boards/{board_id}/bom")
def get_bom(board_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    board = PcbService(db).board_for_owner(board_id, current_user.user_id)
    revision = PcbService(db).revision_for_board(board) if board else None
    if revision is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    try: lines = build_bom(from_payload(revision.canonical_payload))
    except CanonicalPayloadError as error: raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Stored board revision is invalid") from error
    return {"board_id": str(board.board_id), "revision": revision.revision, "lines": [{"definition_id": line.definition_id, "value": line.value, "footprint_id": line.footprint_id, "quantity": line.quantity, "references": list(line.references)} for line in lines]}

@router.post("/boards/{board_id}/commits", status_code=status.HTTP_201_CREATED)
def commit_board(board_id: uuid.UUID, body: CommitBoardRequest, current_user: CurrentUser, db: DbSession):
    service = PcbService(db); board = service.board_for_owner(board_id, current_user.user_id)
    if board is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    try:
        revision, run, connectivity = service.commit(board, body.base_revision_id, body.client_commit_id, [operation.model_dump(mode="json") for operation in body.operations])
    except StaleRevisionError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, {"reason": "stale_revision", "base_revision_id": str(body.base_revision_id), "current_revision_id": str(error.current_revision_id)}) from error
    except CommitIdReuseError as error:
        # 409 is reserved for stale revisions in the editor's recovery flow.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from error
    except (CommandError, ValueError) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error
    return {"board_id": str(board.board_id), "revision_id": str(revision.revision_id), "revision": revision.revision, "board": revision.canonical_payload, "connectivity": connectivity if connectivity is not None else connectivity_payload(from_payload(revision.canonical_payload)), "validation_run_id": str(run.validation_run_id), "issues": [item.payload for item in run.violations]}


@router.post("/boards/{board_id}/preview")
def preview_board(board_id: uuid.UUID, body: PreviewBoardRequest, response: Response, current_user: CurrentUser, db: DbSession, rate_limiter: RateLimiterDependency):
    service = PcbService(db); board = service.board_for_owner(board_id, current_user.user_id)
    if board is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    try:
        budget = rate_limiter.check(
            namespace="pcb:preview", subject=str(current_user.user_id),
            limit=settings.pcb_preview_rate_limit, window_seconds=settings.pcb_preview_rate_window_seconds,
            cost=preview_rate_cost(len(body.operations)),
        )
    except RateLimitExceeded as error:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Preview rate limit exceeded", headers={"Retry-After": str(error.retry_after_seconds)}) from error
    response.headers["X-RateLimit-Limit"] = str(settings.pcb_preview_rate_limit)
    response.headers["X-RateLimit-Remaining"] = str(budget.remaining)
    response.headers["RateLimit-Reset"] = str(budget.retry_after_seconds)
    try:
        canonical, report, connectivity = service.preview(board, body.base_revision_id, [operation.model_dump(mode="json") for operation in body.operations])
    except StaleRevisionError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, {"reason": "stale_revision", "base_revision_id": str(body.base_revision_id), "current_revision_id": str(error.current_revision_id)}) from error
    except (CommandError, ValueError) as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error
    return {"base_revision_id": str(body.base_revision_id), "board": to_payload(canonical), "connectivity": connectivity, "issues": [to_payload(item) for item in report.violations]}

@router.post("/boards/{board_id}/validate", status_code=status.HTTP_202_ACCEPTED)
def validate(board_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    board = PcbService(db).board_for_owner(board_id, current_user.user_id)
    revision = PcbService(db).revision_for_board(board) if board else None
    if revision is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    run = db.scalar(select(ValidationRun).where(ValidationRun.board_revision_id == revision.revision_id).order_by(ValidationRun.created_at.desc()))
    return {"validation_run_id": str(run.validation_run_id), "status": run.status, "revision": revision.revision}


@router.post("/boards/{board_id}/simulate/dc")
def simulate_dc_operating_point(board_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    """Run a deterministic DC operating-point solve against the saved revision."""
    service = PcbService(db); board = service.board_for_owner(board_id, current_user.user_id)
    revision = service.revision_for_board(board) if board else None
    if revision is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Board not found")
    try:
        canonical = from_payload(revision.canonical_payload)
    except CanonicalPayloadError as error:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Stored board revision is invalid") from error
    blocking = [item for item in validate_board(canonical).violations if item.severity in {Severity.ERROR, Severity.FATAL}]
    if blocking:
        return {
            "revision_id": str(revision.revision_id), "revision": revision.revision, "status": "blocked", "reference_net_id": None, "nodes": [], "branches": [],
            "diagnostics": [{"severity": "error", "code": item.message_code, "message": item.human_message, "entity_ids": [str(entity_id) for entity_id in item.entity_ids]} for item in blocking],
        }
    result = simulate_dc(canonical)
    return {
        "revision_id": str(revision.revision_id),
        "revision": revision.revision,
        "status": result.status,
        "reference_net_id": str(result.reference_net_id) if result.reference_net_id else None,
        "diagnostics": [
            {"severity": item.severity, "code": item.code, "message": item.message, "entity_ids": [str(entity_id) for entity_id in item.entity_ids]}
            for item in result.diagnostics
        ],
        "nodes": [{"net_id": str(item.net_id), "voltage_v": item.voltage_v} for item in result.nodes],
        "branches": [
            {"component_id": str(item.component_id), "reference": item.reference, "model": item.model, "positive_net_id": str(item.positive_net_id), "negative_net_id": str(item.negative_net_id), "current_a": item.current_a, "power_w": item.power_w}
            for item in result.branches
        ],
    }

@router.get("/validation-runs/{run_id}")
def get_run(run_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    run = PcbService(db).run_for_owner(run_id, current_user.user_id)
    if run is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Validation run not found")
    return {"validation_run_id": str(run.validation_run_id), "status": run.status, "violations": [item.payload for item in run.violations]}

@router.get("/validation-runs/{run_id}/violations")
def violations(run_id: uuid.UUID, current_user: CurrentUser, db: DbSession):
    run = PcbService(db).run_for_owner(run_id, current_user.user_id)
    if run is None: raise HTTPException(status.HTTP_404_NOT_FOUND, "Validation run not found")
    return [item.payload for item in run.violations]
