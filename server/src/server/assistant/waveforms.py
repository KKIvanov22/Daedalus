"""Bounded, extrema-preserving views over full immutable solver samples.

Each signal has its own point budget. Never feed downsampled values back into
calculations; min/max/mean/RMS use the complete requested window.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from itertools import chain
import math
from typing import Sequence


def waveform_window(axis: Sequence[float], values: Sequence[float], *, start: float, stop: float, max_points: int = 500) -> dict:
    if type(max_points) is not int or not 4 <= max_points <= 10000:
        raise ValueError("Point budget must be between 4 and 10000")
    if len(axis) != len(values) or not axis or len(axis) > 1000000:
        raise ValueError("Waveform needs 1 to 1000000 paired samples")
    if not all(math.isfinite(item) for item in chain(axis, values, (start, stop))):
        raise ValueError("Waveform samples and window bounds must be finite")
    if any(axis[index] <= axis[index-1] for index in range(1, len(axis))):
        raise ValueError("Waveform axis must be strictly increasing")
    if start > stop:
        raise ValueError("Window start must precede stop")
    left, right = bisect_left(axis, start), bisect_right(axis, stop)
    if left == right:
        return {"points": [], "samples_in_window": 0, "downsampled": False, "summary": None, "requested_window": [start, stop]}
    count = right-left
    selected = {left, right-1}
    if count <= max_points:
        selected.update(range(left, right))
    else:
        # Reserve endpoints; each disjoint bucket contributes its exact min/max.
        # Picking actual sample indices preserves time and both spike polarities.
        buckets = (max_points-2)//2
        interior = count-2
        for bucket in range(buckets):
            begin = left+1 + bucket*interior//buckets
            end = left+1 + (bucket+1)*interior//buckets
            selected.add(min(range(begin, end), key=values.__getitem__))
            selected.add(max(range(begin, end), key=values.__getitem__))
    minimum = min(range(left, right), key=values.__getitem__)
    maximum = max(range(left, right), key=values.__getitem__)
    # Scaling prevents intermediate square overflow for finite solver outputs.
    scale = max(abs(values[minimum]), abs(values[maximum]))
    rms = scale*math.sqrt(math.fsum((values[index]/scale)**2 for index in range(left, right))/count) if scale else 0.0
    mean = math.fsum(values[index]/count for index in range(left, right))
    return {"points": [[axis[index], values[index]] for index in sorted(selected)], "samples_in_window": count,
            "downsampled": count > max_points, "requested_window": [start, stop],
            "summary": {"min": {"x": axis[minimum], "value": values[minimum]}, "max": {"x": axis[maximum], "value": values[maximum]},
                        "sample_mean": mean, "sample_rms": rms, "first": values[left], "last": values[right-1],
                        "aggregation": "sample-weighted; not a time integral for adaptive solver steps"}}
