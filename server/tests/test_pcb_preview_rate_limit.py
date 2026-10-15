import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException, Response

from server.api.routers.pcb import preview_board, preview_rate_cost
from server.core.config import settings
from server.schemas.pcb import BoardOperation, PreviewBoardRequest
from server.services.rate_limit_service import RateLimitExceeded, RateLimiter


class FakeRedis:
    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.expirations: dict[str, int] = {}

    def eval(self, script: str, key_count: int, key: str, expiry: str, cost: str) -> int:
        assert key_count == 1 and "INCRBY" in script
        self.counts[key] = self.counts.get(key, 0) + int(cost)
        if self.counts[key] == int(cost):
            self.expirations[key] = int(expiry)
        return self.counts[key]


class PreviewRateLimitTests(unittest.TestCase):
    def test_preview_cost_scales_with_work(self) -> None:
        self.assertEqual([preview_rate_cost(count) for count in (0, 1, 100, 101, 10_000)], [1, 1, 1, 2, 100])

    def test_weighted_redis_budget_is_atomic_and_subject_scoped(self) -> None:
        redis = FakeRedis()
        limiter = RateLimiter(redis)
        options = {"namespace": "pcb:preview", "subject": "user-a", "limit": 5, "window_seconds": 60}
        with patch("server.services.rate_limit_service.datetime") as clock:
            clock.now.return_value = datetime(2026, 10, 15, 12, 0, 1, tzinfo=timezone.utc)
            self.assertEqual(limiter.check(**options, cost=2).remaining, 3)
            self.assertEqual(limiter.check(**options, cost=3).remaining, 0)
            with self.assertRaises(RateLimitExceeded) as failure:
                limiter.check(**options, cost=1)
            self.assertEqual(failure.exception.retry_after_seconds, 59)
            self.assertEqual(limiter.check(**{**options, "subject": "user-b"}, cost=1).remaining, 4)
        self.assertEqual(len(redis.expirations), 2)
        self.assertTrue(all("user-a" not in key and "user-b" not in key for key in redis.counts))
        with self.assertRaises(ValueError):
            limiter.check(**options, cost=0)

    def test_exhausted_preview_does_not_run_expensive_analysis(self) -> None:
        board_id = uuid.uuid4()
        user = SimpleNamespace(user_id=uuid.uuid4())
        operation = BoardOperation(operation_id=uuid.uuid4(), type="create_net", payload={"net_id": str(uuid.uuid4()), "name": "N"})
        body = PreviewBoardRequest(base_revision_id=uuid.uuid4(), operations=[operation] * 101)
        limiter = Mock()
        limiter.check.side_effect = RateLimitExceeded(17)
        with patch("server.api.routers.pcb.PcbService") as service_type:
            service_type.return_value.board_for_owner.return_value = object()
            with self.assertRaises(HTTPException) as failure:
                preview_board(board_id, body, Response(), user, object(), limiter)
            self.assertEqual(failure.exception.status_code, 429)
            self.assertEqual(failure.exception.headers["Retry-After"], "17")
            service_type.return_value.preview.assert_not_called()
            limiter.check.assert_called_once_with(
                namespace="pcb:preview", subject=str(user.user_id),
                limit=settings.pcb_preview_rate_limit,
                window_seconds=settings.pcb_preview_rate_window_seconds,
                cost=2,
            )

    def test_foreign_board_is_not_disclosed_or_charged(self) -> None:
        limiter = Mock()
        with patch("server.api.routers.pcb.PcbService") as service_type:
            service_type.return_value.board_for_owner.return_value = None
            with self.assertRaises(HTTPException) as failure:
                preview_board(uuid.uuid4(), PreviewBoardRequest(base_revision_id=uuid.uuid4(), operations=[]), Response(), SimpleNamespace(user_id=uuid.uuid4()), object(), limiter)
            self.assertEqual(failure.exception.status_code, 404)
            limiter.check.assert_not_called()
