"""Bounded process-local cache for immutable, authorized board projections."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock, RLock
from typing import Callable
import uuid

from .context import BoardProjection


@dataclass(slots=True)
class _BuildGate:
    lock: Lock
    users: int = 0


class RevisionProjectionCache:
    """Keep recent projections by immutable revision within an estimated byte cap."""

    def __init__(self, maximum_bytes: int):
        if type(maximum_bytes) is not int or maximum_bytes < 0:
            raise ValueError("maximum_bytes must be a nonnegative integer")
        self.maximum_bytes = maximum_bytes
        self._items: OrderedDict[tuple[uuid.UUID, uuid.UUID], tuple[BoardProjection, int]] = OrderedDict()
        self._building: dict[tuple[uuid.UUID, uuid.UUID], _BuildGate] = {}
        self._size_bytes = 0
        self._lock = RLock()

    def get_or_build(self, board_id: uuid.UUID, revision_id: uuid.UUID,
                     loader: Callable[[], tuple[BoardProjection, int]]) -> BoardProjection:
        if self.maximum_bytes == 0:
            return loader()[0]
        key = (board_id, revision_id)
        with self._lock:
            cached = self._items.get(key)
            if cached is not None:
                self._items.move_to_end(key)
                return cached[0]
            gate = self._building.get(key)
            if gate is None:
                gate = _BuildGate(Lock())
                self._building[key] = gate
            gate.users += 1

        try:
            with gate.lock:
                with self._lock:
                    cached = self._items.get(key)
                    if cached is not None:
                        self._items.move_to_end(key)
                        return cached[0]

                projection, estimated_bytes = loader()
                if type(estimated_bytes) is not int or estimated_bytes < 0:
                    raise ValueError("projection size estimate must be a nonnegative integer")
                if estimated_bytes <= self.maximum_bytes:
                    with self._lock:
                        # A board can have only one current revision. Drop older cached
                        # revisions as soon as the new immutable snapshot is admitted.
                        for old_key in [item for item in self._items if item[0] == board_id and item != key]:
                            _, old_size = self._items.pop(old_key)
                            self._size_bytes -= old_size
                        while self._items and self._size_bytes + estimated_bytes > self.maximum_bytes:
                            _, (_, old_size) = self._items.popitem(last=False)
                            self._size_bytes -= old_size
                        self._items[key] = (projection, estimated_bytes)
                        self._size_bytes += estimated_bytes
                return projection
        finally:
            with self._lock:
                gate.users -= 1
                if gate.users == 0 and self._building.get(key) is gate:
                    del self._building[key]

    @property
    def estimated_bytes(self) -> int:
        with self._lock:
            return self._size_bytes

    @property
    def entries(self) -> int:
        with self._lock:
            return len(self._items)
