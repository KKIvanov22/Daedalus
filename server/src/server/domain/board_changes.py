"""Exact JSON fingerprints and complete canonical board change descriptors."""
import hashlib
import json
from typing import Any


def canonical_json(value: Any) -> str:
    """Stable finite UTF-8 JSON; exact integer coordinates remain integers."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def content_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _index(value: Any) -> dict[str, dict] | None:
    # Only treat real identity-bearing collections as entities. Empty collections
    # qualify, but mixed lists and duplicate IDs must remain whole-value changes.
    if not isinstance(value, list):
        return None
    if not all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in value):
        return None
    result = {item["id"]: item for item in value}
    return result if len(result) == len(value) else None


def exact_changes(before: dict, after: dict) -> list[dict]:
    """Compact complete diff, with independently verifiable entity preimages.

    Preserve root fields and collection ordering as well as entity edits. UUID
    entity changes cover dependent terminals, net membership and library rows,
    rather than inferring affected objects from the requested command names.
    """
    changes = []

    def record(path, old, new, *, old_present=True, new_present=True):
        fields = sorted(key for key in set(old) | set(new)
                        if key not in old or key not in new or canonical_json(old[key]) != canonical_json(new[key])) if isinstance(old, dict) and isinstance(new, dict) else []
        changes.append({"path": path, "kind": "added" if not old_present else "removed" if not new_present else "modified",
                        "before_sha256": content_hash(old) if old_present else None,
                        "after_sha256": content_hash(new) if new_present else None,
                        "fields": fields})

    for key in sorted(set(before) | set(after)):
        if key not in before or key not in after:
            record([key], before.get(key), after.get(key), old_present=key in before, new_present=key in after)
            continue
        old, new = before[key], after[key]
        if canonical_json(old) == canonical_json(new):
            continue
        left, right = _index(old), _index(new)
        if left is None or right is None:
            record([key], old, new)
            continue
        for identity in sorted(set(left) | set(right)):
            if identity not in left or identity not in right or canonical_json(left[identity]) != canonical_json(right[identity]):
                record([key, identity], left.get(identity), right.get(identity), old_present=identity in left, new_present=identity in right)
        # Bind exact ordering, including where newly added entities appear.
        if [item["id"] for item in old] != [item["id"] for item in new]:
            record([key, "$order"], [item["id"] for item in old], [item["id"] for item in new])
    return changes
