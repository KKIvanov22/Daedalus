"""Database models owned by the API."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from server.database import Base


class User(Base):
    __tablename__ = "users"

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(Text, unique=True, nullable=False, index=True)
    username: Mapped[str] = mapped_column(Text, unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)

    projects: Mapped[list["Project"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )


class UserPreferences(Base):
    __tablename__ = "user_preferences"
    __table_args__ = (
        CheckConstraint("theme IS NULL OR theme IN ('light', 'dark')", name="ck_user_preferences_theme"),
        CheckConstraint("save_mode IN ('auto', 'manual')", name="ck_user_preferences_save_mode"),
        CheckConstraint("grid_nm BETWEEN 1000 AND 10000000", name="ck_user_preferences_grid_nm"),
        CheckConstraint("route_angle IN ('45', '90')", name="ck_user_preferences_route_angle"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True)
    theme: Mapped[str | None] = mapped_column(String(8), nullable=True)
    save_mode: Mapped[str] = mapped_column(String(8), nullable=False, server_default="auto")
    grid_nm: Mapped[int] = mapped_column(Integer, nullable=False, server_default="100000")
    route_angle: Mapped[str] = mapped_column(String(2), nullable=False, server_default="45")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())



class Project(Base):
    """A project belongs to exactly one authenticated user."""

    __tablename__ = "projects"

    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    owner: Mapped[User] = relationship(back_populates="projects")
    files: Mapped[list["ProjectFile"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    boards: Mapped[list["PcbBoard"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    component_definitions: Mapped[list["ProjectComponentDefinition"]] = relationship(back_populates="project", cascade="all, delete-orphan")
    footprint_definitions: Mapped[list["ProjectFootprintDefinition"]] = relationship(back_populates="project", cascade="all, delete-orphan")


class ProjectComponentDefinition(Base):
    """A stable project-scoped component identity; versions are immutable."""

    __tablename__ = "project_component_definitions"
    __table_args__ = (Index("ix_pcd_project_id", "project_id"),)

    component_definition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    project: Mapped[Project] = relationship(back_populates="component_definitions")
    versions: Mapped[list["ProjectComponentDefinitionVersion"]] = relationship(back_populates="definition", cascade="all, delete-orphan")


class ProjectComponentDefinitionVersion(Base):
    """An append-only canonical component-definition payload."""

    __tablename__ = "project_component_definition_versions"
    __table_args__ = (UniqueConstraint("component_definition_id", "version", name="uq_pcdv_definition_version"), Index("ix_pcdv_definition_id", "component_definition_id"))

    component_definition_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    component_definition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("project_component_definitions.component_definition_id", ondelete="CASCADE"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    canonical_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    definition: Mapped[ProjectComponentDefinition] = relationship(back_populates="versions")


class ProjectFootprintDefinition(Base):
    """A stable project-scoped footprint identity; versions are immutable."""

    __tablename__ = "project_footprint_definitions"
    __table_args__ = (Index("ix_pfd_project_id", "project_id"),)

    footprint_definition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    project: Mapped[Project] = relationship(back_populates="footprint_definitions")
    versions: Mapped[list["ProjectFootprintDefinitionVersion"]] = relationship(back_populates="definition", cascade="all, delete-orphan")


class ProjectFootprintDefinitionVersion(Base):
    """An append-only canonical footprint-definition payload."""

    __tablename__ = "project_footprint_definition_versions"
    __table_args__ = (UniqueConstraint("footprint_definition_id", "version", name="uq_pfdv_definition_version"), Index("ix_pfdv_definition_id", "footprint_definition_id"))

    footprint_definition_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    footprint_definition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("project_footprint_definitions.footprint_definition_id", ondelete="CASCADE"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    canonical_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    definition: Mapped[ProjectFootprintDefinition] = relationship(back_populates="versions")


class PcbBoard(Base):
    """Board metadata; immutable canonical state belongs to a revision."""
    __tablename__ = "pcb_boards"
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    current_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    project: Mapped[Project] = relationship(back_populates="boards")
    revisions: Mapped[list["PcbBoardRevision"]] = relationship(back_populates="board", cascade="all, delete-orphan")


class PcbBoardRevision(Base):
    """Immutable revision envelope; canonical payload is deliberately not ORM-shaped."""
    __tablename__ = "pcb_board_revisions"
    __table_args__ = (UniqueConstraint("board_id", "revision", name="uq_pcb_board_revisions_board_revision"), UniqueConstraint("board_id", "client_commit_id", name="uq_pcb_board_revisions_board_client_commit"),)
    revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_boards.board_id", ondelete="CASCADE"), nullable=False, index=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    source_format: Mapped[str] = mapped_column(String(64), nullable=False)
    source_filename: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    import_report: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default="{}")
    parent_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="RESTRICT"), nullable=True)
    client_commit_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    snapshot_object_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    archive_status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    board: Mapped[PcbBoard] = relationship(back_populates="revisions")
    validation_runs: Mapped[list["ValidationRun"]] = relationship(back_populates="board_revision", cascade="all, delete-orphan")
    operations: Mapped[list["PcbBoardRevisionOperation"]] = relationship(back_populates="board_revision", cascade="all, delete-orphan")


class PcbBoardArchiveJob(Base):
    """Durable retry work for private board snapshot and source archival."""

    __tablename__ = "pcb_board_archive_jobs"
    __table_args__ = (
        UniqueConstraint("board_revision_id", name="uq_pcb_board_archive_jobs_revision"),
        CheckConstraint("status IN ('pending', 'processing', 'completed', 'failed')", name="ck_pcb_board_archive_jobs_status"),
    )
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    board_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False, index=True)
    source_payload: Mapped[bytes | None] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class PcbBoardRevisionOperation(Base):
    """Auditable commit input; snapshots remain the authoritative load checkpoint."""
    __tablename__ = "pcb_board_revision_operations"
    __table_args__ = (UniqueConstraint("board_revision_id", "sequence", name="uq_pcb_revision_operation_sequence"),)
    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    board_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False, index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    operation_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    board_revision: Mapped[PcbBoardRevision] = relationship(back_populates="operations")


class ValidationRun(Base):
    __tablename__ = "validation_runs"
    validation_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    board_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="completed")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    board_revision: Mapped[PcbBoardRevision] = relationship(back_populates="validation_runs")
    violations: Mapped[list["ValidationViolation"]] = relationship(back_populates="validation_run", cascade="all, delete-orphan")


class ValidationViolation(Base):
    __tablename__ = "validation_violations"
    violation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    validation_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("validation_runs.validation_run_id", ondelete="CASCADE"), nullable=False, index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    validation_run: Mapped[ValidationRun] = relationship(back_populates="violations")


class ProjectFile(Base):
    """Metadata and lifecycle state for one private object owned by a project."""

    __tablename__ = "project_files"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'uploaded', 'delete_pending', 'delete_failed')", name="ck_project_files_status"),
        CheckConstraint("size_bytes > 0", name="ck_project_files_size_bytes"),
    )

    file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False, index=True
    )
    object_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    original_filename: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, server_default="pending", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped[Project] = relationship(back_populates="files")


class StorageCleanupJob(Base):
    """Durable asynchronous object/prefix cleanup work; deliberately has no FK target."""

    __tablename__ = "storage_cleanup_jobs"
    __table_args__ = (
        CheckConstraint("target_type IN ('object', 'prefix')", name="ck_storage_cleanup_jobs_target_type"),
        CheckConstraint("status IN ('pending', 'processing', 'completed', 'failed')", name="ck_storage_cleanup_jobs_status"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_key: Mapped[str] = mapped_column(Text, nullable=False)
    file_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AssistantSession(Base):
    __tablename__ = "assistant_sessions"
    __table_args__ = (
        CheckConstraint("consent_generation >= 1", name="ck_assistant_session_consent_generation"),
        CheckConstraint("(retention_days IS NULL AND expires_at IS NULL) OR (retention_days BETWEEN 1 AND 3650 AND expires_at IS NOT NULL)", name="ck_assistant_session_retention"),
        Index("ix_assistant_sessions_expiry", "expires_at", "session_id", postgresql_where=text("expires_at IS NOT NULL")),
        Index("ix_assistant_sessions_deletion", "deleted_at", "session_id", postgresql_where=text("deleted_at IS NOT NULL")),
    )
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_boards.board_id", ondelete="CASCADE"), nullable=False, index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    provider_consent: Mapped[bool] = mapped_column(nullable=False, default=False)
    provider_binding: Mapped[str | None] = mapped_column(String(64), nullable=True)
    consent_generation: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="1")
    retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cleanup_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cleanup_error: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class AssistantMessage(Base):
    """One idempotent user turn and its validated response or terminal failure."""
    __tablename__ = "assistant_messages"
    __table_args__ = (
        UniqueConstraint("session_id", "client_request_id", name="uq_assistant_message_request"),
        CheckConstraint("status IN ('pending','running','completed','cancelled','failed','stale')", name="ck_assistant_message_status"),
        Index("uq_assistant_active_turn", "session_id", unique=True, postgresql_where=text("status IN ('pending','running')")),
    )
    message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_sessions.session_id", ondelete="CASCADE"), nullable=False, index=True)
    client_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    board_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    request: Mapped[dict] = mapped_column(JSONB, nullable=False)
    response: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending", index=True)
    cancel_requested: Mapped[bool] = mapped_column(nullable=False, default=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    usage: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    quota_day: Mapped[date | None] = mapped_column(Date, nullable=True)
    quota_project_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reserved_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")


class AssistantEvent(Base):
    __tablename__ = "assistant_events"
    session_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_sessions.session_id", ondelete="CASCADE"), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_messages.message_id", ondelete="CASCADE"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AssistantToolRun(Base):
    __tablename__ = "assistant_tool_runs"
    __table_args__ = (UniqueConstraint("message_id", "call_id", name="uq_assistant_tool_call"),)
    tool_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_messages.message_id", ondelete="CASCADE"), nullable=False, index=True)
    call_id: Mapped[str] = mapped_column(String(255), nullable=False)
    tool: Mapped[str] = mapped_column(String(64), nullable=False)
    arguments_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    result: Mapped[dict] = mapped_column(JSONB, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AssistantDailyUsage(Base):
    __tablename__ = "assistant_daily_usage"
    __table_args__ = (CheckConstraint("used_tokens >= 0 AND reserved_tokens >= 0", name="ck_assistant_daily_usage_nonnegative"),)
    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    used_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    reserved_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")


class AssistantScenario(Base):
    """Append-only user operating assumptions bound to one immutable revision."""
    __tablename__ = "assistant_scenarios"
    __table_args__ = (UniqueConstraint("board_revision_id", "input_sha256", name="uq_assistant_scenario_input"),)
    scenario_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    board_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False, index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    inputs: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AssistantScenarioRebinding(Base):
    """Immutable user acknowledgement linking exact inputs across revisions."""
    __tablename__ = "assistant_scenario_rebindings"
    __table_args__ = (UniqueConstraint("source_scenario_id", "target_scenario_id", "review_sha256", name="uq_assistant_scenario_rebinding"),)
    rebinding_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source_scenario_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_scenarios.scenario_id", ondelete="CASCADE"), nullable=False, index=True)
    target_scenario_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_scenarios.scenario_id", ondelete="CASCADE"), nullable=False, index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    review_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    review_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AssistantProposalSpicePair(Base):
    """Exact asynchronous baseline/proposed SPICE comparison for one draft."""
    __tablename__ = "assistant_proposal_spice_pairs"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "client_request_id", name="uq_proposal_spice_request"),
        CheckConstraint("preview_result_json IS NULL AND preview_result_sha256 IS NULL AND preview_result_bytes IS NULL OR preview_result_json IS NOT NULL AND preview_result_sha256 ~ '^[0-9a-f]{64}$' AND preview_result_bytes BETWEEN 1 AND 1048576 AND preview_result_bytes = octet_length(preview_result_json)", name="ck_proposal_spice_preview_result"),
        CheckConstraint("post_result_json IS NULL AND post_result_sha256 IS NULL AND post_result_bytes IS NULL OR post_result_json IS NOT NULL AND post_result_sha256 ~ '^[0-9a-f]{64}$' AND post_result_bytes BETWEEN 1 AND 1048576 AND post_result_bytes = octet_length(post_result_json)", name="ck_proposal_spice_post_result"),
        CheckConstraint("length(request_sha256)=64 AND request_sha256 ~ '^[0-9a-f]{64}$' AND payload_sha256 ~ '^[0-9a-f]{64}$' AND base_sha256 ~ '^[0-9a-f]{64}$' AND preview_sha256 ~ '^[0-9a-f]{64}$' AND scenario_sha256 ~ '^[0-9a-f]{64}$'", name="ck_proposal_spice_hashes"),
        Index("ix_proposal_spice_proposal", "proposal_id", "created_at", "pair_id"),
    )
    pair_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    proposal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_edit_proposals.proposal_id", ondelete="CASCADE"), nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_boards.board_id", ondelete="CASCADE"), nullable=False)
    base_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False)
    scenario_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_scenarios.scenario_id", ondelete="CASCADE"), nullable=False)
    client_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    base_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    preview_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    scenario_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    run: Mapped[dict] = mapped_column(JSONB, nullable=False)
    baseline_job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True)
    proposed_job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True)
    post_commit_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, unique=True)
    preview_result_json: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    preview_result_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    preview_result_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    post_result_json: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    post_result_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    post_result_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalysisArtifact(Base):
    """Immutable compressed solver data, durably staged before private archival."""
    __tablename__ = "analysis_artifacts"
    __table_args__ = (
        CheckConstraint("storage_status IN ('pending','processing','uploaded','failed')", name="ck_analysis_artifact_storage"),
        CheckConstraint("size_bytes > 0 AND uncompressed_bytes > 0 AND attempts >= 0", name="ck_analysis_artifact_dimensions"),
        CheckConstraint("(proposal_phase IS NULL AND target_snapshot_sha256 IS NULL AND target_revision_id IS NULL) OR (proposal_phase IN ('baseline','proposed','post_commit') AND target_snapshot_sha256 ~ '^[0-9a-f]{64}$' AND ((proposal_phase='baseline' AND target_revision_id=board_revision_id) OR (proposal_phase='proposed' AND target_revision_id IS NULL) OR (proposal_phase='post_commit' AND target_revision_id IS NOT NULL)))", name="ck_analysis_artifact_proposal_target"),
    )
    artifact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    board_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False, index=True)
    target_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=True, index=True)
    proposal_phase: Mapped[str | None] = mapped_column(String(16), nullable=True)
    target_snapshot_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False, index=True)
    object_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    uncompressed_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    pending_payload: Mapped[bytes | None] = mapped_column(nullable=True)
    storage_status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalysisJob(Base):
    __tablename__ = "analysis_jobs"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "client_request_id", name="uq_analysis_job_request"),
        CheckConstraint("status IN ('pending','running','completed','failed','cancelled')", name="ck_analysis_job_status"),
        CheckConstraint("attempts >= 0 AND reserved_seconds >= 0 AND compute_milliseconds >= 0 AND uncertain_seconds >= 0", name="ck_analysis_job_nonnegative"),
        CheckConstraint("(proposal_pair_id IS NULL AND proposal_phase IS NULL AND target_snapshot_sha256 IS NULL AND target_revision_id IS NULL) OR (proposal_pair_id IS NOT NULL AND proposal_phase IN ('baseline','proposed','post_commit') AND target_snapshot_sha256 ~ '^[0-9a-f]{64}$' AND ((proposal_phase='baseline' AND target_revision_id=board_revision_id) OR (proposal_phase='proposed' AND target_revision_id IS NULL) OR (proposal_phase='post_commit' AND target_revision_id IS NOT NULL)))", name="ck_analysis_job_proposal_target"),
    )
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    board_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False, index=True)
    target_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=True, index=True)
    proposal_pair_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_proposal_spice_pairs.pair_id", ondelete="CASCADE"), nullable=True, index=True)
    proposal_phase: Mapped[str | None] = mapped_column(String(16), nullable=True)
    target_snapshot_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    scenario_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_scenarios.scenario_id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False, index=True)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False, index=True)
    client_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    assistant_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_messages.message_id", ondelete="SET NULL"), nullable=True, index=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    input_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    request: Mapped[dict] = mapped_column(JSONB, nullable=False)
    limits: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending", index=True)
    cancel_requested: Mapped[bool] = mapped_column(nullable=False, default=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cache_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    cache_hit: Mapped[bool] = mapped_column(nullable=False, default=False)
    artifact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("analysis_artifacts.artifact_id", ondelete="SET NULL"), nullable=True)
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    compute_milliseconds: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    uncertain_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    quota_day: Mapped[date] = mapped_column(Date, nullable=False)
    reserved_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    event_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalysisEvent(Base):
    __tablename__ = "analysis_events"
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("analysis_jobs.job_id", ondelete="CASCADE"), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AnalysisDailyUsage(Base):
    __tablename__ = "analysis_daily_usage"
    __table_args__ = (CheckConstraint("used_seconds >= 0 AND reserved_seconds >= 0", name="ck_analysis_usage_nonnegative"),)
    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    used_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    reserved_seconds: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")


class DatasheetJob(Base):
    """Project-owned immutable retrieval input/result with a private outbox."""
    __tablename__ = "datasheet_jobs"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "client_request_id", name="uq_datasheet_request"),
        CheckConstraint("status IN ('pending','running','completed','failed','cancelled')", name="ck_datasheet_status"),
        CheckConstraint("reserved_bytes >= 0 AND size_bytes >= 0 AND attempts >= 0 AND event_sequence >= 0 AND archive_attempts >= 0", name="ck_datasheet_nonnegative"),
        CheckConstraint("(status IN ('pending','running') AND reserved_bytes > 0) OR (status NOT IN ('pending','running') AND reserved_bytes = 0)", name="ck_datasheet_reservation"),
        CheckConstraint("status != 'completed' OR (size_bytes > 0 AND sha256 IS NOT NULL AND object_key IS NOT NULL)", name="ck_datasheet_completion"),
        CheckConstraint("storage_status IN ('pending','processing','uploaded','failed')", name="ck_datasheet_storage_status"),
        Index("ix_datasheet_project_history", "project_id", "created_at", "document_id"),
        Index("ix_datasheet_owner_status", "owner_user_id", "status"),
        Index("ix_datasheet_due", "status", "created_at"),
        Index("ix_datasheet_archive", "storage_status", "archive_available_at"),
    )
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    client_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    source_policy_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    limits: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    cancel_requested: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    event_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    reserved_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    receipt: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pending_payload: Mapped[bytes | None] = mapped_column(nullable=True, deferred=True)
    object_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    storage_error: Mapped[str | None] = mapped_column(String(64), nullable=True)
    archive_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    archive_locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archive_available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DatasheetEvent(Base):
    __tablename__ = "datasheet_events"
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("datasheet_jobs.document_id", ondelete="CASCADE"), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DatasheetDailyUsage(Base):
    __tablename__ = "datasheet_daily_usage"
    __table_args__ = (CheckConstraint("requests >= 0", name="ck_datasheet_daily_nonnegative"),)
    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    requests: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")


class DatasheetParseJob(Base):
    __tablename__ = "datasheet_parse_jobs"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "client_request_id", name="uq_datasheet_parse_request"),
        CheckConstraint("status IN ('pending','running','completed','failed','cancelled')", name="ck_datasheet_parse_status"),
        CheckConstraint("reserved_bytes >= 0 AND stored_bytes >= 0 AND attempts >= 0 AND event_sequence >= 0", name="ck_datasheet_parse_nonnegative"),
        CheckConstraint("(status IN ('pending','running') AND reserved_bytes > 0) OR (status NOT IN ('pending','running') AND reserved_bytes = 0)", name="ck_datasheet_parse_reservation"),
        CheckConstraint("status != 'completed' OR (stored_bytes > 0 AND result_sha256 IS NOT NULL)", name="ck_datasheet_parse_completion"),
        CheckConstraint("pdf_size_bytes >= 5 AND read_seconds > 0", name="ck_datasheet_parse_input"),
        Index("ix_datasheet_parse_history", "document_id", "created_at", "parse_id"),
        Index("ix_datasheet_parse_owner_status", "owner_user_id", "status"),
        Index("ix_datasheet_parse_project_status", "project_id", "status"),
        Index("ix_datasheet_parse_due", "status", "created_at"),
    )
    parse_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("datasheet_jobs.document_id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    client_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pdf_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    pdf_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    parser_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    limits: Mapped[dict] = mapped_column(JSONB, nullable=False)
    selection: Mapped[dict] = mapped_column(JSONB, nullable=False)
    read_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    cancel_requested: Mapped[bool] = mapped_column(nullable=False, server_default="false")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    event_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    reserved_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    stored_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    result_sha256: Mapped[str | None] = mapped_column(String(64))
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DatasheetParsedPage(Base):
    __tablename__ = "datasheet_parsed_pages"
    __table_args__ = (
        CheckConstraint("page >= 1 AND text_bytes >= 0 AND text_chars >= 0 AND removed_controls >= 0", name="ck_datasheet_page_bounds"),
        CheckConstraint("status IN ('extracted','no_text')", name="ck_datasheet_page_status"),
        CheckConstraint("text_chars = char_length(text) AND text_bytes = octet_length(text)", name="ck_datasheet_page_size"),
    )
    parse_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("datasheet_parse_jobs.parse_id", ondelete="CASCADE"), primary_key=True)
    page: Mapped[int] = mapped_column(Integer, primary_key=True)
    text: Mapped[str] = mapped_column(Text, nullable=False, deferred=True)
    text_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    text_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    text_chars: Mapped[int] = mapped_column(Integer, nullable=False)
    removed_controls: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)


class DatasheetParseEvent(Base):
    __tablename__ = "datasheet_parse_events"
    parse_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("datasheet_parse_jobs.parse_id", ondelete="CASCADE"), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class DatasheetParseDailyUsage(Base):
    __tablename__ = "datasheet_parse_daily_usage"
    __table_args__ = (CheckConstraint("requests >= 0", name="ck_datasheet_parse_daily_nonnegative"),)
    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    requests: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")


class AssistantEditProposal(Base):
    __tablename__ = "assistant_edit_proposals"
    __table_args__ = (
        CheckConstraint("num_nonnulls(source_session_id,source_message_id,source_call_id,source_arguments_sha256,source_request_sha256,source_model,source_provider_binding,source_consent_generation) = 0 OR (num_nonnulls(source_session_id,source_message_id,source_call_id,source_arguments_sha256,source_request_sha256,source_model,source_provider_binding,source_consent_generation) = 8 AND transaction_kind='edit' AND length(source_call_id)>0 AND length(source_model)>0 AND source_consent_generation>=1 AND source_arguments_sha256 ~ '^[0-9a-f]{64}$' AND source_request_sha256 ~ '^[0-9a-f]{64}$' AND source_provider_binding ~ '^[0-9a-f]{64}$')", name="ck_edit_proposal_model_source"),
        Index("ix_edit_proposal_model_session", "source_session_id"),
        Index("ix_edit_proposal_model_message", "source_message_id"),
        Index("ix_edit_proposal_model_live", "created_at", "proposal_id", postgresql_where=text("source_message_id IS NOT NULL AND erased_at IS NULL")),
        Index("ix_edit_proposal_source", "source_transaction_id"),
        CheckConstraint("(transaction_kind = 'edit' AND source_transaction_id IS NULL) OR (transaction_kind = 'undo' AND source_transaction_id IS NOT NULL)", name="ck_edit_proposal_kind"),
        UniqueConstraint("owner_user_id", "client_request_id", name="uq_edit_proposal_request"),
        CheckConstraint("base_revision >= 1", name="ck_edit_proposal_revision"),
        CheckConstraint("payload_bytes BETWEEN 1 AND 16777216", name="ck_edit_proposal_size"),
        CheckConstraint("expires_at > created_at AND receipt_expires_at >= expires_at", name="ck_edit_proposal_expiry"),
        CheckConstraint("(payload_json IS NOT NULL AND erased_at IS NULL AND erasure_reason IS NULL AND payload_bytes = octet_length(payload_json) AND payload_sha256 = encode(pg_catalog.sha256(convert_to(payload_json, 'UTF8')), 'hex')) OR (payload_json IS NULL AND erased_at IS NOT NULL AND erasure_reason IS NOT NULL AND erasure_reason IN ('expired','dismissed','logout','source_unavailable'))", name="ck_edit_proposal_payload"),
        Index("ix_edit_proposal_owner_created", "owner_user_id", "created_at", "proposal_id"),
        Index("ix_edit_proposal_board_created", "board_id", "created_at", "proposal_id"),
        Index("ix_edit_proposal_project", "project_id"),
        Index("ix_edit_proposal_expiry", "expires_at"),
        Index("ix_edit_proposal_receipt_expiry", "receipt_expires_at"),
    )
    transaction_kind: Mapped[str] = mapped_column(String(8), nullable=False, default="edit", server_default="edit")
    # Raw immutable origin IDs intentionally outlive conversation erasure.
    # Completed board audit retains this snapshot without conversation FKs.
    source_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    source_call_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_arguments_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_request_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_provider_binding: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_consent_generation: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_transaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_edit_transactions.transaction_id", name="fk_edit_proposal_source", ondelete="CASCADE"), nullable=True)
    proposal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    client_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_boards.board_id", ondelete="CASCADE"), nullable=False)
    base_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False)
    base_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    base_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    preview_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    payload_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    operation_count: Mapped[int] = mapped_column(Integer, nullable=False)
    change_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    receipt_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    erased_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    erasure_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)


class AssistantEditSourceSweep(Base):
    __tablename__ = "assistant_edit_source_sweeps"
    __table_args__ = (CheckConstraint("(after_created_at IS NULL) = (after_proposal_id IS NULL)", name="ck_edit_source_sweep_cursor"),)
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    after_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    after_proposal_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class AssistantEditApproval(Base):
    __tablename__ = "assistant_edit_approvals"
    __table_args__ = (
        Index("ix_edit_approval_owner_created", "owner_user_id", "created_at"),
        Index("ix_edit_approval_project_created", "project_id", "created_at"),
        Index("ix_edit_approval_expiry", "closed_at", "expires_at"),
        Index("ix_edit_approval_receipt_expiry", "receipt_expires_at"),
        Index("uq_edit_approval_live_proposal", "proposal_id", unique=True, postgresql_where=text("closed_at IS NULL")),
        UniqueConstraint("owner_user_id", "client_request_id", name="uq_edit_approval_owner_request"),
        CheckConstraint("expires_at > created_at AND expires_at <= created_at + interval '1 hour' AND receipt_expires_at >= expires_at", name="ck_edit_approval_expiry"),
        CheckConstraint("(closed_at IS NULL AND closed_reason IS NULL AND token_digest IS NOT NULL AND token_digest ~ '^[0-9a-f]{64}$') OR (closed_at IS NOT NULL AND closed_reason IS NOT NULL AND token_digest IS NULL AND closed_reason IN ('consumed','replaced','revoked','dismissed','expired','logout'))", name="ck_edit_approval_state"),
        CheckConstraint("request_sha256 ~ '^[0-9a-f]{64}$'", name="ck_edit_approval_request_sha256"),
        CheckConstraint("jsonb_typeof(analysis_acknowledgements)='array' AND jsonb_array_length(analysis_acknowledgements)<=16",name="ck_edit_approval_analysis_acknowledgements"),
        CheckConstraint("jsonb_typeof(spice_acknowledgements)='array' AND jsonb_array_length(spice_acknowledgements)<=8",name="ck_edit_approval_spice_acknowledgements"),
    )
    approval_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    client_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_boards.board_id", ondelete="CASCADE"), nullable=False)
    # Receipt expiry must not delete committed authorizations/audit history.
    proposal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    base_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    checks_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    inverse_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    analysis_acknowledgements: Mapped[list] = mapped_column(JSONB,nullable=False,default=list,server_default=text("'[]'::jsonb"))
    spice_acknowledgements: Mapped[list] = mapped_column(JSONB,nullable=False,default=list,server_default=text("'[]'::jsonb"))
    token_digest: Mapped[str | None] = mapped_column(String(64), nullable=True, deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    receipt_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)


class AssistantEditTransaction(Base):
    __tablename__ = "assistant_edit_transactions"
    __table_args__ = (
        Index("ix_edit_transaction_source", "source_transaction_id"),
        CheckConstraint("(transaction_kind = 'edit' AND source_transaction_id IS NULL) OR (transaction_kind = 'undo' AND source_transaction_id IS NOT NULL)", name="ck_edit_transaction_kind"),
        UniqueConstraint("owner_user_id", "client_request_id", name="uq_edit_transaction_request"),
        UniqueConstraint("proposal_id", name="uq_edit_transaction_proposal"),
        UniqueConstraint("approval_id", name="uq_edit_transaction_approval"),
        UniqueConstraint("committed_revision_id", name="uq_edit_transaction_revision"),
        Index("ix_edit_transaction_board_created", "board_id", "created_at", "transaction_id"),
        CheckConstraint("inverse_bytes BETWEEN 1 AND 16777216 AND inverse_bytes = octet_length(inverse_json) AND inverse_sha256 = encode(pg_catalog.sha256(convert_to(inverse_json,'UTF8')),'hex')", name="ck_edit_transaction_inverse"),
        CheckConstraint("audit_bytes BETWEEN 1 AND 16777216 AND audit_bytes = octet_length(audit_json) AND audit_sha256 = encode(pg_catalog.sha256(convert_to(audit_json,'UTF8')),'hex')", name="ck_edit_transaction_audit"),
    )
    transaction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_boards.board_id", ondelete="CASCADE"), nullable=False)
    transaction_kind: Mapped[str] = mapped_column(String(8), nullable=False, default="edit", server_default="edit")
    source_transaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_edit_transactions.transaction_id", name="fk_edit_transaction_source", ondelete="CASCADE"), nullable=True)
    proposal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    approval_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_edit_approvals.approval_id", deferrable=True, initially="DEFERRED"), nullable=False)
    client_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    base_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False)
    committed_revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False)
    committed_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    committed_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    inverse_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    inverse_json: Mapped[str] = mapped_column(Text, nullable=False, deferred=True)
    inverse_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    audit_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    audit_json: Mapped[str] = mapped_column(Text, nullable=False, deferred=True)
    audit_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AssistantEditAuditEvent(Base):
    __tablename__ = "assistant_edit_audit_events"
    __table_args__ = (
        Index("ix_edit_audit_proposal_created", "proposal_id", "created_at", "event_id"),
        Index("ix_edit_audit_expiry", "expires_at"),
        UniqueConstraint("transaction_id", name="uq_edit_audit_commit_transaction"),
        CheckConstraint("(kind = 'committed') = (transaction_id IS NOT NULL)", name="ck_edit_audit_transaction"),
        CheckConstraint("kind IN ('approved','replaced','revoked','dismissed','expired','logout','committed') AND expires_at > created_at AND octet_length(payload::text) <= 8192", name="ck_edit_audit_event"),
    )
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_boards.board_id", ondelete="CASCADE"), nullable=False)
    proposal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    approval_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AssistantEditPostCheck(Base):
    __tablename__ = "assistant_edit_post_checks"
    __table_args__ = (
        Index("ix_edit_post_check_due", "status", "next_run_at"),
        CheckConstraint("attempts BETWEEN 0 AND 10", name="ck_edit_post_check_attempts"),
        CheckConstraint("(status = 'pending' AND lease_token IS NULL AND lease_expires_at IS NULL AND finished_at IS NULL AND result_json IS NULL) OR (status = 'running' AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL AND finished_at IS NULL AND result_json IS NULL) OR (status = 'completed' AND lease_token IS NULL AND lease_expires_at IS NULL AND finished_at IS NOT NULL AND error_code IS NULL AND result_json IS NOT NULL AND result_bytes IS NOT NULL AND result_sha256 IS NOT NULL AND result_bytes BETWEEN 1 AND 16777216 AND result_bytes = octet_length(result_json) AND result_sha256 = encode(pg_catalog.sha256(convert_to(result_json,'UTF8')),'hex')) OR (status = 'failed' AND lease_token IS NULL AND lease_expires_at IS NULL AND finished_at IS NOT NULL AND error_code IS NOT NULL AND result_json IS NULL)", name="ck_edit_post_check_state"),
    )
    transaction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("assistant_edit_transactions.transaction_id", ondelete="CASCADE"), primary_key=True)
    revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_board_revisions.revision_id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True, deferred=True)
    result_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)


class CatalogSubmission(Base):
    __tablename__ = "catalog_submissions"
    __table_args__ = (
        CheckConstraint("payload_bytes = octet_length(payload_json) AND payload_bytes BETWEEN 1 AND 131072", name="ck_catalog_submission_size"),
        CheckConstraint("payload_sha256 = encode(pg_catalog.sha256(convert_to(payload_json, 'UTF8')), 'hex')", name="ck_catalog_submission_hash"),
        CheckConstraint("expires_at > created_at", name="ck_catalog_submission_expiry"),
        Index("ix_catalog_submission_board", "board_id", "created_at", "client_request_id"),
        Index("ix_catalog_submission_expiry", "expires_at"),
        Index("ix_catalog_submission_project", "project_id"),
    )
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), primary_key=True)
    client_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    board_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("pcb_boards.board_id", ondelete="CASCADE"), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, deferred=True)
    payload_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ComponentCatalogPart(Base):
    __tablename__ = "component_catalog_parts"
    __table_args__ = (
        UniqueConstraint("project_id", "identity_sha256", name="uq_component_catalog_identity"),
        CheckConstraint("version >= 0 AND review_count >= 0 AND stored_bytes >= 0", name="ck_component_catalog_counters"),
        CheckConstraint("(version = 0 AND head_revision_id IS NULL AND head_sha256 IS NULL AND state IS NULL AND review_count = 0 AND stored_bytes = 0 AND withdrawal_reserved_bytes = 0) OR (version > 0 AND head_revision_id IS NOT NULL AND head_sha256 IS NOT NULL AND state IS NOT NULL AND review_count > 0 AND review_count <= version AND version <= 2 * review_count AND stored_bytes > 0 AND ((state = 'reviewed' AND withdrawal_reserved_bytes = 24576) OR (state = 'withdrawn' AND withdrawal_reserved_bytes = 0)))", name="ck_component_catalog_head"),
        Index("ix_component_catalog_owner", "owner_user_id"),
        Index("ix_component_catalog_created", "project_id", "created_at", "part_id"),
        Index("ix_component_catalog_mpn", "project_id", "mpn"),
        Index("ix_component_catalog_head", "head_revision_id"),
    )
    part_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    identity_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    manufacturer: Mapped[str] = mapped_column(String(160), nullable=False)
    mpn: Mapped[str] = mapped_column(String(128), nullable=False)
    package: Mapped[str] = mapped_column(String(128), nullable=False)
    head_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("component_spec_revisions.revision_id", name="fk_component_catalog_head", use_alter=True, deferrable=True, initially="DEFERRED"))
    head_sha256: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str | None] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    review_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    stored_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    withdrawal_reserved_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ComponentSpecRevision(Base):
    __tablename__ = "component_spec_revisions"
    __table_args__ = (
        UniqueConstraint("part_id", "version", name="uq_component_spec_version"),
        UniqueConstraint("owner_user_id", "client_request_id", name="uq_component_spec_request"),
        CheckConstraint("state IN ('reviewed','withdrawn') AND version >= 1 AND reviewed_by_user_id = owner_user_id", name="ck_component_spec_state"),
        CheckConstraint("(version = 1 AND previous_revision_id IS NULL AND previous_sha256 IS NULL) OR (version > 1 AND previous_revision_id IS NOT NULL AND previous_sha256 IS NOT NULL AND previous_revision_id <> revision_id)", name="ck_component_spec_lineage"),
        CheckConstraint("record_bytes = octet_length(record_json) AND record_bytes BETWEEN 1 AND 294912 AND (state <> 'withdrawn' OR record_bytes <= 24576)", name="ck_component_spec_record_size"),
        CheckConstraint("record_sha256 = encode(pg_catalog.sha256(convert_to(record_json, 'UTF8')), 'hex')", name="ck_component_spec_record_hash"),
        Index("ix_component_spec_project", "project_id", "created_at", "revision_id"),
        Index("ix_component_spec_previous", "previous_revision_id"),
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    part_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("component_catalog_parts.part_id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    reviewed_by_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    client_request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("component_spec_revisions.revision_id", deferrable=True, initially="DEFERRED"))
    previous_sha256: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    record_json: Mapped[str] = mapped_column(Text, nullable=False, deferred=True)
    record_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    record_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ComponentSpecClaim(Base):
    __tablename__ = "component_spec_claims"
    __table_args__ = (
        CheckConstraint("attribute_index BETWEEN 0 AND 63", name="ck_spec_claim_position"),
        CheckConstraint("(kind = 'quantity' AND numeric_value IS NOT NULL AND numeric_value BETWEEN -1e40 AND 1e40 AND text_value IS NULL AND text_sha256 IS NULL) OR (kind = 'text' AND numeric_value IS NULL AND text_value IS NOT NULL AND text_sha256 IS NOT NULL AND dimension = 'text' AND value_bound = '')", name="ck_spec_claim_value"),
        Index("ix_spec_claim_scope", "revision_id", "field_key", "rating_kind", "value_bound", "condition_sha256"),
        Index("ix_spec_claim_quantity", "project_id", "field_key", "rating_kind", "value_bound", "condition_sha256", "dimension", "numeric_value", "revision_id", postgresql_where=text("kind = 'quantity'")),
        Index("ix_spec_claim_text", "project_id", "field_key", "rating_kind", "condition_sha256", "text_sha256", "revision_id", postgresql_where=text("kind = 'text'")),
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("component_spec_revisions.revision_id", ondelete="CASCADE"), primary_key=True)
    attribute_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    part_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    field_key: Mapped[str] = mapped_column(String(64, collation="C"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16, collation="C"), nullable=False)
    rating_kind: Mapped[str] = mapped_column(String(32, collation="C"), nullable=False)
    value_bound: Mapped[str] = mapped_column(String(16, collation="C"), nullable=False)
    condition_sha256: Mapped[str] = mapped_column(String(64, collation="C"), nullable=False)
    dimension: Mapped[str] = mapped_column(String(64, collation="C"), nullable=False)
    numeric_value: Mapped[Decimal | None] = mapped_column(Numeric())
    text_value: Mapped[str | None] = mapped_column(Text(collation="C"))
    text_sha256: Mapped[str | None] = mapped_column(String(64, collation="C"))


class ComponentSpecSource(Base):
    __tablename__ = "component_spec_sources"
    __table_args__ = (Index("ix_component_spec_source_document", "document_id", "revision_id"), Index("ix_component_spec_source_parse", "parse_id"))
    revision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("component_spec_revisions.revision_id", ondelete="CASCADE"), primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("datasheet_jobs.document_id", deferrable=True, initially="DEFERRED"), primary_key=True)
    parse_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("datasheet_parse_jobs.parse_id", deferrable=True, initially="DEFERRED"), nullable=False)


class ComponentCatalogDailyUsage(Base):
    __tablename__ = "component_catalog_daily_usage"
    __table_args__ = (CheckConstraint("scope IN ('user','project') AND reviews >= 0", name="ck_component_catalog_daily"),)
    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    reviews: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
