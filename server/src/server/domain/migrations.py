"""Explicit canonical-document migrations at the persistence boundary."""
from __future__ import annotations
from copy import deepcopy
from typing import Any

CURRENT_SCHEMA_VERSION = 1

class SchemaMigrationError(ValueError): pass

def migrate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict): raise SchemaMigrationError("Board payload must be an object")
    result = deepcopy(payload); version = result.get("schema_version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1: raise SchemaMigrationError("Board schema version is invalid")
    if version > CURRENT_SCHEMA_VERSION: raise SchemaMigrationError("Board schema version is newer than this server")
    # Each future migration is an isolated vN_to_vN_plus_1 function here.
    result["schema_version"] = CURRENT_SCHEMA_VERSION
    return result
