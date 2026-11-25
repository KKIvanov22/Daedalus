from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import Mock, patch
import uuid

from server.assistant.dcp import AssistantResponse, packet
from server.jobs import assistant_worker


class TurnPublicationTests(unittest.TestCase):
    def fixture(self):
        board_id,user,message_id=uuid.uuid4(),uuid.uuid4(),uuid.uuid4()
        scope=SimpleNamespace(board=SimpleNamespace(board_id=board_id,current_revision=1),
            session=SimpleNamespace(session_id=uuid.uuid4(),owner_user_id=user,board_id=board_id,deleted_at=None,expires_at=None,retention_days=None,event_sequence=0),
            message=SimpleNamespace(message_id=message_id,status="running",board_revision_id=uuid.uuid4(),cancel_requested=False,usage={},response=None,lease_expires_at=datetime.now(timezone.utc)+timedelta(minutes=5)))
        response=AssistantResponse(board_id=str(board_id),rev=1,answer_markdown="Unit fixture; no inference ran.",certainty="insufficient_evidence",evidence_ids=[],highlights=[],actions=[],limitations=["No model or analysis was run"],proposal_id=None)
        return message_id,scope,response

    def test_completed_answer_and_quota_settlement_follow_locked_scope(self):
        identifier,scope,response=self.fixture();db=Mock();db.get.return_value=SimpleNamespace(board_id=scope.board.board_id,revision=1)
        db.scalar.return_value=datetime.now(timezone.utc)
        with patch.object(assistant_worker,"SessionLocal") as connection,patch.object(assistant_worker,"lock_turn",return_value=scope) as locked,patch.object(assistant_worker,"settle") as settle,patch.object(assistant_worker.SessionStore,"publish") as publish:
            connection.return_value.__enter__.return_value=db
            assistant_worker.finish(identifier,response=response,usage={"total_tokens":123})
            locked.assert_called_once_with(db,identifier)
            self.assertEqual(scope.message.status,"completed");self.assertEqual(scope.message.response,packet(response))
            self.assertEqual(scope.message.usage,{"total_tokens":123});self.assertIsNone(scope.message.lease_expires_at)
            settle.assert_called_once_with(db,scope.message,scope.session.owner_user_id,uncertain=False)
            self.assertEqual(publish.call_args.args[1],"completed");db.commit.assert_called_once()

    def test_same_numbered_revision_of_another_board_cannot_publish(self):
        identifier,scope,response=self.fixture();db=Mock();db.get.return_value=SimpleNamespace(board_id=uuid.uuid4(),revision=1)
        with patch.object(assistant_worker,"SessionLocal") as connection,patch.object(assistant_worker,"lock_turn",return_value=scope),patch.object(assistant_worker,"settle"),patch.object(assistant_worker.SessionStore,"publish") as publish:
            connection.return_value.__enter__.return_value=db
            assistant_worker.finish(identifier,response=response)
            self.assertEqual(scope.message.status,"stale");self.assertEqual(scope.message.error_code,"stale_revision")
            self.assertIsNone(scope.message.response);self.assertEqual(publish.call_args.args[1],"stale")

    def test_expired_lease_cannot_publish_and_is_settled_as_uncertain(self):
        identifier,scope,response=self.fixture();scope.message.lease_expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)
        db=Mock();db.get.return_value=SimpleNamespace(board_id=scope.board.board_id,revision=1);db.scalar.return_value=datetime.now(timezone.utc)
        with patch.object(assistant_worker,"SessionLocal") as connection,patch.object(assistant_worker,"lock_turn",return_value=scope),patch.object(assistant_worker,"settle") as settle:
            connection.return_value.__enter__.return_value=db
            assistant_worker.finish(identifier,response=response)
            self.assertEqual(scope.message.status,"failed");self.assertEqual(scope.message.error_code,"worker_lease_expired");self.assertIsNone(scope.message.response)
            settle.assert_called_once_with(db,scope.message,scope.session.owner_user_id,uncertain=True)

    def test_heartbeat_locks_and_rechecks_the_message_before_renewal(self):
        from server.assistant.orchestrator import TurnError
        from sqlalchemy.dialects import postgresql
        identifier,scope,_=self.fixture();scope.message.session_id=uuid.uuid4();scope.session.session_id=scope.message.session_id;scope.session.provider_consent=True
        scope.message.lease_expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)
        db=Mock();db.get.return_value=scope.session;db.scalar.side_effect=[scope.message,datetime.now(timezone.utc)]
        with patch.object(assistant_worker,"SessionLocal") as connection,patch.object(assistant_worker.SessionStore,"owned",return_value=scope.session):
            connection.return_value.__enter__.return_value=db
            with self.assertRaises(TurnError) as error:assistant_worker.control(identifier,heartbeat=True)
            self.assertEqual(error.exception.code,"worker_lease_expired");db.commit.assert_not_called()
            self.assertTrue(str(db.scalar.call_args_list[0].args[0].compile(dialect=postgresql.dialect())).endswith("FOR UPDATE"))

    def test_control_refuses_a_cross_board_revision_before_more_tools(self):
        from server.assistant.orchestrator import TurnError
        identifier,scope,_=self.fixture();scope.message.session_id=uuid.uuid4();scope.session.session_id=scope.message.session_id;scope.session.provider_consent=True
        db=Mock();db.get.side_effect=[scope.message,scope.session,SimpleNamespace(board_id=uuid.uuid4(),revision=1),scope.board]
        db.scalar.return_value=datetime.now(timezone.utc)
        with patch.object(assistant_worker,"SessionLocal") as connection,patch.object(assistant_worker.SessionStore,"owned",return_value=scope.session):
            connection.return_value.__enter__.return_value=db
            with self.assertRaises(TurnError) as error:assistant_worker.control(identifier)
            self.assertEqual(error.exception.code,"stale_revision");db.commit.assert_not_called()

    def test_missing_scope_and_terminal_turns_cannot_publish_again(self):
        identifier,scope,response=self.fixture()
        for locked_scope in [None,scope]:
            scope.message.status="cancelled";db=Mock()
            with patch.object(assistant_worker,"SessionLocal") as connection,patch.object(assistant_worker,"lock_turn",return_value=locked_scope),patch.object(assistant_worker.SessionStore,"publish") as publish:
                connection.return_value.__enter__.return_value=db
                assistant_worker.finish(identifier,response=response)
                publish.assert_not_called();db.commit.assert_not_called();db.get.assert_not_called()
