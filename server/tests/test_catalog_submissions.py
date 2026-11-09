from datetime import datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import uuid

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from server.assistant.catalog_submissions import INPUT,SubmissionStore,SubmissionSettings,SubmissionReceipt,SubmissionDetail,SubmissionPage,SubmissionDismissed
from server.services.session_service import RefreshSessionStore


def value():
    return INPUT.validate_python({"kind":"withdrawal","part_id":str(uuid.uuid4()),"body":{"client_request_id":str(uuid.uuid4()),"expected_revision_id":str(uuid.uuid4()),"reason":"Explicit unexecuted unit control"}})


def row(payload=None):
    payload=payload or value();raw=payload.model_dump_json()
    return SimpleNamespace(owner_user_id=uuid.uuid4(),project_id=uuid.uuid4(),board_id=uuid.uuid4(),client_request_id=payload.body.client_request_id,payload_json=raw,payload_bytes=len(raw.encode()),payload_sha256=hashlib.sha256(raw.encode()).hexdigest(),created_at=datetime.now(timezone.utc),expires_at=datetime.now(timezone.utc)+timedelta(hours=24))


class CatalogSubmissionTests(unittest.TestCase):
    def test_input_contract_limits_and_closed_receipt(self):
        with self.assertRaises(ValidationError):SubmissionSettings(retention_hours=169)
        with self.assertRaises(ValidationError):SubmissionSettings(user_records=0)
        with self.assertRaises(ValidationError):SubmissionReceipt(payload_sha256="bad")
        with self.assertRaises(ValidationError):SubmissionReceipt(payload_sha256="a"*64,owner_user_id=str(uuid.uuid4()))
        data=value().model_dump(mode="json");data["kind"]="board_commit"
        with self.assertRaises(ValidationError):INPUT.validate_python(data)

    def test_payload_binding_checks_fail_closed(self):
        store=SubmissionStore(Mock());stored=row()
        self.assertEqual(store.input(stored).body.client_request_id,stored.client_request_id)
        for change in [{"payload_bytes":1},{"payload_sha256":"0"*64},{"client_request_id":uuid.uuid4()}]:
            broken=SimpleNamespace(**{**vars(stored),**change})
            with self.assertRaises(HTTPException) as error:store.input(broken)
            self.assertEqual(error.exception.status_code,500)

    def test_wrong_receipt_cannot_execute_or_dismiss(self):
        store=SubmissionStore(Mock());stored=row();store.owned=Mock(return_value=stored)
        for operation in [store.execute,store.dismiss]:
            with self.assertRaises(HTTPException) as error:operation(stored.board_id,stored.owner_user_id,stored.client_request_id,SubmissionReceipt(payload_sha256="0"*64))
            self.assertEqual(error.exception.status_code,409)
        store.db.delete.assert_not_called();store.db.commit.assert_not_called()

    def test_recorded_result_never_executes_the_command_again(self):
        store=SubmissionStore(Mock());stored=row();store.owned=Mock(return_value=stored);store.result=Mock(return_value={"recorded":"original"})
        store.catalog.withdraw=Mock()
        self.assertEqual(store.execute(stored.board_id,stored.owner_user_id,stored.client_request_id,SubmissionReceipt(payload_sha256=stored.payload_sha256)),{"recorded":"original"})
        store.catalog.withdraw.assert_not_called()

    def test_definitive_rejection_rolls_back_and_removes_only_unrecorded_copy(self):
        store=SubmissionStore(Mock());stored=row();store.owned=Mock(return_value=stored);store.result=Mock(return_value=None)
        store.catalog.withdraw=Mock(side_effect=HTTPException(409,"stale"))
        with self.assertRaises(HTTPException):store.execute(stored.board_id,stored.owner_user_id,stored.client_request_id,SubmissionReceipt(payload_sha256=stored.payload_sha256))
        store.db.rollback.assert_called_once();store.db.delete.assert_called_once_with(stored);store.db.commit.assert_called_once()
        # A concurrent successful identical request must survive that rejection.
        store.db.reset_mock();store.result.side_effect=[None,{"recorded":"concurrent"}]
        self.assertEqual(store.execute(stored.board_id,stored.owner_user_id,stored.client_request_id,SubmissionReceipt(payload_sha256=stored.payload_sha256)),{"recorded":"concurrent"})
        store.db.delete.assert_not_called()

    def test_uncertain_failure_keeps_recovery_copy(self):
        store=SubmissionStore(Mock());stored=row();store.owned=Mock(return_value=stored);store.result=Mock(return_value=None)
        store.catalog.withdraw=Mock(side_effect=HTTPException(503,"unavailable"))
        with self.assertRaises(HTTPException):store.execute(stored.board_id,stored.owner_user_id,stored.client_request_id,SubmissionReceipt(payload_sha256=stored.payload_sha256))
        store.db.delete.assert_not_called();store.db.commit.assert_not_called()

    def test_logout_revoke_atomically_returns_owner_without_exposing_token(self):
        user=uuid.uuid4();redis=Mock();redis.getdel.return_value=str(user).encode()
        store=RefreshSessionStore(redis)
        self.assertEqual(store.revoke("unpersisted-unit-token"),user)
        key=redis.getdel.call_args.args[0]
        self.assertTrue(key.startswith("pcb:session:"));self.assertNotIn("unpersisted-unit-token",key)
        redis.getdel.return_value=None;self.assertIsNone(store.revoke("unit-missing"))
        redis.getdel.return_value=b"invalid";self.assertIsNone(store.revoke("unit-corrupt"))

    def test_public_generated_schemas_and_no_payload_in_summary(self):
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        for name,model in [("catalog_submission_receipt",SubmissionReceipt),("catalog_submission_detail",SubmissionDetail),("catalog_submission_page",SubmissionPage),("catalog_submission_dismissed",SubmissionDismissed)]:
            mode="validation" if name.endswith("receipt") else "serialization"
            schema=json.loads((root/(name+".schema.json")).read_text())
            self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**model.model_json_schema(mode=mode,by_alias=True)})
            Draft202012Validator.check_schema(schema)
        schema=json.loads((root/"catalog_submission_input.schema.json").read_text())
        Draft202012Validator(schema).validate(value().model_dump(mode="json"))
        self.assertNotIn("input_json",SubmissionPage.model_json_schema()["$defs"]["SubmissionSummary"]["properties"])


if __name__=="__main__":unittest.main()
