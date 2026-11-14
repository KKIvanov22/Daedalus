"""Exact, deterministic preview evidence. Nothing here grants mutation authority."""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass

from server.domain.serialization import to_payload
from server.domain.board_changes import canonical_json, content_hash, exact_changes
from server.domain.validation import DEFAULT_RULES
from server.domain.validation_provenance import validation_engine_fingerprint
from .proposal_operations import CreateProposalRequest, OPERATION, ProposalIntent, prepare_intent

MAX_ARTIFACT_BYTES = 16 * 1024 * 1024


class ArtifactTooLarge(ValueError):
    pass


def validate_prepared(operations: list[dict]) -> list[dict]:
    """Revalidate stored canonical inputs without allocating new identities."""
    if not isinstance(operations, list) or not 1 <= len(operations) <= 1000:
        raise ValueError("Invalid prepared operation count")
    result, identities = [], set()
    for operation in operations:
        if not isinstance(operation, dict) or set(operation) != {"operation_id", "operation_version", "type", "payload"}:
            raise ValueError("Invalid prepared operation fields")
        identity = uuid.UUID(str(operation["operation_id"]))
        if identity in identities:
            raise ValueError("Prepared operation identities must be distinct")
        identities.add(identity)
        if type(operation["operation_version"]) is not int or operation["operation_version"] != 1:
            raise ValueError("Unsupported prepared operation version")
        typed = OPERATION.validate_python({key: operation[key] for key in ("type", "payload")})
        result.append({"operation_id": str(identity), "operation_version": 1,
                       **typed.model_dump(mode="json", exclude_unset=True)})
    return result


@dataclass(frozen=True)
class PreviewArtifact:
    payload_json: str
    payload_sha256: str
    payload_bytes: int
    request_sha256: str
    base_sha256: str
    preview_sha256: str
    operation_count: int
    change_count: int


def preview_checks(base_report, preview_report):
    return {"phase":"preview", "engine":"canonical_editor/1", "engine_sha256":validation_engine_fingerprint(),
            "rules":[{"rule_id":rule.rule_id,"category":rule.category.value} for rule in DEFAULT_RULES],
            "baseline":to_payload(base_report), "proposed":to_payload(preview_report),
            "not_run":[{"analysis":name,"reason":"No bound analysis scenario was executed"} for name in ("spice","thermal")],
            "post_commit":"not_run"}


def request_hash(request: CreateProposalRequest, *, project_id: uuid.UUID, board_id: uuid.UUID) -> str:
    request = CreateProposalRequest.model_validate(request.model_dump(mode="python", exclude_unset=True, warnings=False))
    return content_hash({"project_id": str(project_id), "board_id": str(board_id),
                         "request": request.model_dump(mode="json", exclude_unset=True)})


def build_preview(service, board, owner_user_id: uuid.UUID, proposal_id: uuid.UUID,
                  request: CreateProposalRequest) -> PreviewArtifact:
    """Build once after owned admission; caller owns locks, quotas and storage.

    Both checks are real executions of the same canonical editor rule engine.
    They are preview evidence, never post-commit checks or simulation results.
    """
    request = CreateProposalRequest.model_validate(request.model_dump(mode="python", exclude_unset=True, warnings=False))
    prepared = validate_prepared(prepare_intent(service, board, request.expected_revision_id, request))
    base, base_report, _ = service.preview(board, request.expected_revision_id, [])
    preview, preview_report, _ = service.preview(board, request.expected_revision_id, prepared)
    before, after = to_payload(base), to_payload(preview)
    if before["id"] != after["id"] or before["revision"] != after["revision"]:
        raise ValueError("Preview changed its board or base revision binding")
    changes = exact_changes(before, after)
    if not changes:
        raise ValueError("Proposal has no board changes")
    intent = ProposalIntent.model_validate(request.model_dump(mode="python", exclude_unset=True, exclude={"client_request_id", "expected_revision_id"}))
    base_hash, preview_hash = content_hash(before), content_hash(after)
    request_digest = request_hash(request, project_id=board.project_id, board_id=board.board_id)
    checks=preview_checks(base_report,preview_report)
    payload = {"schema": "edit_proposal/1", "proposal_id": str(proposal_id),
               "owner_user_id": str(owner_user_id), "project_id": str(board.project_id), "board_id": str(board.board_id),
               "base_revision_id": str(request.expected_revision_id), "base_revision": before["revision"],
               "request_sha256": request_digest, "base_sha256": base_hash, "preview_sha256": preview_hash,
               "intent": intent.model_dump(mode="json", exclude_unset=True), "prepared_operations": prepared,
               "preview": after, "changes": changes,
               "checks":checks,"checks_sha256":content_hash(checks)}
    text = canonical_json(payload)
    size = len(text.encode("utf-8"))
    if size > MAX_ARTIFACT_BYTES:
        raise ArtifactTooLarge("Proposal preview exceeds 16 MiB")
    return PreviewArtifact(text, hashlib.sha256(text.encode("utf-8")).hexdigest(), size,
                           request_digest, base_hash, preview_hash, len(prepared), len(changes))
