from datetime import date
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import Mock, patch

from fastapi import HTTPException

from server.assistant.quotas import reserve, settle


class AssistantQuotaTests(unittest.TestCase):
    def test_reservation_locks_both_scopes_before_work_is_enqueued(self):
        db = Mock()
        user = SimpleNamespace(used_tokens=0, reserved_tokens=0)
        project = SimpleNamespace(used_tokens=0, reserved_tokens=0)
        db.scalar.side_effect = [project, user]
        message = SimpleNamespace()
        reserve(db, message, uuid.uuid4(), uuid.uuid4())
        self.assertGreater(message.reserved_tokens, 0)
        self.assertEqual(user.reserved_tokens, message.reserved_tokens)
        self.assertEqual(project.reserved_tokens, message.reserved_tokens)
        self.assertEqual(db.execute.call_count, 2)

    def test_daily_limit_rejects_before_model_work(self):
        db = Mock()
        db.scalar.return_value = SimpleNamespace(used_tokens=10**10, reserved_tokens=0)
        with self.assertRaises(HTTPException) as error:
            reserve(db, SimpleNamespace(), uuid.uuid4(), uuid.uuid4())
        self.assertEqual(error.exception.status_code, 429)
        self.assertIn("Retry-After", error.exception.headers)

    def test_settlement_releases_unused_reservation_and_charges_actual_usage(self):
        rows = [SimpleNamespace(used_tokens=5, reserved_tokens=200), SimpleNamespace(used_tokens=5, reserved_tokens=200)]
        db = Mock()
        db.scalar.side_effect = rows
        message = SimpleNamespace(reserved_tokens=200, quota_day=date.today(), quota_project_id=uuid.uuid4(), usage={"total_tokens": 30})
        settle(db, message, uuid.uuid4())
        self.assertEqual(message.reserved_tokens, 0)
        self.assertTrue(all(item.reserved_tokens == 0 and item.used_tokens == 35 for item in rows))
        db.scalar.reset_mock()
        settle(db, message, uuid.uuid4())
        db.scalar.assert_not_called()

    def test_unknown_provider_usage_is_conservatively_charged(self):
        rows = [SimpleNamespace(used_tokens=0, reserved_tokens=200), SimpleNamespace(used_tokens=0, reserved_tokens=200)]
        db = Mock()
        db.scalar.side_effect = rows
        message = SimpleNamespace(reserved_tokens=200, quota_day=date.today(), quota_project_id=uuid.uuid4(), usage={"total_tokens": 0})
        settle(db, message, uuid.uuid4(), uncertain=True)
        self.assertTrue(message.usage["billing_uncertain"])
        self.assertTrue(all(item.used_tokens == 200 for item in rows))
