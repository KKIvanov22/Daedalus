from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import uuid

from sqlalchemy.dialects import postgresql

from server.assistant.turn_locks import lock_turn


class TurnLockTests(unittest.TestCase):
    def test_scope_is_refreshed_in_actor_parent_session_message_order(self):
        user,project,board,session,message=[uuid.uuid4() for _ in range(5)]
        meta=SimpleNamespace(owner_user_id=user,project_id=project,board_id=board,session_id=session)
        rows=[user,project,SimpleNamespace(board_id=board),SimpleNamespace(session_id=session),SimpleNamespace(message_id=message)]
        db=Mock();db.execute.return_value.first.return_value=meta;db.scalar.side_effect=rows
        scope=lock_turn(db,message,owner_user_id=user)
        self.assertEqual((scope.user_id,scope.project_id),(user,project))
        statements=[str(call.args[0].compile(dialect=postgresql.dialect())) for call in db.scalar.call_args_list]
        for sql,table in zip(statements,["users","projects","pcb_boards","assistant_sessions","assistant_messages"]):
            self.assertIn("FROM "+table,sql)
        self.assertTrue(all(sql.endswith("FOR NO KEY UPDATE") for sql in statements[:3]))
        self.assertTrue(all(sql.endswith("FOR UPDATE") for sql in statements[3:]))
        self.assertTrue(all(call.args[0].get_execution_options().get("populate_existing") for call in db.scalar.call_args_list[2:]))
        initial=db.execute.call_args.args[0].compile(dialect=postgresql.dialect())
        self.assertIn(user,initial.params.values());self.assertNotIn("FOR UPDATE",str(initial))
        db.commit.assert_not_called();db.add.assert_not_called()

    def test_disappearing_or_changed_scope_never_returns_partially_locked_rows(self):
        meta=SimpleNamespace(owner_user_id=uuid.uuid4(),project_id=uuid.uuid4(),board_id=uuid.uuid4(),session_id=uuid.uuid4())
        db=Mock();db.execute.return_value.first.return_value=None
        self.assertIsNone(lock_turn(db,uuid.uuid4()));db.scalar.assert_not_called()
        for missing in range(5):
            db=Mock();db.execute.return_value.first.return_value=meta
            db.scalar.side_effect=[object()]*missing+[None]
            self.assertIsNone(lock_turn(db,uuid.uuid4()))
            self.assertEqual(db.scalar.call_count,missing+1)
