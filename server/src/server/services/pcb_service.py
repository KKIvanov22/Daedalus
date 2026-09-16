"""Application service for revision-bound PCB imports and validation evidence."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from server.domain.board import Board
from server.domain.commands import CommandError, apply_operations
from server.domain.serialization import CanonicalPayloadError, from_payload, to_payload
from server.domain.templates import rectangular_two_layer_board
from server.domain.validation import Severity, ValidationCategory, ValidationReport, validate_board
from server.importers.kicad import ImportReport, import_kicad_pcb
from server.models import PcbBoard, PcbBoardRevision, PcbBoardRevisionOperation, ValidationRun, ValidationViolation


class StaleRevisionError(CommandError):
    def __init__(self, current_revision_id: uuid.UUID) -> None:
        super().__init__("The board has changed since it was loaded")
        self.current_revision_id = current_revision_id

def commit_is_structurally_safe(report: ValidationReport) -> bool:
    """DRC/ERC findings are persisted reviewable evidence, not save blockers."""
    return not any(item.category in {ValidationCategory.PARSE, ValidationCategory.STRUCTURAL} and item.severity in {Severity.ERROR, Severity.FATAL} for item in report.violations)


class PcbService:
    def __init__(self, db: Session) -> None: self.db = db

    def import_kicad(self, project_id: uuid.UUID, source_name: str, payload: bytes) -> tuple[PcbBoard, PcbBoardRevision, ValidationRun]:
        board, report = import_kicad_pcb(payload, source_name=source_name)
        # Source-derived IDs preserve importer determinism for nested entities,
        # while each project import remains a distinct persisted aggregate.
        board.id = uuid.uuid4()
        persisted = PcbBoard(board_id=board.id, project_id=project_id, name=board.name, current_revision=board.revision)
        revision = PcbBoardRevision(board_id=board.id, revision=board.revision, source_format="kicad_pcb", source_filename=source_name, canonical_payload=to_payload(board), import_report=to_payload(report))
        run = self._run(revision, validate_board(board))
        self.db.add_all((persisted, revision, run)); self.db.commit(); self.db.refresh(persisted); self.db.refresh(revision); self.db.refresh(run)
        return persisted, revision, run

    def create_board(self, project_id: uuid.UUID, name: str, width_nm: int, height_nm: int) -> tuple[PcbBoard, PcbBoardRevision, ValidationRun]:
        board = rectangular_two_layer_board(name, width_nm, height_nm)
        persisted = PcbBoard(board_id=board.id, project_id=project_id, name=board.name, current_revision=1)
        revision = PcbBoardRevision(board_id=board.id, revision=1, source_format="daedalus", source_filename="native", canonical_payload=to_payload(board), import_report={})
        run = self._run(revision, validate_board(board))
        self.db.add_all((persisted, revision, run)); self.db.commit(); self.db.refresh(persisted); self.db.refresh(revision); self.db.refresh(run)
        return persisted, revision, run

    def commit(self, board: PcbBoard, base_revision_id: uuid.UUID, client_commit_id: uuid.UUID, operations: list[dict[str, Any]]) -> tuple[PcbBoardRevision, ValidationRun]:
        current = self.revision_for_board(board)
        if current is None: raise CommandError("Board has no current revision")
        if current.revision_id != base_revision_id: raise StaleRevisionError(current.revision_id)
        existing = self.db.scalar(select(PcbBoardRevision).where(PcbBoardRevision.board_id == board.board_id, PcbBoardRevision.client_commit_id == client_commit_id))
        if existing:
            run = self.db.scalar(select(ValidationRun).where(ValidationRun.board_revision_id == existing.revision_id).order_by(ValidationRun.created_at.desc()))
            if run is None: raise CommandError("Existing commit has no validation result")
            return existing, run
        canonical = from_payload(current.canonical_payload)
        next_board = apply_operations(canonical, operations)
        next_board.revision = current.revision + 1
        report = validate_board(next_board)
        if not commit_is_structurally_safe(report): raise CommandError("Commit violates canonical board structure")
        revision = PcbBoardRevision(board_id=board.board_id, revision=next_board.revision, source_format="daedalus", source_filename="native", canonical_payload=to_payload(next_board), import_report={}, parent_revision_id=current.revision_id, client_commit_id=client_commit_id)
        revision.operations = [PcbBoardRevisionOperation(operation_id=uuid.UUID(str(operation["operation_id"])), sequence=index, operation_type=str(operation["type"]), payload=operation["payload"]) for index, operation in enumerate(operations)]
        run = self._run(revision, report)
        board.current_revision = next_board.revision
        self.db.add_all((revision, run)); self.db.commit(); self.db.refresh(revision); self.db.refresh(run)
        return revision, run

    def _run(self, revision: PcbBoardRevision, report: ValidationReport) -> ValidationRun:
        run = ValidationRun(board_revision=revision)
        run.violations = [ValidationViolation(ordinal=index, payload=to_payload(item)) for index, item in enumerate(report.violations)]
        return run

    def board_for_owner(self, board_id: uuid.UUID, owner_id: uuid.UUID) -> PcbBoard | None:
        return self.db.scalar(select(PcbBoard).where(PcbBoard.board_id == board_id, PcbBoard.project.has(owner_user_id=owner_id)))

    def boards_for_project(self, project_id: uuid.UUID) -> list[PcbBoard]:
        return list(self.db.scalars(select(PcbBoard).where(PcbBoard.project_id == project_id).order_by(PcbBoard.updated_at.desc())))

    def revision_for_board(self, board: PcbBoard) -> PcbBoardRevision | None:
        return self.db.scalar(select(PcbBoardRevision).where(PcbBoardRevision.board_id == board.board_id, PcbBoardRevision.revision == board.current_revision))

    def revisions_for_board(self, board: PcbBoard) -> list[PcbBoardRevision]:
        return list(self.db.scalars(select(PcbBoardRevision).where(PcbBoardRevision.board_id == board.board_id).order_by(PcbBoardRevision.revision.desc())))

    def run_for_owner(self, run_id: uuid.UUID, owner_id: uuid.UUID) -> ValidationRun | None:
        return self.db.scalar(select(ValidationRun).join(ValidationRun.board_revision).join(PcbBoardRevision.board).where(ValidationRun.validation_run_id == run_id, PcbBoard.project.has(owner_user_id=owner_id)).options(selectinload(ValidationRun.violations)))
