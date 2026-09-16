import unittest
from server.domain.migrations import SchemaMigrationError, migrate_payload

class MigrationTests(unittest.TestCase):
    def test_legacy_v1_payload_gets_explicit_version_without_mutation(self):
        payload = {"name": "legacy"}; migrated = migrate_payload(payload)
        self.assertEqual(migrated["schema_version"], 1); self.assertNotIn("schema_version", payload)

    def test_rejects_future_schema(self):
        with self.assertRaises(SchemaMigrationError): migrate_payload({"schema_version": 2})
