from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
import uuid

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from server.assistant.proposal_sources import ModelDraftSource, SOURCE_COLUMNS, require_ready, source_from_row, source_states
from server.assistant.sessions import SessionStore


class ModelSourceTests(unittest.TestCase):
    def source(self):
        return {"session_id":str(uuid.uuid4()),"message_id":str(uuid.uuid4()),"call_id":"actual-call","arguments_sha256":"1"*64,"request_sha256":"2"*64,"model":"verification/no_inference","provider_binding":"3"*64,"consent_generation":1}

    def test_origin_is_closed_complete_typed_metadata_without_authority(self):
        value=self.source();source=ModelDraftSource.model_validate(value)
        self.assertEqual(source.model_dump(mode="json"),value)
        for changed in [{"call_id":" "},{"call_id":"bad\ncall"},{"consent_generation":True},{"consent_generation":0},{"provider_binding":"unknown"},{"approval_token":"forbidden"},{"owner_user_id":str(uuid.uuid4())}]:
            with self.subTest(changed=changed),self.assertRaises(ValidationError):ModelDraftSource.model_validate({**value,**changed})
        self.assertIsNone(source_from_row(SimpleNamespace()))
        with self.assertRaises(HTTPException) as error:source_from_row(SimpleNamespace(source_message_id=uuid.uuid4()))
        self.assertEqual(error.exception.status_code,500)
        row=SimpleNamespace(**{column:getattr(source,key) for key,column in SOURCE_COLUMNS.items()})
        self.assertEqual(source_from_row(row),source)

    def test_generated_source_metadata_schema_matches_the_runtime_contract(self):
        actual=json.loads((Path(__file__).resolve().parents[2]/"docs/assistant/edit_model_source.schema.json").read_text())
        self.assertEqual(actual,{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://daedalus.local/schemas/edit_model_source/1",**ModelDraftSource.model_json_schema()})

    def test_completed_source_needs_a_matching_snapshot_trace_and_actual_reference(self):
        now=datetime.now(timezone.utc);ids=[uuid.uuid4() for _ in range(6)]
        db=Mock();db.execute.return_value=[
            SimpleNamespace(proposal_id=ids[0],status="running",lease_expires_at=now+timedelta(seconds=1),snapshot_ok=True,trace_ok=True,cited=False),
            SimpleNamespace(proposal_id=ids[1],status="completed",lease_expires_at=None,snapshot_ok=True,trace_ok=True,cited=True),
            SimpleNamespace(proposal_id=ids[2],status="completed",lease_expires_at=None,snapshot_ok=True,trace_ok=True,cited=False),
            SimpleNamespace(proposal_id=ids[3],status="completed",lease_expires_at=None,snapshot_ok=False,trace_ok=True,cited=True),
            SimpleNamespace(proposal_id=ids[4],status="completed",lease_expires_at=None,snapshot_ok=True,trace_ok=False,cited=True),
            SimpleNamespace(proposal_id=ids[5],status="running",lease_expires_at=now-timedelta(seconds=1),snapshot_ok=True,trace_ok=True,cited=True)]
        self.assertEqual(list(source_states(db,ids,now).values()),["pending_source","draft",*(["source_unavailable"]*4)])
        query=db.execute.call_args.args[0]
        self.assertEqual(len(query.selected_columns),6)
        sql=str(query.compile(dialect=postgresql.dialect()))
        self.assertIn("LEFT OUTER JOIN assistant_messages",sql);self.assertIn("consent_generation",sql)
        self.assertNotIn("assistant_messages.request,",sql);self.assertNotIn("assistant_tool_runs.result,",sql)

    def test_approval_rejects_pending_and_unavailable_sources_and_allows_ordinary_api_drafts(self):
        now=datetime.now(timezone.utc);row=SimpleNamespace(proposal_id=uuid.uuid4(),**{column:getattr(ModelDraftSource.model_validate(self.source()),key) for key,column in SOURCE_COLUMNS.items()})
        db=Mock()
        for state,status in [("pending_source",409),("source_unavailable",410)]:
            with patch("server.assistant.proposal_sources.source_states",return_value={row.proposal_id:state}),self.assertRaises(HTTPException) as error:require_ready(db,row,now)
            self.assertEqual(error.exception.status_code,status)
        require_ready(db,SimpleNamespace(),now);db.execute.assert_not_called()

    def test_late_usage_publication_cannot_revive_an_expired_conversation(self):
        db=Mock();now=datetime.now(timezone.utc)
        session=SimpleNamespace(session_id=uuid.uuid4(),event_sequence=2,deleted_at=None,expires_at=now-timedelta(seconds=1),retention_days=30)
        original=session.expires_at
        SessionStore(db).publish(session,"usage",{"total_tokens":7})
        self.assertEqual(session.expires_at,original);self.assertEqual(session.event_sequence,3)
        db.add.assert_called_once()
