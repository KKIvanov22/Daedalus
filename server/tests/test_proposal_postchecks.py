import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from server.assistant.proposal_authorization import ApprovalGrant, ApprovePreviewRequest, CommitPreviewRequest, TransactionResult, TransactionPage
from server.assistant.proposal_postchecks import CheckFailure, PostCheckArtifact, PostCheckSettings, run_child
from server.domain.board_changes import content_hash
from server.domain.commands import apply_operations
from server.domain.serialization import to_payload
from server.domain.templates import rectangular_two_layer_board
from server.domain.validation_provenance import validation_engine_fingerprint


class ProposalPostCheckTests(unittest.TestCase):
    def task(self):
        board=rectangular_two_layer_board("Post-check child QA",20_000_000,20_000_000)
        board=apply_operations(board,[{"operation_id":str(uuid.uuid4()),"operation_version":1,"type":"set_rule","payload":{"rule":"min_trace_width_nm","value_nm":250_001}}])
        payload=to_payload(board)
        return {"schema":"edit_post_check_input/1","transaction_id":str(uuid.uuid4()),"revision_id":str(uuid.uuid4()),"committed_sha256":content_hash(payload),
            "expected_engine_sha256":validation_engine_fingerprint(),"board":payload,"lease_token":uuid.uuid4(),"attempts":1}

    def test_real_child_executes_checks_without_inheriting_credentials(self):
        import subprocess
        original=subprocess.Popen
        captured={}
        def start(*args,**kwargs):
            captured.update(kwargs["env"])
            return original(*args,**kwargs)
        with patch.dict(os.environ,{"GEMINI_API_KEY":"synthetic-private-key","JWT_SECRET_KEY":"synthetic-private-key","DATABASE_URL":"synthetic-private-url"}),patch("server.assistant.proposal_postchecks.subprocess.Popen",side_effect=start):
            task=self.task()
            text=run_child(task,PostCheckSettings(timeout_seconds=15))
        result=PostCheckArtifact.model_validate_json(text)
        self.assertEqual(str(result.revision_id),task["revision_id"])
        self.assertEqual(result.board_sha256,task["committed_sha256"])
        self.assertEqual(result.revision,2)
        self.assertEqual(result.phase,"post_commit")
        self.assertEqual({item.analysis for item in result.not_run},{"spice","thermal"})
        for key in ["GEMINI_API_KEY","JWT_SECRET_KEY","DATABASE_URL"]:self.assertTrue(key not in captured)
        raw=json.loads(text);raw["is_valid"]=not raw["is_valid"]
        with self.assertRaises(ValidationError):PostCheckArtifact.model_validate(raw)

    def test_changed_engine_or_corrupt_source_never_produce_a_pass(self):
        task=self.task()
        with patch("server.assistant.proposal_postchecks.subprocess.Popen") as process:
            with self.assertRaises(CheckFailure) as error:run_child({**task,"expected_engine_sha256":"0"*64},PostCheckSettings())
            self.assertTrue(error.exception.permanent)
            process.assert_not_called()
        task["board"]["outline"]["vertices"][0]["x"]=True
        with self.assertRaises(CheckFailure):run_child(task,PostCheckSettings(timeout_seconds=15))

    def test_closed_transport_schemas_match_generated_contracts(self):
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        for name,model in [("edit_proposal_approve",ApprovePreviewRequest),("edit_approval",ApprovalGrant),("edit_proposal_commit",CommitPreviewRequest),("edit_transaction",TransactionResult),("edit_transactions",TransactionPage),("edit_post_checks",PostCheckArtifact)]:
            schema=json.loads((root/(name+".schema.json")).read_text())
            self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**model.model_json_schema()})
            Draft202012Validator.check_schema(schema)
            self.assertFalse(schema["additionalProperties"])
