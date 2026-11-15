import unittest
import uuid
from datetime import timedelta
from unittest.mock import Mock, patch
from types import SimpleNamespace

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from server.api.routers.assistant import MessageRequest
from server.assistant.sessions import SessionStore, cancel_owner_turns, digest
from server.assistant.retention_policy import now
from server.models import AssistantMessage


class AssistantSessionTests(unittest.TestCase):
    def test_changing_provider_requires_new_consent_for_its_exact_recipient(self):
        db = Mock()
        store = SessionStore(db)
        session = SimpleNamespace(provider_consent=True, provider_binding="old-recipient")
        with patch.object(store, "owned", return_value=session), patch("server.assistant.sessions.configured_binding", return_value="new-recipient"):
            with self.assertRaises(HTTPException) as error:
                store.consent(uuid.uuid4(), uuid.uuid4(), True, "old-recipient")
            self.assertEqual(error.exception.status_code, 409)
            self.assertEqual(session.provider_binding, "old-recipient")
            db.commit.assert_not_called()

    def test_revoked_provider_consent_stops_worker_before_further_board_reads(self):
        from server.jobs.assistant_worker import control
        from server.assistant.orchestrator import TurnError
        db = Mock()
        db.get.side_effect = [SimpleNamespace(status="running", session_id=uuid.uuid4()), SimpleNamespace(provider_consent=False, deleted_at=None, expires_at=None)]
        with patch("server.jobs.assistant_worker.SessionLocal") as connection:
            connection.return_value.__enter__.return_value = db
            with self.assertRaises(TurnError) as error:
                control(uuid.uuid4())
            self.assertEqual(error.exception.code, "provider_consent_required")
            self.assertEqual(db.get.call_count, 2)

    def test_request_digest_is_order_independent_and_input_sensitive(self):
        self.assertEqual(digest({"a": 1, "b": [2, 3]}), digest({"b": [2, 3], "a": 1}))
        self.assertNotEqual(digest({"a": [1, 2]}), digest({"a": [2, 1]}))

    def test_blank_and_oversized_messages_rejected(self):
        for text in ("   ", "x" * 16001):
            with self.assertRaises(ValidationError):
                MessageRequest(client_request_id=uuid.uuid4(), expected_rev=1, text=text)

    def test_duplicate_request_returns_original_before_staleness_checks(self):
        request = MessageRequest(client_request_id=uuid.uuid4(), expected_rev=1, text="inspect")
        existing = SimpleNamespace(request_hash=digest(request.model_dump(mode="json")))
        db = Mock()
        db.scalar.return_value = existing
        store = SessionStore(db)
        with patch.object(store, "owned", return_value=object()), patch("server.assistant.sessions.PcbService") as boards:
            self.assertIs(store.enqueue(uuid.uuid4(), uuid.uuid4(), request), existing)
            boards.assert_not_called()
            db.add.assert_not_called()
        existing.request_hash = "different"
        with patch.object(store, "owned", return_value=object()):
            with self.assertRaises(HTTPException) as error:
                store.enqueue(uuid.uuid4(), uuid.uuid4(), request)
            self.assertEqual(error.exception.status_code, 409)

    def test_single_active_turn_is_enforced_by_partial_unique_index(self):
        index = next(index for index in AssistantMessage.__table__.indexes if index.name == "uq_assistant_active_turn")
        from sqlalchemy.schema import CreateIndex
        statement = str(CreateIndex(index).compile(dialect=postgresql.dialect()))
        self.assertIn("UNIQUE INDEX", statement)
        self.assertIn("status IN ('pending','running')", statement)

    def test_enqueue_serializes_the_actor_before_taking_a_session(self):
        request=MessageRequest(client_request_id=uuid.uuid4(),expected_rev=1,text="inspect")
        db=Mock();db.scalar.return_value=SimpleNamespace(request_hash=digest(request.model_dump(mode="json")))
        store=SessionStore(db)
        def owned(*args,**kwargs):
            sql=str(db.scalar.call_args_list[0].args[0].compile(dialect=postgresql.dialect()))
            self.assertIn("FROM users",sql);self.assertTrue(sql.endswith("FOR NO KEY UPDATE"))
            return object()
        with patch.object(store,"owned",side_effect=owned):store.enqueue(uuid.uuid4(),uuid.uuid4(),request)

    def test_logout_cancels_queued_and_running_turns_without_reviving_expired_sessions(self):
        user=uuid.uuid4();instant=now()
        sessions=[SimpleNamespace(session_id=uuid.uuid4(),deleted_at=None,expires_at=instant+timedelta(days=1)),
            SimpleNamespace(session_id=uuid.uuid4(),deleted_at=None,expires_at=instant-timedelta(days=1))]
        messages=[SimpleNamespace(message_id=uuid.uuid4(),status="pending",cancel_requested=False),
            SimpleNamespace(message_id=uuid.uuid4(),status="running",cancel_requested=False)]
        db=Mock();db.scalars.return_value=sessions;db.scalar.side_effect=messages
        with patch("server.assistant.sessions.settle") as settle,patch.object(SessionStore,"publish") as publish:
            self.assertEqual(cancel_owner_turns(db,user),2)
            self.assertTrue(all(message.cancel_requested for message in messages))
            self.assertEqual([message.status for message in messages],["cancelled","running"])
            settle.assert_called_once_with(db,messages[0],user)
            publish.assert_called_once();self.assertIs(publish.call_args.args[0],sessions[0])
            self.assertEqual(publish.call_args.args[2]["reason"],"logout")
            db.commit.assert_not_called();db.flush.assert_called_once()

    def test_session_owner_query_locks_only_session_and_refreshes_state(self):
        db = Mock()
        db.scalar.return_value = object()
        SessionStore(db).owned(uuid.uuid4(), uuid.uuid4(), lock=True)
        query = db.scalar.call_args.args[0]
        statement = str(query.compile(dialect=postgresql.dialect()))
        self.assertIn("FOR UPDATE OF assistant_sessions", statement)
        self.assertIn("owner_user_id", statement)
        self.assertTrue(query.get_execution_options()["populate_existing"])

    def test_cancel_running_turn_requests_cooperative_cancellation(self):
        db = Mock()
        message = SimpleNamespace(status="running", message_id=uuid.uuid4(), cancel_requested=False)
        db.scalar.return_value = message
        store = SessionStore(db)
        with patch.object(store, "owned", return_value=object()), patch.object(store, "publish") as publish:
            store.cancel(uuid.uuid4(), uuid.uuid4())
            self.assertTrue(message.cancel_requested)
            self.assertEqual(message.status, "running")
            self.assertEqual(publish.call_args.args[1], "cancel_requested")
            db.commit.assert_called_once()
