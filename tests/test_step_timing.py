"""Tests for the step times MATLAB writes to cf_meta and the debug panel's breakdown."""

from __future__ import annotations

import struct

import pytest

from effusive import shared_memory
from effusive.napari import debug


def test_the_step_times_follow_the_integrity_counts() -> None:
    # MATLAB writes bytes 61 to 88 as seven float32 values.
    assert shared_memory.META_TIMING_OFFSET == 60
    assert shared_memory.META_SIZE == 88
    meta = bytearray(shared_memory.META_SIZE)
    struct.pack_into("<7f", meta, 60, 57.0, 300.0, 110.0, 2.0, 20.0, 15.0, 345.0)
    steps = shared_memory.unpack_timing(meta)
    assert steps["wait_ms"] == 57.0
    assert steps["callback_ms"] == 345.0


def test_the_rows_split_what_was_not_measured_apart() -> None:
    steps = dict(
        zip(
            shared_memory.META_TIMING_FIELDS,
            (57.0, 300.0, 110.0, 2.0, 20.0, 15.0, 345.0),
            strict=True,
        )
    )
    rows = debug.timing_rows(steps)
    assert rows["  other"] == pytest.approx(188.0)
    assert rows["VSX between calls"] == pytest.approx(10.0)
    assert rows["total period"] == pytest.approx(402.0)
