"""Application service for revision-bound PCB imports and validation evidence."""
from __future__ import annotations

import dataclasses
import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from server.domain.board import Board
from server.domain.validation import ValidationReport, validate_board
from server.importers.kicad import ImportReport, import_kicad_pcb
from server.models import PcbBoard, PcbBoardRevision, ValidationRun, ValidationViolation


def _json(value: Any) -> Any:
    if dataclasses.is_dataclass(value): return {field.name: _json(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, uuid.UUID): return str(value)
    if isinstance(value, enum.Enum): return value.value
    if isinstance(value, tuple | list): return [_json(item) for item in value]
    if isinstance(value, dict): return {str(key): _json(item) for key, item in value.items()}
    return value


class PcbService:
    def __init__(self, db: Session) -> None: self.db = db

    def import_kicad(self, project_id: uuid.UUID, source_name: str, payload: bytes) -> tuple[PcbBoard, PcbBoardRevision, ValidationRun]:
        board, report = import_kicad_pcb(payload, source_name=source_name)
        # Source-derived IDs preserve importer determinism for nested entities,
        # while each project import remains a distinct persisted aggregate.
        board.id = uuid.uuid4()
        persisted = PcbBoard(board_id=board.id, project_id=project_id, name=board.name, current_revision=board.revision)
        revision = PcbBoardRevision(board_id=board.id, revision=board.revision, source_format="kicad_pcb", source_filename=source_name, canonical_payload=_json(board), import_report=_json(report))
        run = self._run(revision, validate_board(board))
        self.db.add_all((persisted, revision, run)); self.db.commit(); self.db.refresh(persisted); self.db.refresh(revision); self.db.refresh(run)
        return persisted, revision, run

    def _run(self, revision: PcbBoardRevision, report: ValidationReport) -> ValidationRun:
        run = ValidationRun(board_revision=revision)
        run.violations = [ValidationViolation(ordinal=index, payload=_json(item)) for index, item in enumerate(report.violations)]
        return run

    def board_for_owner(self, board_id: uuid.UUID, owner_id: uuid.UUID) -> PcbBoard | None:
        return self.db.scalar(select(PcbBoard).where(PcbBoard.board_id == board_id, PcbBoard.project.has(owner_user_id=owner_id)))

    def revision_for_board(self, board: PcbBoard) -> PcbBoardRevision | None:
        return self.db.scalar(select(PcbBoardRevision).where(PcbBoardRevision.board_id == board.board_id, PcbBoardRevision.revision == board.current_revision))

    def run_for_owner(self, run_id: uuid.UUID, owner_id: uuid.UUID) -> ValidationRun | None:
        return self.db.scalar(select(ValidationRun).join(ValidationRun.board_revision).join(PcbBoardRevision.board).where(ValidationRun.validation_run_id == run_id, PcbBoard.project.has(owner_user_id=owner_id)).options(selectinload(ValidationRun.violations)))
