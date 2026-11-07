"""Owned append-only reviews, transactionally bound sources and bounded history."""
from datetime import timezone
import hashlib
import uuid

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from server.models import ComponentCatalogDailyUsage, ComponentCatalogPart, ComponentSpecRevision, ComponentSpecSource, DatasheetJob, DatasheetParseJob, Project
from .catalog_config import CatalogSettings, MAX_RECORD_BYTES, WITHDRAWAL_RESERVED_BYTES
from .document_store import DocumentStore, digest
from .spec_binding import bind_review, SpecBindingError
from .spec_models import PartIdentity, SpecRevision
from .spec_source_resolver import SqlSpecSourceResolver


def part_payload(part):
    return {"part_id": str(part.part_id), "project_id": str(part.project_id), "identity": {"manufacturer": part.manufacturer, "mpn": part.mpn, "package": part.package}, "identity_sha256": part.identity_sha256,
        "head_revision_id": str(part.head_revision_id), "head_sha256": part.head_sha256, "state": part.state, "version": part.version, "review_count": part.review_count,
        "stored_bytes": part.stored_bytes, "withdrawal_reserved_bytes": part.withdrawal_reserved_bytes, "created_at": part.created_at.isoformat(), "updated_at": part.updated_at.isoformat()}


def revision_payload(row):
    return {"revision_id": str(row.revision_id), "part_id": str(row.part_id), "project_id": str(row.project_id), "reviewed_by_user_id": str(row.reviewed_by_user_id), "version": row.version,
        "previous_revision_id": str(row.previous_revision_id) if row.previous_revision_id else None, "previous_sha256": row.previous_sha256, "state": row.state,
        "record_sha256": row.record_sha256, "record_bytes": row.record_bytes, "created_at": row.created_at.isoformat()}


class CatalogStore:
    def __init__(self, db, config=None):
        self.db, self.config = db, config or CatalogSettings.from_environment()
        self.documents = DocumentStore(db)

    def owned(self, part_id, user_id, *, lock=False):
        query = select(ComponentCatalogPart).join(Project, Project.project_id == ComponentCatalogPart.project_id).where(ComponentCatalogPart.part_id == part_id, ComponentCatalogPart.owner_user_id == user_id, Project.owner_user_id == user_id)
        if lock:
            query = query.with_for_update(of=ComponentCatalogPart)
        part = self.db.scalar(query.execution_options(populate_existing=True))
        if part is None:
            raise HTTPException(404, "Catalog part not found")
        return part

    def revision(self, part_id, revision_id, user_id):
        part = self.owned(part_id, user_id)
        row = self.db.scalar(select(ComponentSpecRevision).where(ComponentSpecRevision.part_id == part_id, ComponentSpecRevision.revision_id == revision_id, ComponentSpecRevision.project_id == part.project_id, ComponentSpecRevision.owner_user_id == user_id))
        if row is None:
            raise HTTPException(404, "Specification revision not found for this part")
        return part, row

    def response(self, part, row):
        return {"part": part_payload(part), "revision": revision_payload(row), "is_current": part.head_revision_id == row.revision_id}

    def record(self, part_id, revision_id, user_id):
        part, row = self.revision(part_id, revision_id, user_id)
        raw = row.record_json.encode("utf-8")
        try:
            if len(raw) != row.record_bytes or len(raw) > MAX_RECORD_BYTES or hashlib.sha256(raw).hexdigest() != row.record_sha256:
                raise ValueError("record integrity")
            record = SpecRevision.model_validate_json(raw)
            identity = PartIdentity(manufacturer=part.manufacturer, mpn=part.mpn, package=part.package)
            if identity.digest() != part.identity_sha256 or record.identity != identity or record.revision_id != row.revision_id or record.part_id != part.part_id or record.project_id != part.project_id or record.reviewed_by_user_id != row.reviewed_by_user_id or record.version != row.version or record.state != row.state or record.previous_revision_id != row.previous_revision_id or record.previous_sha256 != row.previous_sha256 or record.created_at != row.created_at:
                raise ValueError("record binding")
        except (ValueError, ValidationError):
            raise HTTPException(500, "Saved specification record failed integrity checks") from None
        return raw, record, self.response(part, row)

    def _parents(self, project_id, user_id):
        if not self.documents._parents(user_id, project_id):
            raise HTTPException(404, "Project not found")
        if self.db.scalar(select(Project.project_id).where(Project.project_id == project_id, Project.owner_user_id == user_id)) is None:
            raise HTTPException(404, "Project not found")

    def _existing(self, project_id, user_id, client_id, request_hash):
        row = self.db.scalar(select(ComponentSpecRevision).where(ComponentSpecRevision.owner_user_id == user_id, ComponentSpecRevision.client_request_id == client_id))
        if row is None:
            return None
        if row.project_id != project_id or row.request_hash != request_hash:
            raise HTTPException(409, "Request ID was used for different catalog input")
        part = self.owned(row.part_id, user_id)
        return self.response(part, row)

    def _stats(self, scope, identifier):
        predicate = ComponentCatalogPart.owner_user_id == identifier if scope == "user" else ComponentCatalogPart.project_id == identifier
        return self.db.execute(select(func.count(), func.coalesce(func.sum(ComponentCatalogPart.stored_bytes+ComponentCatalogPart.withdrawal_reserved_bytes), 0)).where(predicate)).one()

    def _capacity(self, user_id, project_id, *, new_part=False, added_bytes=0):
        for scope, identifier, parts, storage in [("user", user_id, self.config.user_parts, self.config.user_storage_bytes), ("project", project_id, self.config.project_parts, self.config.project_storage_bytes)]:
            count, used = self._stats(scope, identifier)
            if (new_part and count >= parts) or used+added_bytes > storage:
                raise HTTPException(429, {"code": "catalog_capacity_exceeded", "scope": scope}, headers={"Retry-After": "60"})

    def _daily(self, user_id, project_id, timestamp):
        counters = []
        for scope, identifier, cap in [("user", user_id, self.config.user_daily_reviews), ("project", project_id, self.config.project_daily_reviews)]:
            day = timestamp.astimezone(timezone.utc).date()
            self.db.execute(insert(ComponentCatalogDailyUsage).values(scope=scope, scope_id=identifier, day=day, reviews=0).on_conflict_do_nothing())
            counter = self.db.scalar(select(ComponentCatalogDailyUsage).where(ComponentCatalogDailyUsage.scope == scope, ComponentCatalogDailyUsage.scope_id == identifier, ComponentCatalogDailyUsage.day == day).with_for_update())
            if counter.reviews >= cap:
                raise HTTPException(429, {"code": "catalog_daily_review_limit", "scope": scope}, headers={"Retry-After": "3600"})
            counters.append(counter)
        for counter in counters:
            counter.reviews += 1

    def _lock_sources(self, sources, user_id, project_id):
        # No foreign row is locked based solely on a client-supplied UUID.
        checker = SqlSpecSourceResolver(self.db, user_id, project_id)
        for source in sources:
            checker.resolve(source)
        list(self.db.scalars(select(DatasheetJob).where(DatasheetJob.document_id.in_([source.document_id for source in sources])).order_by(DatasheetJob.document_id).with_for_update().execution_options(populate_existing=True)))
        list(self.db.scalars(select(DatasheetParseJob).where(DatasheetParseJob.parse_id.in_([source.parse_id for source in sources])).order_by(DatasheetParseJob.parse_id).with_for_update().execution_options(populate_existing=True)))

    def review(self, board_id, user_id, body):
        project = self.documents.board_project(board_id, user_id)
        self._parents(project.project_id, user_id)
        project = self.documents.board_project(board_id, user_id)
        request_hash = digest({"operation": "catalog_review", "project_id": str(project.project_id), **body.model_dump(mode="json")})
        existing = self._existing(project.project_id, user_id, body.client_request_id, request_hash)
        if existing is not None:
            return existing
        identity = body.content.identity
        part = self.db.scalar(select(ComponentCatalogPart).where(ComponentCatalogPart.project_id == project.project_id, ComponentCatalogPart.identity_sha256 == identity.digest()).with_for_update().execution_options(populate_existing=True))
        if part is None:
            if body.expected_revision_id is not None:
                raise HTTPException(409, "Expected specification revision is not current")
            self._capacity(user_id, project.project_id, new_part=True)
            part = ComponentCatalogPart(project_id=project.project_id, owner_user_id=user_id, identity_sha256=identity.digest(), **identity.model_dump())
            self.db.add(part); self.db.flush()
        else:
            self.owned(part.part_id, user_id)
            if (part.manufacturer, part.mpn, part.package) != (identity.manufacturer, identity.mpn, identity.package):
                raise HTTPException(409, "Catalog identity digest conflict")
            if part.head_revision_id != body.expected_revision_id:
                raise HTTPException(409, "Expected specification revision is not current")
        if part.review_count >= self.config.part_reviews:
            raise HTTPException(429, {"code": "catalog_part_review_limit"}, headers={"Retry-After": "3600"})
        try:
            self._lock_sources(body.content.sources, user_id, project.project_id)
            review = bind_review(body.content, SqlSpecSourceResolver(self.db, user_id, project.project_id))
        except SpecBindingError as error:
            raise HTTPException(409, {"code": error.code}) from None
        return self._publish(part, user_id, body.client_request_id, request_hash, review=review)

    def withdraw(self, part_id, user_id, body):
        part = self.owned(part_id, user_id)
        self._parents(part.project_id, user_id)
        part = self.owned(part_id, user_id, lock=True)
        request_hash = digest({"operation": "catalog_withdraw", "project_id": str(part.project_id), "part_id": str(part_id), **body.model_dump(mode="json")})
        existing = self._existing(part.project_id, user_id, body.client_request_id, request_hash)
        if existing is not None:
            return existing
        if part.head_revision_id != body.expected_revision_id:
            raise HTTPException(409, "Expected specification revision is not current")
        if part.state != "reviewed":
            raise HTTPException(409, "Catalog part is already withdrawn")
        return self._publish(part, user_id, body.client_request_id, request_hash, reason=body.reason)

    def _publish(self, part, user_id, client_id, request_hash, *, review=None, reason=None):
        timestamp = self.db.scalar(select(func.clock_timestamp())).astimezone(timezone.utc)
        identity = PartIdentity(manufacturer=part.manufacturer, mpn=part.mpn, package=part.package)
        record = SpecRevision(**{"schema": "component_spec/1", "revision_id": uuid.uuid4(), "part_id": part.part_id, "project_id": part.project_id, "reviewed_by_user_id": user_id, "created_at": timestamp,
            "version": part.version+1, "previous_revision_id": part.head_revision_id, "previous_sha256": part.head_sha256, "identity": identity, "state": "reviewed" if review else "withdrawn", "review": review, "withdrawal_reason": reason})
        raw = record.model_dump_json(by_alias=True).encode()
        if len(raw) > MAX_RECORD_BYTES:
            raise HTTPException(413, "Specification record exceeds its hard byte budget")
        if review is not None:
            if len(raw) > self.config.record_bytes:
                raise HTTPException(413, "Specification record exceeds the configured byte budget")
            self._capacity(user_id, part.project_id, added_bytes=len(raw)+WITHDRAWAL_RESERVED_BYTES-part.withdrawal_reserved_bytes)
            self._daily(user_id, part.project_id, timestamp)
        elif len(raw) > part.withdrawal_reserved_bytes:
            raise HTTPException(500, "Saved withdrawal reservation is insufficient")
        row = ComponentSpecRevision(revision_id=record.revision_id, part_id=part.part_id, project_id=part.project_id, owner_user_id=user_id, reviewed_by_user_id=user_id, client_request_id=client_id, request_hash=request_hash,
            version=record.version, previous_revision_id=record.previous_revision_id, previous_sha256=record.previous_sha256, state=record.state, record_json=raw.decode(), record_sha256=hashlib.sha256(raw).hexdigest(), record_bytes=len(raw), created_at=timestamp)
        self.db.add(row); self.db.flush()
        if review is not None:
            self.db.add_all([ComponentSpecSource(revision_id=row.revision_id, document_id=source.document_id, parse_id=source.parse_id) for source in review.sources])
            self.db.flush()
        self.db.refresh(part)
        response = self.response(part, row)
        self.db.commit()
        return response
