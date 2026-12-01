"""Tests for the RF snapshot segment header."""

from __future__ import annotations

import struct

import pytest

from effusive import shared_memory


def _header_bytes(**overrides: float) -> bytes:
    fields = {
        "counter": 3,
        "n_samples": 256,
        "n_columns": 128,
        "depth_start_mm": 0.0,
        "depth_step_mm": 0.0483,
        "lateral_start_mm": -6.35,
        "lateral_step_mm": 0.1,
        **overrides,
    }
    return struct.pack(shared_memory.RF_HEADER_FORMAT, *fields.values())


def test_header_is_32_bytes() -> None:
    """The header holds the counter, the dimensions and four geometry values."""
    assert shared_memory.RF_HEADER_SIZE == 32


def test_the_segment_fits_the_largest_snapshot() -> None:
    """Header plus the largest snapshot is the segment size."""
    largest = shared_memory.MAX_RF_SAMPLES * shared_memory.MAX_RF_CHANNELS * 2
    assert shared_memory.RF_SEGMENT_SIZE == 32 + largest


def test_header_round_trip() -> None:
    """Every field is read back in the order MATLAB writes it."""
    header = shared_memory.unpack_rf_header(_header_bytes())
    assert header.counter == 3
    assert (header.n_samples, header.n_columns) == (256, 128)
    assert header.depth_start_mm == 0.0
    assert header.depth_step_mm == pytest.approx(0.0483, rel=1e-6)
    assert header.lateral_start_mm == pytest.approx(-6.35, rel=1e-6)
    assert header.lateral_step_mm == pytest.approx(0.1, rel=1e-6)


def test_header_ignores_the_data_that_follows() -> None:
    """Only the first 32 bytes are the header."""
    buffer = _header_bytes() + bytes(range(64))
    assert shared_memory.unpack_rf_header(buffer).n_columns == 128
