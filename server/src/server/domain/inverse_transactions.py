"""Revision-bound inverse journals over exact canonical entity preimages.

These are internal transaction records, not model-edit commands or permission
tokens. An authorized application transaction must bind a stored journal digest,
owner/board/revision and once-only request identity before persisting its result.
"""
from __future__ import annotations

import json
from typing import Annotated, Literal, Union
import uuid

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictInt, model_validator

from .board import Board
from .board_changes import canonical_json, content_hash, exact_changes
from .commands import CommandError
from .serialization import from_payload, to_payload
from .validation import Severity, StructuralRule

MAX_INVERSE_BYTES = 16 * 1024 * 1024
MAX_INVERSE_CHANGES = 100_000
Digest = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
Collection = Literal["layers", "components", "terminals", "nets", "net_classes", "traces", "vias", "zones", "graphics", "keepouts", "component_definitions", "footprint_definitions"]
BoardField = Literal["name", "outline", "cutouts", "constraints", "thickness_nm"]


class JournalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class RestoreField(JournalModel):
    type: Literal["restore_field"]
    field: BoardField
    expected_sha256: Digest
    previous: JsonValue


class RestoreEntity(JournalModel):
    type: Literal["restore_entity"]
    collection: Collection
    entity_id: uuid.UUID
    expected_sha256: Digest | None
    previous: dict[str, JsonValue] | None

    @model_validator(mode="after")
    def identity(self):
        if self.expected_sha256 is None and self.previous is None:
            raise ValueError("Inverse entity change has no preimage or target")
        if self.previous is not None and self.previous.get("id") != str(self.entity_id):
            raise ValueError("Inverse entity preimage has a different identity")
        return self


class RestoreOrder(JournalModel):
    type: Literal["restore_order"]
    collection: Collection
    expected_sha256: Digest
    previous: Annotated[list[uuid.UUID], Field(max_length=MAX_INVERSE_CHANGES)]

    @model_validator(mode="after")
    def distinct(self):
        if len(set(self.previous)) != len(self.previous):
            raise ValueError("Inverse collection order contains duplicate identities")
        return self


InverseOperation = Annotated[Union[RestoreField, RestoreEntity, RestoreOrder], Field(discriminator="type")]


class InverseTransaction(JournalModel):
    schema_version: Literal["board_inverse/1"] = "board_inverse/1"
    board_id: uuid.UUID
    original_revision: Annotated[StrictInt, Field(ge=1)]
    expected_revision: Annotated[StrictInt, Field(ge=2)]
    expected_sha256: Digest
    restored_sha256: Digest
    operations: Annotated[list[InverseOperation], Field(min_length=1, max_length=MAX_INVERSE_CHANGES)]

    @model_validator(mode="after")
    def bounds_and_unique_targets(self):
        if self.expected_revision != self.original_revision + 1:
            raise ValueError("Inverse journal must cover one committed revision")
        targets = [(item.type, item.field) if isinstance(item,RestoreField) else
                   (item.type,item.collection,str(item.entity_id)) if isinstance(item,RestoreEntity) else
                   (item.type,item.collection) for item in self.operations]
        if len(set(targets)) != len(targets):
            raise ValueError("Inverse journal contains duplicate targets")
        if len(self.model_dump_json().encode("utf-8")) > MAX_INVERSE_BYTES:
            raise ValueError("Inverse journal exceeds 16 MiB")
        return self


def board_fingerprint(payload: dict) -> str:
    """Geometry/identity/data binding; revision is separately checked, never reset."""
    return content_hash({key:value for key,value in payload.items() if key != "revision"})


def _canonical(board: Board) -> dict:
    payload = to_payload(board)
    if canonical_json(to_payload(from_payload(payload))) != canonical_json(payload):
        raise CommandError("Inverse source must be an exact canonical board")
    return payload


def make_inverse(before: Board, committed: Board) -> InverseTransaction:
    """Capture changed entities/fields and ordering, including dependent entities."""
    left, right = _canonical(before), _canonical(committed)
    if before.id != committed.id or before.schema_version != committed.schema_version or committed.revision != before.revision + 1:
        raise CommandError("Inverse source must be one revision of the same board")
    operations, indices = [], {}
    for change in exact_changes(left,right):
        path = change["path"]
        if path == ["revision"]:
            continue
        if len(path) == 1:
            operations.append({"type":"restore_field", "field":path[0], "expected_sha256":change["after_sha256"], "previous":left[path[0]]})
        elif path[1] == "$order":
            operations.append({"type":"restore_order", "collection":path[0], "expected_sha256":change["after_sha256"], "previous":[item["id"] for item in left[path[0]]]})
        else:
            if path[0] not in indices:
                indices[path[0]] = {item["id"]:item for item in left[path[0]]}
            original = indices[path[0]].get(path[1])
            operations.append({"type":"restore_entity", "collection":path[0], "entity_id":path[1], "expected_sha256":change["after_sha256"], "previous":original})
    journal = InverseTransaction(board_id=before.id, original_revision=before.revision, expected_revision=committed.revision,
        expected_sha256=board_fingerprint(right), restored_sha256=board_fingerprint(left), operations=operations)
    # Refuse a forward transaction whose exact inverse is not demonstrably
    # representable and structurally valid before any approval can be consumed.
    restored = apply_inverse(committed,journal)
    if board_fingerprint(to_payload(restored)) != board_fingerprint(left):
        raise CommandError("Inverse journal does not restore its exact source")
    return journal


def apply_inverse(current: Board, journal: InverseTransaction) -> Board:
    """Return a new validated revision, or fail without mutating either input."""
    journal = InverseTransaction.model_validate(journal.model_dump(mode="python", warnings=False))
    snapshot = _canonical(current)
    if current.id != journal.board_id or current.revision != journal.expected_revision or board_fingerprint(snapshot) != journal.expected_sha256:
        raise CommandError("Inverse transaction conflicts with the current board revision")

    # Check every precondition against the same untouched current revision.
    indices = {}
    for operation in journal.operations:
        if isinstance(operation,RestoreField):
            value = snapshot[operation.field]
        else:
            collection = snapshot[operation.collection]
            if operation.collection not in indices:
                index = {item["id"]:item for item in collection}
                if len(index) != len(collection):
                    raise CommandError("Inverse collection has duplicate identities")
                indices[operation.collection] = index
            value = [item["id"] for item in collection] if isinstance(operation,RestoreOrder) else indices[operation.collection].get(str(operation.entity_id))
        actual = None if isinstance(operation,RestoreEntity) and value is None else content_hash(value)
        if actual != operation.expected_sha256:
            raise CommandError("Inverse entity precondition failed")

    # JSON detachment also excludes aliasing with nested mutable model values.
    candidate = json.loads(canonical_json(snapshot))
    mutable = {key:dict(value) for key,value in indices.items()}
    for operation in journal.operations:
        if isinstance(operation,RestoreField):
            candidate[operation.field] = operation.previous
        elif isinstance(operation,RestoreEntity):
            index = mutable[operation.collection]
            if operation.previous is None:
                index.pop(str(operation.entity_id))
            else:
                index[str(operation.entity_id)] = operation.previous
    for collection,index in mutable.items():
        candidate[collection] = list(index.values())
    for operation in journal.operations:
        if isinstance(operation,RestoreOrder):
            index = mutable[operation.collection]
            previous = [str(identity) for identity in operation.previous]
            if set(previous) != set(index):
                raise CommandError("Inverse collection membership does not match its order")
            candidate[operation.collection] = [index[identity] for identity in previous]
    if board_fingerprint(candidate) != journal.restored_sha256:
        raise CommandError("Inverse result does not match its bound preimage")
    candidate["revision"] = current.revision + 1
    restored = from_payload(candidate)
    if canonical_json(to_payload(restored)) != canonical_json(candidate):
        raise CommandError("Inverse result is not exact canonical data")
    if any(item.severity in {Severity.ERROR,Severity.FATAL} for item in StructuralRule().evaluate(restored)):
        raise CommandError("Inverse result is structurally invalid")
    return restored
