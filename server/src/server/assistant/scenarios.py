"""Storage for immutable, explicitly user-supplied operating assumptions."""
from fastapi import HTTPException
from sqlalchemy import select

from server.domain.serialization import from_payload
from server.models import AssistantScenario
from server.services.pcb_service import PcbService
from .engineering import ScenarioInput, scenario_digest, scenario_payload, validate_targets

MAX_SCENARIOS_PER_REVISION = 100


def scenario_snapshot(db, revision_id):
    return {str(row.scenario_id): ScenarioInput.model_validate(row.inputs) for row in db.scalars(
        select(AssistantScenario).where(AssistantScenario.board_revision_id == revision_id).order_by(AssistantScenario.created_at, AssistantScenario.scenario_id).limit(MAX_SCENARIOS_PER_REVISION))}


def create_scenario(db, board_id, user_id, expected_rev, inputs):
    service = PcbService(db)
    board = service.board_for_owner(board_id, user_id)
    if board is None:
        raise HTTPException(404, "Board not found")
    # Serialize scenario creation against editor commits and quota checks.
    db.refresh(board, with_for_update=True)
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
    if len(list(db.scalars(query.limit(MAX_SCENARIOS_PER_REVISION)))) >= MAX_SCENARIOS_PER_REVISION:
        raise HTTPException(409, "Scenario limit reached for this revision")
    row = AssistantScenario(board_revision_id=revision.revision_id, owner_user_id=user_id, input_sha256=digest, inputs=scenario_payload(inputs))
    db.add(row)
    db.commit()
    db.refresh(row)
    return row
