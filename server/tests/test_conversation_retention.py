from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch
import uuid

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from server.api.routers.assistant import ConversationDeletionRequest, ConversationRetentionRequest
from server.assistant.conversation_retention import RetentionStore
from server.assistant.retention_policy import RetentionSettings, touch, unavailable
from server.models import AssistantSession


class ConversationRetentionTests(unittest.TestCase):
    def test_policy_is_bounded_configurable_and_not_provider_dependent(self):
        self.assertEqual(RetentionSettings(default_days=7, max_days=30).public(), {"default_days": 7, "max_days": 30})
        for fields in ({"default_days": 0}, {"default_days": 31, "max_days": 30}, {"max_days": 3651}, {"message_batch": True}, {"cleanup_batch": 0}, {"interval_seconds": 0}):
            with self.assertRaises(ValidationError):
                RetentionSettings(**fields)
        with patch.dict(os.environ, {"ASSISTANT_RETENTION_DEFAULT_DAYS": "7", "ASSISTANT_RETENTION_MAX_DAYS": "30"}):
            self.assertEqual(RetentionSettings.from_environment().default_days, 7)

    def test_requests_reject_implicit_acknowledgement_and_coerced_periods(self):
        for value in (False, "true", 1, None):
            with self.assertRaises(ValidationError):
                ConversationDeletionRequest(acknowledge=value)
        self.assertTrue(ConversationDeletionRequest(acknowledge=True).acknowledge)
        for value in (False, "30", 0, 3651, 1.5):
            with self.assertRaises(ValidationError):
                ConversationRetentionRequest(days=value)
        store = RetentionStore(Mock(), RetentionSettings(default_days=7, max_days=30))
        with self.assertRaises(HTTPException) as error:
            store.set_policy(uuid.uuid4(), uuid.uuid4(), 31)
        self.assertEqual(error.exception.status_code, 422)

    def test_only_actual_activity_moves_live_deadlines_and_legacy_is_not_implicitly_expired(self):
        instant = datetime.now(timezone.utc)
        session = SimpleNamespace(retention_days=7, expires_at=instant+timedelta(days=1), deleted_at=None, updated_at=instant)
        touch(session, instant)
        self.assertEqual(session.expires_at, instant+timedelta(days=7))
        session.expires_at = instant-timedelta(seconds=1)
        before = session.expires_at
        self.assertTrue(unavailable(session, instant))
        touch(session, instant)
        self.assertEqual(session.expires_at, before)
        session.expires_at, session.deleted_at = instant+timedelta(days=7), instant
        touch(session, instant+timedelta(seconds=1))
        self.assertEqual(session.expires_at, instant+timedelta(days=7))
        session.retention_days, session.expires_at, session.deleted_at = None, None, None
        touch(session, instant)
        self.assertFalse(unavailable(session, instant))
        self.assertIsNone(session.expires_at)

    def test_owner_reads_hide_tombstones_and_expiry_but_deletion_retry_remains_owned(self):
        db = Mock()
        store = RetentionStore(db)
        store._owned(uuid.uuid4(), uuid.uuid4())
        query = db.scalar.call_args.args[0]
        text = str(query.compile(dialect=postgresql.dialect()))
        self.assertIn("assistant_sessions.deleted_at IS NULL", text)
        self.assertIn("assistant_sessions.expires_at > now()", text)
        self.assertIn("projects.owner_user_id", text)
        self.assertIn("FOR UPDATE OF assistant_sessions", text)
        store._owned(uuid.uuid4(), uuid.uuid4(), include_deleted=True)
        text = str(db.scalar.call_args.args[0].compile(dialect=postgresql.dialect()))
        self.assertNotIn("deleted_at IS NULL", text)
        self.assertIn("projects.owner_user_id", text)

    def test_cleanup_locks_parents_and_session_without_waiting_and_skips_live_data(self):
        db = Mock()
        db.execute.return_value.first.return_value = SimpleNamespace(board_id=uuid.uuid4(), project_id=uuid.uuid4())
        session = SimpleNamespace(deleted_at=None, expires_at=datetime.now(timezone.utc)+timedelta(days=1), cleanup_after=None)
        db.scalar.side_effect = [uuid.uuid4(), uuid.uuid4(), session]
        self.assertEqual(RetentionStore(db).process(uuid.uuid4()), {"skipped": 1})
        for call in db.scalar.call_args_list:
            self.assertIn("SKIP LOCKED", str(call.args[0].compile(dialect=postgresql.dialect())))
        db.rollback.assert_called_once()
        db.commit.assert_not_called()

    def test_cancelled_usage_is_recorded_without_permitting_more_tool_output(self):
        from server.jobs.assistant_worker import update
        from server.assistant.orchestrator import TurnError
        db = Mock()
        message = SimpleNamespace(status="running", session_id=uuid.uuid4(), cancel_requested=True, usage={"provider_inflight": True})
        session = AssistantSession(session_id=message.session_id, board_id=uuid.uuid4(), owner_user_id=uuid.uuid4(), event_sequence=0, deleted_at=datetime.now(timezone.utc))
        db.get.return_value, db.scalar.return_value = message, session
        usage = {"total_tokens": 17, "input_tokens": 10, "output_tokens": 7}
        with patch("server.jobs.assistant_worker.SessionLocal") as connection:
            connection.return_value.__enter__.return_value = db
            update(uuid.uuid4(), "usage", usage)
            self.assertEqual(message.usage, usage)
            db.commit.assert_called_once()
            with self.assertRaises(TurnError) as error:
                update(uuid.uuid4(), "tool_started", {"tool": "get_component"})
            self.assertEqual(error.exception.code, "cancelled")

    def test_cleanup_imports_without_inference_or_authentication_secrets(self):
        allowed = {"PATH", "SYSTEMROOT", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"}
        env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
        env.update(DATABASE_URL="postgresql+psycopg://test:test@127.0.0.1/test", SERVER_LOAD_DOTENV="false")
        result = subprocess.run([sys.executable, "-c", "import server.jobs.retention_worker; print('isolated import passed')"], env=env, cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("isolated import passed", result.stdout)
