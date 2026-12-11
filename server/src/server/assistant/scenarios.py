"""Storage for immutable, explicitly user-supplied operating assumptions."""
from fastapi import HTTPException
from sqlalchemy import func, select

from server.domain.serialization import from_payload
from server.models import AssistantScenario, PcbBoardRevision
from server.services.pcb_service import PcbService
from .engineering import ScenarioInput, scenario_digest, scenario_payload, validate_targets

MAX_SCENARIOS_PER_REVISION = 100


class ScenarioCatalog:
    """Small immutable discovery snapshot; resolve one selected input on demand."""
    def __init__(self, summaries, load):
        self.summaries = summaries
        self.load = load

    def get(self, key):
        return self.load(key) if key in self.summaries else None


def scenario_metadata_query():
    inputs = AssistantScenario.inputs
    return select(AssistantScenario.scenario_id, AssistantScenario.input_sha256,
                   inputs["name"].as_string(), func.coalesce(func.jsonb_array_length(inputs["components"]), 0),
                   func.coalesce(func.jsonb_array_length(inputs["traces"]), 0), inputs["spice"]["schema_version"].as_string(),
                   func.coalesce(func.jsonb_array_length(inputs["spice"]["elements"]), 0),
                   func.coalesce(func.jsonb_array_length(inputs["spice"]["excluded_devices"]), 0),
                   func.jsonb_typeof(inputs["spice"]["scope_component_ids"]) == "array")


def scenario_metadata(row):
    key, sha, name, components, traces, version, models, exclusions, scope = row
    return {"scenario_id": str(key), "name": name, "component_count": components, "trace_count": traces,
            "has_spice": bool(version), "spice_model_count": models, "spice_exclusion_count": exclusions,
            "spice_scope": "subcircuit" if version and scope else "whole_board" if version else None}


def scenario_snapshot(db, revision_id, *, session_factory=None):
    query = scenario_metadata_query().where(AssistantScenario.board_revision_id == revision_id).order_by(AssistantScenario.created_at, AssistantScenario.scenario_id).limit(MAX_SCENARIOS_PER_REVISION)
    summaries, hashes = {}, {}
    for row in db.execute(query):
        key, sha = row[:2]
        hashes[str(key)] = sha
        summaries[str(key)] = scenario_metadata(row)

    def read(connection, key):
        row = connection.scalar(select(AssistantScenario).where(AssistantScenario.scenario_id == key, AssistantScenario.board_revision_id == revision_id, AssistantScenario.input_sha256 == hashes[key]))
        return ScenarioInput.model_validate(row.inputs) if row else None

    def load(key):
        if session_factory:
            with session_factory() as connection:
                return read(connection, key)
        return read(db, key)
    return ScenarioCatalog(summaries, load)


def create_scenario(db, board_id, user_id, expected_rev, inputs, *, commit=True):
    service = PcbService(db)
    board = service.board_for_owner(board_id, user_id)
    if board is None:
        raise HTTPException(404, "Board not found")
    # Serialize scenario creation against editor commits and quota checks.
    db.refresh(board, with_for_update=True)
    # A content-identical retry resolves a previously committed scenario even
    # when the editor has since advanced. New content remains head-revision
    # only; this read is strictly owner/board/revision scoped.
    requested_revision = db.scalar(select(PcbBoardRevision).where(
        PcbBoardRevision.board_id == board_id, PcbBoardRevision.revision == expected_rev))
    if requested_revision is not None:
        digest = scenario_digest(inputs)
        existing = db.scalar(select(AssistantScenario).where(
            AssistantScenario.board_revision_id == requested_revision.revision_id,
            AssistantScenario.input_sha256 == digest))
        if existing:
            return existing
    if board.current_revision != expected_rev:
        raise HTTPException(409, {"code": "stale_revision", "current_rev": board.current_revision})
    revision = service.revision_for_board(board)
    try:
        validate_targets(from_payload(revision.canonical_payload), inputs)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    digest = scenario_digest(inputs)
    query = select(AssistantScenario).where(AssistantScenario.board_revision_id == revision.revision_id)
    existing = db.scalar(query.where(AssistantScenario.input_sha256 == digest))
    if existing:
        return existing
    if db.scalar(select(func.count()).select_from(AssistantScenario).where(AssistantScenario.board_revision_id == revision.revision_id)) >= MAX_SCENARIOS_PER_REVISION:
        raise HTTPException(409, "Scenario limit reached for this revision")
    row = AssistantScenario(board_revision_id=revision.revision_id, owner_user_id=user_id, input_sha256=digest, inputs=scenario_payload(inputs))
    db.add(row)
    db.flush()
    if commit:
        db.commit()
        db.refresh(row)
    return row
