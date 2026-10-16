import base64
import hashlib
import hmac
import secrets
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import jwt
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from jwt.exceptions import InvalidTokenError

from server.api.dependencies import get_current_user
from server.services.token_service import TokenService


class TokenServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = SimpleNamespace(jwt_secret_key=secrets.token_urlsafe(48), jwt_algorithm="HS256", access_token_minutes=15)
        self.settings_patch = patch("server.services.token_service.settings", self.settings)
        self.settings_patch.start()
        self.addCleanup(self.settings_patch.stop)
        self.service = TokenService()
        self.user_id = uuid.uuid4()

    def claims(self) -> dict:
        return {"sub": str(self.user_id), "type": "access", "exp": datetime.now(timezone.utc) + timedelta(minutes=15)}

    def assert_unauthorized(self, token: str) -> None:
        db = Mock()
        with self.assertRaises(HTTPException) as rejected:
            get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token), db)
        self.assertEqual(rejected.exception.status_code, 401)
        db.get.assert_not_called()

    def test_access_token_round_trip(self) -> None:
        token = self.service.create_access_token(self.user_id)
        claims = self.service.decode(token, "access")
        self.assertEqual(claims["sub"], str(self.user_id))
        self.assertEqual(claims["type"], "access")
        self.assertGreater(claims["exp"], claims["iat"])

    def test_rejects_expired_token(self) -> None:
        claims = {**self.claims(), "exp": datetime.now(timezone.utc) - timedelta(minutes=1)}
        self.assert_unauthorized(jwt.encode(claims, self.settings.jwt_secret_key, algorithm="HS256"))

    def test_rejects_wrong_signature_and_algorithm(self) -> None:
        for key, algorithm in [(secrets.token_urlsafe(48), "HS256"), (self.settings.jwt_secret_key, "HS512")]:
            with self.subTest(algorithm=algorithm):
                self.assert_unauthorized(jwt.encode(self.claims(), key, algorithm=algorithm))

    def test_rejects_wrong_token_type(self) -> None:
        token = jwt.encode({**self.claims(), "type": "refresh"}, self.settings.jwt_secret_key, algorithm="HS256")
        with self.assertRaises(InvalidTokenError):
            self.service.decode(token, "access")
        self.assert_unauthorized(token)

    def test_malformed_token_and_claim_are_unauthorized(self) -> None:
        for token in ["not.a.jwt", jwt.encode({**self.claims(), "exp": []}, self.settings.jwt_secret_key, algorithm="HS256")]:
            with self.subTest(token_kind="malformed" if token == "not.a.jwt" else "invalid exp"):
                self.assert_unauthorized(token)

    def test_deeply_nested_payload_is_unauthorized(self) -> None:
        # Valid signature, malicious JSON depth: authentication must return 401,
        # rather than leaking a parser RecursionError as an HTTP 500.
        def segment(value: bytes) -> bytes:
            return base64.urlsafe_b64encode(value).rstrip(b"=")

        header = segment(b'{"alg":"HS256","typ":"JWT"}')
        payload = segment(b'{"tree":' + b"[" * 1_100 + b"0" + b"]" * 1_100 + b"}")
        signing_input = header + b"." + payload
        signature = segment(hmac.new(self.settings.jwt_secret_key.encode(), signing_input, hashlib.sha256).digest())
        self.assert_unauthorized((signing_input + b"." + signature).decode())
