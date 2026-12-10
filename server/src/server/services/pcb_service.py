"""Application service for revision-bound PCB imports and validation evidence."""
from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from server.domain.board import Board
from server.domain.commands import CommandError, MAX_COMMIT_OPERATIONS, MAX_PREVIEW_OPERATIONS, apply_operation, apply_operations
from server.domain.serialization import CanonicalPayloadError, from_payload, to_payload
from server.domain.templates import rectangular_two_layer_board
from server.domain.validation import Severity, ValidationCategory, ValidationReport, evaluate_editor_board, validate_board
from server.domain.inverse_transactions import InverseTransaction, apply_inverse
from server.importers.kicad import ImportReport, import_kicad_pcb
from server.models import PcbBoard, PcbBoardRevision, PcbBoardRevisionOperation, ValidationRun, ValidationViolation
from server.services.pcb_catalog_service import PcbCatalogService
from server.services.pcb_archive_service import PcbArchiveService
from server.services.storage_cleanup_service import StorageCleanupService
from server.domain.board import LayerKind


class StaleRevisionError(CommandError):
    def __init__(self, current_revision_id: uuid.UUID) -> None:
        super().__init__("The board has changed since it was loaded")
        self.current_revision_id = current_revision_id


class CommitIdReuseError(CommandError):
    def __init__(self) -> None:
        super().__init__("This client commit ID was already used for a different request")


def commit_request_hash(base_revision_id: uuid.UUID, operations: list[dict[str, Any]]) -> str:
    """Hash the exact ordered command batch, independent of JSON key order."""
    request = {"base_revision_id": str(base_revision_id), "operations": operations}
    encoded = json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()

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
        prefix = f"projects/{project_id}/boards/{board.id}/revisions/{board.revision}"
        revision = PcbBoardRevision(board_id=board.id, revision=board.revision, source_format="kicad_pcb", source_filename=source_name, canonical_payload=to_payload(board), import_report=to_payload(report), snapshot_object_key=f"{prefix}/board.json", source_object_key=f"{prefix}/source.kicad_pcb")
        run = self._run(revision, validate_board(board))
        self.db.add_all((persisted, revision, run)); self.db.flush(); PcbArchiveService(self.db).enqueue(revision, payload); self.db.commit(); self.db.refresh(persisted); self.db.refresh(revision); self.db.refresh(run)
        return persisted, revision, run

    def create_board(self, project_id: uuid.UUID, name: str, width_nm: int, height_nm: int) -> tuple[PcbBoard, PcbBoardRevision, ValidationRun]:
        board = rectangular_two_layer_board(name, width_nm, height_nm)
        persisted = PcbBoard(board_id=board.id, project_id=project_id, name=board.name, current_revision=1)
        prefix = f"projects/{project_id}/boards/{board.id}/revisions/1"
        revision = PcbBoardRevision(board_id=board.id, revision=1, source_format="daedalus", source_filename="native", canonical_payload=to_payload(board), import_report={}, snapshot_object_key=f"{prefix}/board.json")
        run = self._run(revision, validate_board(board))
        self.db.add_all((persisted, revision, run)); self.db.flush(); PcbArchiveService(self.db).enqueue(revision); self.db.commit(); self.db.refresh(persisted); self.db.refresh(revision); self.db.refresh(run)
        return persisted, revision, run

    def commit(self, board: PcbBoard, base_revision_id: uuid.UUID, client_commit_id: uuid.UUID, operations: list[dict[str, Any]]) -> tuple[PcbBoardRevision, ValidationRun, dict[str, object] | None]:
        """Publish an ordinary editor transaction with its validation/outbox."""
        try:
            revision, run, connectivity = self.stage_commit(board, base_revision_id, client_commit_id, operations)
            self.db.commit()
        except IntegrityError as error:
            self.db.rollback()
            constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
            if constraint in {"uq_pcb_revision_operation_id", "pcb_board_revision_operations_pkey"}:
                raise CommandError("Operation ID was already used by a saved revision") from error
            raise
        self.db.refresh(revision); self.db.refresh(run)
        return revision, run, connectivity

    def stage_commit(self, board: PcbBoard, base_revision_id: uuid.UUID, client_commit_id: uuid.UUID, operations: list[dict[str, Any]]) -> tuple[PcbBoardRevision, ValidationRun, dict[str, object] | None]:
        """Stage a checked revision in the caller's transaction; never commit.

        The caller must commit or roll back the entire transaction, including
        its own authorization/audit rows. Integrity errors propagate unchanged
        so that no approval can survive a failed board publication.
        """
        # Serialize writers before checking either the idempotency key or the
        # base revision. A stale ORM instance must not let two writers both
        # allocate the same next revision number.
        locked_board = self.db.scalar(
            select(PcbBoard)
            .where(PcbBoard.board_id == board.board_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_board is None: raise CommandError("Board no longer exists")
        current = self.revision_for_board(locked_board)
        if current is None: raise CommandError("Board has no current revision")
        request_hash = commit_request_hash(base_revision_id, operations)
        existing = self.db.scalar(select(PcbBoardRevision).where(PcbBoardRevision.board_id == board.board_id, PcbBoardRevision.client_commit_id == client_commit_id))
        if existing:
            if existing.request_hash is not None:
                if existing.request_hash != request_hash: raise CommitIdReuseError()
            else:
                # Older revisions predate request hashing. Compare the replayed
                # commands with their immutable log instead of trusting the key.
                if existing.parent_revision_id != base_revision_id: raise CommitIdReuseError()
                parent = self.db.get(PcbBoardRevision, base_revision_id)
                if parent is None or parent.board_id != locked_board.board_id: raise CommitIdReuseError()
                expected = self._materialize_catalog_operations(locked_board.project_id, from_payload(parent.canonical_payload), operations)
                recorded = sorted(existing.operations, key=lambda item: item.sequence)
                if len(expected) != len(recorded) or any(
                    str(operation["operation_id"]) != str(item.operation_id)
                    or operation["type"] != item.operation_type
                    or operation["payload"] != item.payload
                    for operation, item in zip(expected, recorded)
                ): raise CommitIdReuseError()
            run = self.db.scalar(select(ValidationRun).where(ValidationRun.board_revision_id == existing.revision_id).order_by(ValidationRun.created_at.desc()))
            if run is None: raise CommandError("Existing commit has no validation result")
            return existing, run, None
        if current.revision_id != base_revision_id: raise StaleRevisionError(current.revision_id)
        canonical = from_payload(current.canonical_payload)
        materialized_operations = self._materialize_catalog_operations(locked_board.project_id, canonical, operations)
        next_board = apply_operations(canonical, materialized_operations)
        operation_ids = tuple(uuid.UUID(str(operation["operation_id"])) for operation in materialized_operations)
        reused_operation = self.db.scalar(
            select(PcbBoardRevisionOperation.operation_id)
            .where(PcbBoardRevisionOperation.operation_id.in_(operation_ids))
            .limit(1)
        )
        if reused_operation is not None:
            raise CommandError("Operation ID was already used by a saved revision")
        next_board.revision = current.revision + 1
        return self._stage_revision(locked_board,current,next_board,client_commit_id,request_hash,materialized_operations)

    def stage_inverse_commit(self, board: PcbBoard, base_revision_id: uuid.UUID, client_commit_id: uuid.UUID,
                             operation_id: uuid.UUID, journal: InverseTransaction) -> tuple[PcbBoardRevision, ValidationRun, dict[str, object] | None]:
        """Stage an internal inverse in the caller's authorization/audit UoW.

        This is not exposed by the ordinary commit endpoint or model registry.
        Callers must authenticate scope, bind the protected journal digest and
        serialize their once-only authorization before invoking this primitive.
        """
        journal = InverseTransaction.model_validate(journal.model_dump(mode="python",warnings=False))
        operation_id = uuid.UUID(str(operation_id))
        operation = {"operation_id":str(operation_id), "operation_version":1, "type":"apply_inverse", "payload":journal.model_dump(mode="json")}
        request_hash = commit_request_hash(base_revision_id,[operation])
        locked_board = self.db.scalar(select(PcbBoard).where(PcbBoard.board_id == board.board_id).with_for_update().execution_options(populate_existing=True))
        if locked_board is None: raise CommandError("Board no longer exists")
        current = self.revision_for_board(locked_board)
        if current is None: raise CommandError("Board has no current revision")
        existing = self.db.scalar(select(PcbBoardRevision).where(PcbBoardRevision.board_id == board.board_id,PcbBoardRevision.client_commit_id == client_commit_id))
        if existing is not None:
            if existing.request_hash != request_hash: raise CommitIdReuseError()
            run = self.db.scalar(select(ValidationRun).where(ValidationRun.board_revision_id == existing.revision_id).order_by(ValidationRun.created_at.desc()))
            if run is None: raise CommandError("Existing commit has no validation result")
            return existing,run,None
        if current.revision_id != base_revision_id: raise StaleRevisionError(current.revision_id)
        next_board = apply_inverse(from_payload(current.canonical_payload),journal)
        if self.db.scalar(select(PcbBoardRevisionOperation.operation_id).where(PcbBoardRevisionOperation.operation_id == operation_id).limit(1)) is not None:
            raise CommandError("Operation ID was already used by a saved revision")
        return self._stage_revision(locked_board,current,next_board,client_commit_id,request_hash,[operation])

    def _stage_revision(self, locked_board: PcbBoard, current: PcbBoardRevision, next_board: Board, client_commit_id: uuid.UUID,
                        request_hash: str, materialized_operations: list[dict[str,Any]]) -> tuple[PcbBoardRevision,ValidationRun,dict[str,object]]:
        """Shared persistence boundary for canonical forward and inverse edits."""
        if next_board.revision != current.revision+1 or str(next_board.id) != str(current.canonical_payload["id"]):
            raise CommandError("Staged board identity/revision is invalid")
        report, connectivity = evaluate_editor_board(next_board)
        if not commit_is_structurally_safe(report): raise CommandError("Commit violates canonical board structure")
        # Import provenance is revision-bound evidence. Keep it with descendants
        # so a user can still inspect fidelity limitations after editing an import.
        prefix = f"projects/{locked_board.project_id}/boards/{locked_board.board_id}/revisions/{next_board.revision}"
        revision = PcbBoardRevision(board_id=locked_board.board_id, revision=next_board.revision, source_format=current.source_format, source_filename=current.source_filename, canonical_payload=to_payload(next_board), import_report=current.import_report, parent_revision_id=current.revision_id, client_commit_id=client_commit_id, request_hash=request_hash, snapshot_object_key=f"{prefix}/board.json")
        revision.operations = [PcbBoardRevisionOperation(operation_id=uuid.UUID(str(operation["operation_id"])), sequence=index, operation_type=str(operation["type"]), payload=operation["payload"]) for index, operation in enumerate(materialized_operations)]
        run = self._run(revision, report)
        locked_board.current_revision = next_board.revision
        self.db.add_all((revision, run)); self.db.flush()
        PcbArchiveService(self.db).enqueue(revision); self.db.flush()
        return revision, run, connectivity

    def prepare_operations(self, board: PcbBoard, base_revision_id: uuid.UUID, operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Detach a batch and freeze generated identities before its preview.

        Catalog references retain owned immutable version IDs. Only the
        temporary planning copy is materialized, using the same resolver and
        command engine as preview/commit. A stored prepared batch can then be
        previewed repeatedly without regenerating placement terminal IDs.
        """
        if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_COMMIT_OPERATIONS:
            raise CommandError(f"Batch must contain 1-{MAX_COMMIT_OPERATIONS} operations")
        try:
            prepared = json.loads(json.dumps(operations, allow_nan=False))
        except (TypeError, ValueError) as error:
            raise CommandError("Operations must contain finite JSON values") from error
        if any(not isinstance(operation, dict) for operation in prepared):
            raise CommandError("Operations must be objects")
        current = self.revision_for_board(board)
        if current is None: raise CommandError("Board has no current revision")
        if current.revision_id != base_revision_id: raise StaleRevisionError(current.revision_id)
        canonical = from_payload(current.canonical_payload)
        materialized = self._materialize_catalog_operations(board.project_id, canonical, prepared)
        for original, operation in zip(prepared, materialized, strict=True):
            if operation.get("type") == "place_component" and isinstance(operation.get("payload"), dict) and operation["payload"].get("terminal_ids") is None:
                footprint = next((item for item in canonical.footprint_definitions if str(item.id) == str(operation["payload"].get("footprint_id"))), None)
                if footprint is None: raise CommandError("Footprint definition not found")
                ids = {str(pad.id): str(uuid.uuid4()) for pad in footprint.pads if pad.copper_layer_ids}
                original["payload"]["terminal_ids"] = ids
                operation["payload"]["terminal_ids"] = ids
            canonical = apply_operation(canonical, operation)
        # Enforce batch IDs and duplicate bounds through the canonical engine,
        # after all generated identities have been frozen in the detached copy.
        apply_operations(from_payload(current.canonical_payload), materialized)
        return prepared

    def preview(self, board: PcbBoard, base_revision_id: uuid.UUID, operations: list[dict[str, Any]]) -> tuple[Board, ValidationReport, dict[str, object]]:
        current = self.revision_for_board(board)
        if current is None: raise CommandError("Board has no current revision")
        if current.revision_id != base_revision_id: raise StaleRevisionError(current.revision_id)
        canonical = from_payload(current.canonical_payload)
        if operations:
            materialized = self._materialize_catalog_operations(board.project_id, canonical, operations)
            canonical = apply_operations(canonical, materialized, max_operations=MAX_PREVIEW_OPERATIONS)
            canonical.revision = current.revision
        report, connectivity = evaluate_editor_board(canonical)
        return canonical, report, connectivity

    def _run(self, revision: PcbBoardRevision, report: ValidationReport) -> ValidationRun:
        run = ValidationRun(board_revision=revision)
        run.violations = [ValidationViolation(ordinal=index, payload=to_payload(item)) for index, item in enumerate(report.violations)]
        return run

    def _materialize_catalog_operations(self, project_id: uuid.UUID, board: Board, operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Replace catalog-version references with self-contained immutable command input."""
        catalog = PcbCatalogService(self.db); copper = sorted((layer for layer in board.layers if layer.enabled and layer.kind in {LayerKind.COPPER_SIGNAL, LayerKind.COPPER_PLANE}), key=lambda layer: layer.order)
        if len(copper) < 2:
            raise CommandError("Board has no top and bottom copper layers")
        layer_ids = {"top": str(copper[0].id), "bottom": str(copper[-1].id)}; result: list[dict[str, Any]] = []
        for operation in operations:
            if operation.get("type") != "add_catalog_library_entry":
                result.append(operation); continue
            payload = operation.get("payload")
            if not isinstance(payload, dict) or set(payload) != {"component_definition_version_id", "footprint_definition_version_id"}:
                raise CommandError("Catalog entry requires exactly two version IDs")
            try:
                component = catalog.component_version(project_id, uuid.UUID(str(payload["component_definition_version_id"])))
                footprint = catalog.footprint_version(project_id, uuid.UUID(str(payload["footprint_definition_version_id"])))
            except (ValueError, TypeError, AttributeError) as error:
                raise CommandError("Catalog version ID must be a UUID") from error
            component_payload = {"id": str(component.component_definition_version_id), **component.canonical_payload, "pins": [{"id": item["pin_id"], "number": item["number"], "name": item.get("name", ""), "electrical_type": item.get("electrical_type", "unspecified"), "required": item.get("required", False), "pad_number": item.get("pad_number")} for item in component.canonical_payload["pins"]]}
            pads = [{"id": item["pad_id"], "number": item["number"], "local_position": {"x": item["x_nm"], "y": item["y_nm"]}, "size_x_nm": item["size_x_nm"], "size_y_nm": item["size_y_nm"], "copper_layer_ids": [layer_ids[side] for side in item["copper_sides"]], "drill_nm": item.get("drill_nm"), **{key: item[key] for key in ("terminal_number", "shape", "rotation_degrees", "plated", "mask_expansion_nm", "paste_enabled", "roundrect_ratio", "custom_outline") if key in item}} for item in footprint.canonical_payload["pads"]]
            footprint_payload = {**{key: value for key, value in footprint.canonical_payload.items() if key != "pads"}, "id": str(footprint.footprint_definition_version_id), "pads": pads}
            result.append({**operation, "payload": {"component_definition": component_payload, "footprint_definition": footprint_payload}})
        return result

    def board_for_owner(self, board_id: uuid.UUID, owner_id: uuid.UUID) -> PcbBoard | None:
        return self.db.scalar(select(PcbBoard).where(PcbBoard.board_id == board_id, PcbBoard.project.has(owner_user_id=owner_id)))

    def boards_for_project(self, project_id: uuid.UUID) -> list[PcbBoard]:
        return list(self.db.scalars(select(PcbBoard).where(PcbBoard.project_id == project_id).order_by(PcbBoard.updated_at.desc())))

    def board_summaries_for_project(self, project_id: uuid.UUID) -> list[tuple[PcbBoard, PcbBoardRevision]]:
        return list(self.db.execute(
            select(PcbBoard, PcbBoardRevision)
            .join(PcbBoardRevision, (PcbBoardRevision.board_id == PcbBoard.board_id) & (PcbBoardRevision.revision == PcbBoard.current_revision))
            .where(PcbBoard.project_id == project_id)
            .order_by(PcbBoard.updated_at.desc())
        ).all())

    def rename(self, board: PcbBoard, name: str) -> PcbBoard:
        board.name = name.strip()
        self.db.commit()
        self.db.refresh(board)
        return board

    def delete(self, board: PcbBoard) -> None:
        StorageCleanupService(self.db).enqueue_prefix(prefix=f"projects/{board.project_id}/boards/{board.board_id}/")
        # Delete the aggregate in one statement. ORM child-by-child deletion
        # orders immutable revisions by UUID and can delete a parent before its
        # descendants, violating the history FK and loading every snapshot.
        self.db.execute(delete(PcbBoard).where(PcbBoard.board_id == board.board_id))
        self.db.commit()

    def revision_for_board(self, board: PcbBoard) -> PcbBoardRevision | None:
        return self.db.scalar(select(PcbBoardRevision).where(PcbBoardRevision.board_id == board.board_id, PcbBoardRevision.revision == board.current_revision))

    def current_revision_id_for_board(self, board: PcbBoard) -> uuid.UUID | None:
        return self.db.scalar(select(PcbBoardRevision.revision_id).where(
            PcbBoardRevision.board_id == board.board_id,
            PcbBoardRevision.revision == board.current_revision,
        ))

    def current_revision_metadata_for_board(self, board: PcbBoard) -> tuple[uuid.UUID, int] | None:
        row = self.db.execute(select(PcbBoardRevision.revision_id, PcbBoardRevision.revision).where(
            PcbBoardRevision.board_id == board.board_id,
            PcbBoardRevision.revision == board.current_revision,
        )).one_or_none()
        return (row.revision_id, row.revision) if row is not None else None

    def revision_by_id_for_board(self, board: PcbBoard, revision_id: uuid.UUID) -> PcbBoardRevision | None:
        return self.db.scalar(select(PcbBoardRevision).where(
            PcbBoardRevision.board_id == board.board_id,
            PcbBoardRevision.revision_id == revision_id,
        ))

    def revisions_for_board(self, board: PcbBoard) -> list[PcbBoardRevision]:
        return list(self.db.scalars(select(PcbBoardRevision).where(PcbBoardRevision.board_id == board.board_id).order_by(PcbBoardRevision.revision.desc())))

    def run_for_owner(self, run_id: uuid.UUID, owner_id: uuid.UUID) -> ValidationRun | None:
        return self.db.scalar(select(ValidationRun).join(ValidationRun.board_revision).join(PcbBoardRevision.board).where(ValidationRun.validation_run_id == run_id, PcbBoard.project.has(owner_user_id=owner_id)).options(selectinload(ValidationRun.violations)))
