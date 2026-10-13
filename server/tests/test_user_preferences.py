import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from server.api.routers.auth import get_preferences, update_preferences
from server.schemas.preferences import UpdatePreferencesRequest


class UserPreferencesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.user = SimpleNamespace(user_id=uuid.uuid4())
        self.db = Mock()

    def test_new_account_gets_safe_defaults_without_a_write(self) -> None:
        self.db.get.return_value = None
        self.assertEqual(get_preferences(self.user, self.db), {"theme": None, "save_mode": "auto", "grid_nm": 100_000, "route_angle": "45"})
        self.db.add.assert_not_called()
        self.db.commit.assert_not_called()

    def test_updates_only_the_requested_preference(self) -> None:
        updated = self.db.execute.return_value.mappings.return_value.one
        updated.return_value = {"theme": "light", "save_mode": "manual", "grid_nm": 100_000, "route_angle": "45"}
        result = update_preferences(UpdatePreferencesRequest(save_mode="manual"), self.user, self.db)
        self.assertEqual(result, {"theme": "light", "save_mode": "manual", "grid_nm": 100_000, "route_angle": "45"})
        self.db.commit.assert_called_once()
        self.db.get.assert_not_called()
        statement = self.db.execute.call_args.args[0]
        sql = str(statement.compile(dialect=postgresql.dialect()))
        updates = sql.split("DO UPDATE SET ", 1)[1].split(" RETURNING ", 1)[0]
        self.assertIn("save_mode =", updates)
        self.assertIn("updated_at =", updates)
        self.assertNotIn("theme =", updates)
        self.assertNotIn("grid_nm =", updates)
        self.assertNotIn("route_angle =", updates)

        updated.return_value = {"theme": "light", "save_mode": "manual", "grid_nm": 250_000, "route_angle": "90"}
        result = update_preferences(UpdatePreferencesRequest(grid_nm=250_000, route_angle="90"), self.user, self.db)
        self.assertEqual(result, {"theme": "light", "save_mode": "manual", "grid_nm": 250_000, "route_angle": "90"})

    def test_rejects_empty_null_or_unknown_updates(self) -> None:
        for body in (UpdatePreferencesRequest(), UpdatePreferencesRequest(save_mode=None), UpdatePreferencesRequest(grid_nm=None), UpdatePreferencesRequest(route_angle=None)):
            with self.assertRaises(HTTPException): update_preferences(body, self.user, self.db)
        with self.assertRaises(ValidationError): UpdatePreferencesRequest(save_mode="sometimes")
        for invalid in (999, 10_000_001, 1.5, True):
            with self.assertRaises(ValidationError): UpdatePreferencesRequest(grid_nm=invalid)
        with self.assertRaises(ValidationError): UpdatePreferencesRequest(route_angle="30")
        with self.assertRaises(ValidationError): UpdatePreferencesRequest(unexpected=True)
