import copy
from datetime import datetime, timezone
import hashlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from pydantic import ValidationError
from fastapi import HTTPException

from server.assistant.proposal_artifacts import build_preview, canonical_json, content_hash, exact_changes, request_hash, validate_prepared
from server.assistant.proposal_operations import CreateProposalRequest
from server.assistant.proposal_store import ProposalStore
from server.domain.serialization import to_payload
from server.domain.templates import rectangular_two_layer_board
from server.domain.validation import DEFAULT_RULES
from server.services.pcb_service import PcbService


class ProposalArtifactTests(unittest.TestCase):
    def setUp(self):
        self.base = rectangular_two_layer_board("Proposal artifact QA", 100_000_000, 80_000_000)
        self.revision_id = uuid.uuid4()
        self.board = SimpleNamespace(board_id=self.base.id, project_id=uuid.uuid4())
        self.db = Mock()
        self.service = PcbService(self.db)
        self.service.revision_for_board = Mock(return_value=SimpleNamespace(revision_id=self.revision_id, canonical_payload=to_payload(self.base), revision=self.base.revision))
        self.owner, self.proposal = uuid.uuid4(), uuid.uuid4()
        self.request = CreateProposalRequest(client_request_id=uuid.uuid4(), expected_revision_id=self.revision_id,
            rationale="Place a selected part", expected_benefit="User-selected placement", risks=["Electrical applicability requires review"],
            operations=[{"type":"place_component", "payload":{"component_id":str(uuid.uuid4()),
                "definition_id":str(self.base.component_definitions[0].id), "footprint_id":str(self.base.footprint_definitions[0].id),
                "reference":"R1", "position":{"x":50_000_001,"y":40_000_003}}}])

    def test_actual_preview_binds_exact_geometry_dependencies_and_checks(self):
        artifact = build_preview(self.service, self.board, self.owner, self.proposal, self.request)
        payload = json.loads(artifact.payload_json)
        self.assertEqual(artifact.payload_bytes, len(artifact.payload_json.encode("utf-8")))
        self.assertEqual(artifact.payload_sha256, hashlib.sha256(artifact.payload_json.encode("utf-8")).hexdigest())
        self.assertEqual(artifact.base_sha256, content_hash(to_payload(self.base)))
        self.assertEqual(artifact.preview_sha256, content_hash(payload["preview"]))
        self.assertEqual(payload["owner_user_id"], str(self.owner))
        self.assertEqual(payload["proposal_id"], str(self.proposal))
        self.assertEqual(payload["base_revision_id"], str(self.revision_id))
        self.assertEqual(payload["preview"]["components"][0]["position"], {"x":50_000_001,"y":40_000_003})
        self.assertEqual(set(payload["prepared_operations"][0]["payload"]["terminal_ids"].values()), {row["id"] for row in payload["preview"]["terminals"]})
        self.assertTrue({"components","terminals"}.issubset({row["path"][0] for row in payload["changes"]}))
        self.assertEqual(payload["checks"]["phase"], "preview")
        self.assertEqual(payload["checks"]["post_commit"], "not_run")
        self.assertEqual(payload["checks"]["rules"], [{"rule_id":rule.rule_id,"category":rule.category.value} for rule in DEFAULT_RULES])
        self.assertEqual({item["analysis"] for item in payload["checks"]["not_run"]}, {"spice","thermal"})
        # Stored prepared commands reproduce the artifact exactly without new IDs.
        again, report, _ = self.service.preview(self.board, self.revision_id, validate_prepared(payload["prepared_operations"]))
        self.assertEqual(to_payload(again), payload["preview"])
        self.assertEqual(to_payload(report), payload["checks"]["proposed"])
        self.db.commit.assert_not_called()
        self.db.add.assert_not_called()

    def test_diff_tracks_exact_fields_membership_order_and_nonentity_values(self):
        before = {"rows":[{"id":"a","x":1},{"id":"b","x":2}], "settings":{"limit":1}, "outline":[1,2], "old":None}
        after = {"rows":[{"id":"c","x":0},{"id":"b","x":3},{"id":"a","x":1}], "settings":{"limit":True}, "outline":[2,1], "new":None}
        changes = exact_changes(before, after)
        indexed = {tuple(item["path"]):item for item in changes}
        self.assertEqual(set(indexed), {("rows","c"),("rows","b"),("rows","$order"),("settings",),("outline",),("old",),("new",)})
        self.assertEqual(indexed[("rows","c")]["kind"], "added")
        self.assertIsNone(indexed[("rows","c")]["before_sha256"])
        self.assertEqual(indexed[("rows","b")]["fields"], ["x"])
        self.assertNotEqual(indexed[("settings",)]["before_sha256"], indexed[("settings",)]["after_sha256"])
        self.assertEqual(indexed[("rows","$order")]["after_sha256"], content_hash(["c","b","a"]))
        self.assertEqual(exact_changes(before, copy.deepcopy(before)), [])
        # Duplicate or mixed identity lists cannot drop values through indexing.
        self.assertEqual(exact_changes({"rows":[{"id":"a"},{"id":"a"}]},{"rows":[]})[0]["path"], ["rows"])
        self.assertEqual(exact_changes({"rows":[1,{"id":"a"}]},{"rows":[]})[0]["path"], ["rows"])

    def test_prepared_inputs_reject_authority_version_identity_and_scalar_changes(self):
        operation = {"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"move_component",
                     "payload":{"component_id":str(uuid.uuid4()),"position":{"x":0,"y":0}}}
        self.assertEqual(validate_prepared([operation]), [operation])
        for malformed in [[], [operation,operation], [{**operation,"operation_id":"bad"}], [{**operation,"operation_version":True}],
                          [{**operation,"operation_version":2}], [{**operation,"approved":True}],
                          [{**operation,"payload":{**operation["payload"],"position":{"x":True,"y":0}}}]]:
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                validate_prepared(malformed)

    def test_request_digest_binds_scope_revision_and_omission(self):
        original = request_hash(self.request, project_id=self.board.project_id, board_id=self.board.board_id)
        for field in ["client_request_id","expected_revision_id"]:
            changed = self.request.model_copy(update={field:uuid.uuid4()})
            self.assertNotEqual(original, request_hash(changed, project_id=self.board.project_id, board_id=self.board.board_id))
        self.assertNotEqual(original, request_hash(self.request, project_id=uuid.uuid4(), board_id=self.board.board_id))
        self.assertNotEqual(original, request_hash(self.request, project_id=self.board.project_id, board_id=uuid.uuid4()))
        self.request.operations[0].payload.position.x = True
        with self.assertRaises(ValidationError):
            build_preview(self.service, self.board, self.owner, self.proposal, self.request)

    def test_noop_oversize_and_nonfinite_artifacts_fail(self):
        self.request.operations = [{"type":"edit_board_outline","payload":{"vertices":to_payload(self.base.outline)["vertices"]}}]
        with self.assertRaisesRegex(ValueError,"no board changes"):
            build_preview(self.service, self.board, self.owner, self.proposal, self.request)
        self.setUp()
        with patch("server.assistant.proposal_artifacts.MAX_ARTIFACT_BYTES", 10), self.assertRaisesRegex(ValueError,"16 MiB"):
            build_preview(self.service, self.board, self.owner, self.proposal, self.request)
        with self.assertRaises(ValueError):canonical_json({"bad":float("nan")})
        self.assertEqual(content_hash({"x":1,"y":2}),content_hash({"y":2,"x":1}))

    def test_exact_change_inspection_uses_canonical_preimage_and_rejects_drift(self):
        vertices=to_payload(self.base.outline)["vertices"]
        edited=copy.deepcopy(vertices)
        edited[0]["x"]+=1
        self.request.operations=[{"type":"edit_board_outline","payload":{"vertices":edited}}]
        artifact=build_preview(self.service,self.board,self.owner,self.proposal,self.request)
        row=SimpleNamespace(transaction_kind="edit",source_transaction_id=None,erased_at=None,expires_at=datetime.max.replace(tzinfo=timezone.utc),
            payload_json=artifact.payload_json,payload_sha256=artifact.payload_sha256,payload_bytes=artifact.payload_bytes,
            proposal_id=self.proposal,owner_user_id=self.owner,project_id=self.board.project_id,board_id=self.board.board_id,
            base_revision_id=self.revision_id,base_revision=self.base.revision,request_sha256=artifact.request_sha256,
            base_sha256=artifact.base_sha256,preview_sha256=artifact.preview_sha256,operation_count=1,change_count=artifact.change_count)
        store=ProposalStore(self.db)
        store.owned=Mock(return_value=row)
        store.clock=Mock(return_value=datetime.now(timezone.utc))
        self.db.scalar.return_value=SimpleNamespace(canonical_payload=to_payload(self.base))
        detail=store.change(self.proposal,self.owner,0)
        self.assertEqual(detail["before"]["vertices"],vertices)
        self.assertEqual(detail["after"]["vertices"],edited)
        base_row,base_text=store.base_artifact(self.proposal,self.owner)
        self.assertIs(base_row,row)
        self.assertEqual(json.loads(base_text),to_payload(self.base))
        self.assertEqual(hashlib.sha256(base_text.encode("utf-8")).hexdigest(),row.base_sha256)
        self.db.scalar.return_value.canonical_payload["outline"]["vertices"][0]["x"]+=2
        with self.assertRaises(HTTPException) as error:store.change(self.proposal,self.owner,0)
        self.assertEqual(error.exception.status_code,500)
        with self.assertRaises(HTTPException) as error:store.base_artifact(self.proposal,self.owner)
        self.assertEqual(error.exception.status_code,500)


if __name__ == "__main__":
    unittest.main()
