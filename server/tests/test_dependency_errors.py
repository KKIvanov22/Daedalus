import unittest
from unittest.mock import Mock

from fastapi import FastAPI, HTTPException
import httpx
from redis.exceptions import RedisError, TimeoutError

from server.api.dependency_errors import redis_unavailable
from server.services.rate_limit_service import RateLimitExceeded, RateLimiter


class DependencyErrorTests(unittest.IsolatedAsyncioTestCase):
    def app(self, redis):
        app = FastAPI()
        app.add_exception_handler(RedisError, redis_unavailable)
        self.admitted = False

        @app.get("/guarded")
        def guarded():
            try:
                RateLimiter(redis).check(namespace="qa", subject="owned-user", limit=10, window_seconds=60)
            except RateLimitExceeded as error:
                raise HTTPException(429, "Request limit exceeded", headers={"Retry-After": str(error.retry_after_seconds)}) from error
            self.admitted = True
            return {"admitted": True}

        return app

    async def test_real_request_admission_path_returns_sanitized_503_without_allowing_work(self):
        redis = Mock()
        redis.eval.side_effect = TimeoutError("private-redis-diagnostic")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app(redis)), base_url="http://test") as client:
            response = await client.get("/guarded")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["retry-after"], "5")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("private-redis-diagnostic", response.text)
        self.assertFalse(self.admitted)

    async def test_exhausted_quota_remains_429_and_success_still_requires_a_verified_counter(self):
        redis = Mock()
        redis.eval.return_value = 11
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app(redis)), base_url="http://test") as client:
            self.assertEqual((await client.get("/guarded")).status_code, 429)
        self.assertFalse(self.admitted)
        redis.eval.return_value = 1
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app(redis)), base_url="http://test") as client:
            self.assertEqual((await client.get("/guarded")).status_code, 200)
        self.assertTrue(self.admitted)


if __name__ == "__main__":
    unittest.main()
