"""Explicit, revision-bound review and atomic reuse of immutable scenarios."""
from __future__ import annotations

import hashlib
import json
import math
import uuid
from datetime import datetime

from fastapi import HTTPException
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import select

from server.domain.serialization import from_payload, to_payload
from server.models import AssistantScenario, AssistantScenarioRebinding, PcbBoardRevision
from server.services.pcb_service import PcbService
from .engineering import ScenarioInput, scenario_digest, validate_targets
from .reads import CursorCodec
from .scenarios import create_scenario

REVIEW_VERSION = "scenario-rebind/1"


class HistoryCursor:
    """Keyset history paging, bound to the exact owner-authorized query."""
    def __init__(self, secret):
        self.signer = URLSafeTimedSerializer(secret, salt="scenario-history/1")

    def read(self, token, binding):
        if token is None:
            return None
        try:
            value = self.signer.loads(token, max_age=3600)
            if value["binding"] != binding:
                raise ValueError("Invalid history cursor scope")
            created = datetime.fromisoformat(value["created_at"])
            if created.tzinfo is None:
                raise ValueError("Invalid history cursor time")
            return created, uuid.UUID(value["id"])
        except (BadSignature, KeyError, TypeError, ValueError) as error:
            raise ValueError("Invalid or expired history cursor") from error

    def next(self, created_at, uid, binding):
        return self.signer.dumps({"binding": binding, "created_at": created_at.isoformat(), "id": str(uid)})


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def review_changes(source, target, inputs):
    """Compare relevant exact identities; never infer replacement IDs or values."""
    old = {row.id: row for row in source.components}
    new = {row.id: row for row in target.components}
    ids = {row.component_id for row in inputs.components}
    modeled = {}
    if inputs.spice:
        spice = inputs.spice
        ids.update(row.component_id for row in (*spice.elements, *spice.excluded_devices))
        ids.update(spice.scope_component_ids or ())
        modeled = {row.component_id: (row.positive_pin_id, row.negative_pin_id) for row in spice.elements}
        if spice.scope_component_ids is None:
            ids.update(row.id for row in (*source.components, *target.components) if row.fitted)
    changes = []

    def compare(kind, uid, label, field, before, after):
        if before != after:
            changes.append({"entity_type": kind, "id": str(uid), "label": label, "field": field, "before": before, "after": after})

    def index(board):
        terminals = {}
        for row in board.terminals:
            terminals.setdefault(row.component_id, []).append(row)
        return {"terminals": terminals, "definitions": {row.id: row for row in board.component_definitions},
                "footprints": {row.id: row for row in board.footprint_definitions}, "nets": {row.id: row for row in board.nets}, "hashes": {}}

    left, right = index(source), index(target)

    def component_fields(item, indices):
        if item is None:
            return {"identity": None, "placement_nm": None, "logical_connections": None, "model_pin_nets": None}
        assigned = indices["terminals"].get(item.id, [])
        logical = sorted([(str(row.pin_id), str(row.pad_id), str(row.net_id) if row.net_id else None) for row in assigned], key=lambda value: (value[0], value[1], value[2] or ""))
        nets = indices["nets"]
        definition = indices["definitions"].get(item.definition_id)
        footprint = indices["footprints"].get(item.footprint_id)
        def definition_hash(kind, uid):
            key = (kind, uid)
            if key not in indices["hashes"]:
                indices["hashes"][key] = digest(to_payload(indices[kind].get(uid)))
            return indices["hashes"][key]
        return {
            "identity": {"reference": item.reference, "value": item.value, "fitted": item.fitted,
                         "definition_id": str(item.definition_id), "definition_sha256": definition_hash("definitions", item.definition_id),
                         "footprint_id": str(item.footprint_id), "footprint_sha256": definition_hash("footprints", item.footprint_id),
                         "definition_version": item.definition_version, "footprint_version": item.footprint_version,
                         "definition": None if definition is None else {"name": definition.name, "generic_type": definition.generic_type, "manufacturer": definition.manufacturer, "mpn": definition.mpn, "version": definition.version},
                         "footprint": None if footprint is None else {"name": footprint.name, "version": footprint.version},
                         "properties_sha256": digest(item.properties)},
            "placement_nm": {"position": to_payload(item.position), "rotation_degrees": item.rotation_degrees, "side": item.side},
            "logical_connections": {"physical_pads": len(assigned), "assignment_sha256": digest(logical)},
            "model_pin_nets": [{"logical_pin_id": str(pin), "nets": [{"id": str(uid), "name": nets[uid].name if uid in nets else None} for uid in sorted({row.net_id for row in assigned if row.pin_id == pin and row.net_id is not None}, key=str)]} for pin in modeled.get(item.id, ())],
        }

    for uid in sorted(ids, key=str):
        before, after = old.get(uid), new.get(uid)
        label = after.reference if after else before.reference if before else str(uid)
        fields_before = component_fields(before, left)
        fields_after = component_fields(after, right)
        for field in fields_before:
            compare("component", uid, label, field, fields_before[field], fields_after[field])
    traces_before, traces_after = ({row.id: row for row in board.traces} for board in (source, target))

    def trace_fields(row):
        return None if row is None else {"net_id": str(row.net_id), "layer_id": str(row.layer_id), "width_nm": row.width_nm,
            "length_nm": sum(math.hypot(segment.end.x-segment.start.x, segment.end.y-segment.start.y) for segment in row.segments),
            "path_sha256": digest(to_payload(row.segments))}

    for value in inputs.traces:
        uid = value.trace_id
        compare("trace", uid, "Operating trace", "conductor_geometry_nm", trace_fields(traces_before.get(uid)), trace_fields(traces_after.get(uid)))
    nets_before, nets_after = ({row.id: row for row in board.nets} for board in (source, target))
    if inputs.spice:
        for uid in sorted({inputs.spice.reference_net_id, *inputs.spice.observe_net_ids}, key=str):
            a, b = nets_before.get(uid), nets_after.get(uid)
            compare("net", uid, b.name if b else a.name if a else str(uid), "identity", None if a is None else {"name": a.name, "class_id": str(a.class_id) if a.class_id else None}, None if b is None else {"name": b.name, "class_id": str(b.class_id) if b.class_id else None})
    # Physical changes outside the explicit model scope can invalidate user
    # thermal/boundary applicability. Report their actual identity and counts.
    for field, kind in (("layers", "layer"), ("net_classes", "net_class")):
        a, b = ({row.id: row for row in getattr(board, field)} for board in (source, target))
        for uid in sorted(a.keys() | b.keys(), key=str):
            before, after = a.get(uid), b.get(uid)
            compare(kind, uid, after.name if after else before.name, field, to_payload(before), to_payload(after))
    for field in ("constraints", "thickness_nm", "outline", "components", "terminals", "traces", "vias", "zones", "keepouts"):
        a, b = to_payload(getattr(source, field)), to_payload(getattr(target, field))
        if field in {"outline", "components", "terminals", "traces", "vias", "zones", "keepouts"}:
            summarize = lambda value: {"sha256": digest(value), "count": len(value) if isinstance(value, list) else len(value.get("vertices", []))}
            a, b = summarize(a), summarize(b)
        compare("board", target.id, "Board configuration", field, a, b)
    issues = []
    try:
        validate_targets(target, inputs)
    except ValueError as error:
        issues.append(str(error))
    return changes, issues


def context(db, board_id, user_id, expected_rev, source_id, *, lock=False):
    service = PcbService(db)
    board = service.board_for_owner(board_id, user_id)
    if board is None:
        raise HTTPException(404, "Board not found")
    if lock:
        db.refresh(board, with_for_update=True)
    if board.current_revision != expected_rev:
        raise HTTPException(409, {"code": "stale_revision", "current_rev": board.current_revision})
    found = db.execute(select(AssistantScenario, PcbBoardRevision).join(PcbBoardRevision, PcbBoardRevision.revision_id == AssistantScenario.board_revision_id).where(AssistantScenario.scenario_id == source_id, PcbBoardRevision.board_id == board_id)).first()
    if found is None:
        raise HTTPException(404, "Source scenario not found")
    source, original = found
    target = service.revision_for_board(board)
    if original.revision >= target.revision:
        raise HTTPException(422, "Choose a scenario from an earlier revision")
    inputs = ScenarioInput.model_validate(source.inputs)
    if scenario_digest(inputs) != source.input_sha256:
        raise HTTPException(409, "Source scenario input integrity check failed")
    changes, issues = review_changes(from_payload(original.canonical_payload), from_payload(target.canonical_payload), inputs)
    binding = {"version": REVIEW_VERSION, "owner_user_id": str(user_id), "board_id": str(board_id), "source_id": str(source_id),
               "source_revision_id": str(original.revision_id), "target_revision_id": str(target.revision_id), "target_rev": expected_rev,
               "input_sha256": source.input_sha256, "review_sha256": digest({"version": REVIEW_VERSION, "changes": changes, "issues": issues})}
    return source, original, target, inputs, changes, issues, binding


def preview(db, board_id, user_id, expected_rev, source_id, secret, cursor=None):
    source, original, target, inputs, changes, issues, binding = context(db, board_id, user_id, expected_rev, source_id)
    codec = CursorCodec(secret)
    offset = codec.offset(cursor, binding)
    if offset > len(changes):
        raise ValueError("Cursor is outside this review")
    page, end = [], offset
    for row in changes[offset:offset+20]:
        if len(json.dumps([*page, row], separators=(",", ":")).encode()) > 64000:
            if not page:
                raise HTTPException(413, "One review change exceeds the bounded view; narrow the scenario scope")
            break
        page.append(row)
        end += 1
    return {"source_scenario_id": str(source.scenario_id), "source_rev": original.revision, "target_rev": target.revision,
            "name": inputs.name, "input_sha256": source.input_sha256, "review_sha256": binding["review_sha256"],
            "can_rebind": not issues, "issues": issues, "changes": page, "total_changes": len(changes),
            "complete": end == len(changes), "next_cursor": None if end == len(changes) else codec.next(end, binding),
            "review_token": URLSafeTimedSerializer(secret, salt=REVIEW_VERSION).dumps(binding) if not issues else None,
            "limitations": ["Reusing inputs does not verify their accuracy or applicability. Review physical, thermal and external-loading assumptions. No IDs or numeric values are replaced. Earlier solver results are not reused across revisions."]}


def confirm(db, board_id, user_id, expected_rev, source_id, token, secret):
    if PcbService(db).board_for_owner(board_id, user_id) is None:
        raise HTTPException(404, "Board not found")
    try:
        approved = URLSafeTimedSerializer(secret, salt=REVIEW_VERSION).loads(token, max_age=900)
    except BadSignature as error:
        raise HTTPException(409, "Review expired or is invalid; review the current revision again") from error
    source, original, target, inputs, changes, issues, binding = context(db, board_id, user_id, expected_rev, source_id, lock=True)
    if approved != binding or issues:
        raise HTTPException(409, "The source, current revision or reviewed changes no longer match")
    result = create_scenario(db, board_id, user_id, expected_rev, inputs, commit=False)
    record = db.scalar(select(AssistantScenarioRebinding).where(AssistantScenarioRebinding.source_scenario_id == source.scenario_id, AssistantScenarioRebinding.target_scenario_id == result.scenario_id, AssistantScenarioRebinding.review_sha256 == binding["review_sha256"]))
    if record is None:
        record = AssistantScenarioRebinding(source_scenario_id=source.scenario_id, target_scenario_id=result.scenario_id, owner_user_id=user_id,
                    review_sha256=binding["review_sha256"], review_version=REVIEW_VERSION, input_sha256=source.input_sha256)
        db.add(record)
    db.commit()
    db.refresh(record)
    return result, record
