from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import unittest
from unittest.mock import Mock
import uuid

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from server.assistant.proposal_store import DismissPreviewRequest, ProposalPage, ProposalReceipt, ProposalSettings, ProposalStore, expire_previews


class ProposalStoreTests(unittest.TestCase):
    def test_retention_worker_import_does_not_require_api_jwt_configuration(self):
        environment={key:value for key,value in os.environ.items() if key.upper() not in {"JWT_SECRET_KEY","DATABASE_URL"}}
        environment.update(SERVER_LOAD_DOTENV="false",DATABASE_URL="postgresql://unused:unused@127.0.0.1:1/unused")
        result=subprocess.run([sys.executable,"-c","import server.jobs.retention_worker"],env=environment,capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_bounded_policy_and_receipt_retention(self):
        self.assertEqual(ProposalSettings().receipt_days,30)
        for value in [{"user_records":True},{"user_bytes":0},{"retention_hours":169},{"retention_hours":48,"receipt_days":1},{"write_rate_limit":121}]:
            with self.subTest(value=value),self.assertRaises(ValidationError):ProposalSettings(**value)
        for limit in [True,0,10001]:
            with self.assertRaises(ValueError):expire_previews(Mock(),limit)

    def test_summaries_do_not_load_or_return_preview_content(self):
        now=datetime.now(timezone.utc)
        row=SimpleNamespace(**{key:uuid.uuid4() for key in ["proposal_id","client_request_id","board_id","project_id","base_revision_id","owner_user_id"]},
            transaction_kind="edit",source_transaction_id=None,base_revision=1,request_sha256="a"*64,base_sha256="b"*64,preview_sha256="c"*64,payload_sha256="d"*64,
            payload_bytes=100,operation_count=1,change_count=2,created_at=now,expires_at=now+timedelta(hours=1),
            receipt_expires_at=now+timedelta(days=30),erasure_reason=None)
        db=Mock();db.scalar.return_value=None
        store=ProposalStore(db)
        for reason,status in [(None,"draft"),("dismissed","dismissed"),("logout","logout"),("expired","expired")]:
            row.erasure_reason=reason
            result=store.summary(row,now)
            self.assertEqual(ProposalReceipt.model_validate(result).status,status)
            self.assertNotIn("payload_json",result)
            self.assertNotIn("intent",result)
        row.erasure_reason=None
        self.assertEqual(store.summary(row,now+timedelta(hours=2))["status"],"expired")

    def test_generated_transport_schemas_match_and_remain_closed(self):
        root=Path(__file__).resolve().parents[2]/"docs/assistant"
        for name,model in [("edit_proposal_receipt",ProposalReceipt),("edit_proposals",ProposalPage),("edit_proposal_dismiss",DismissPreviewRequest)]:
            schema=json.loads((root/(name+".schema.json")).read_text())
            self.assertEqual(schema,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":f"https://daedalus.local/schemas/{name}/1",**model.model_json_schema()})
            Draft202012Validator.check_schema(schema)
            self.assertFalse(schema["additionalProperties"])

    def test_missing_or_erased_artifact_cannot_be_downloaded(self):
        store=ProposalStore(Mock())
        now=datetime.now(timezone.utc)
        for row in [SimpleNamespace(erased_at=now,expires_at=now+timedelta(days=1)),SimpleNamespace(erased_at=None,expires_at=now-timedelta(seconds=1))]:
            with self.assertRaises(HTTPException) as error:store.artifact(row,now)
            self.assertEqual(error.exception.status_code,410)
