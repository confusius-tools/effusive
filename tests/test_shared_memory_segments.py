"""Tests for the shared-memory segments: their sizes and how images are read."""

from __future__ import annotations

import uuid

import numpy as np
import pytest

from effusive import shared_memory


@pytest.mark.parametrize(
    ("image_pixels", "expected"),
    [
        (256 * 256, shared_memory.IMAGE_SIZE),
        (1536 * 256, 1536 * 256 * 4),
    ],
)
def test_image_segments_fit_the_image(image_pixels: int, expected: int) -> None:
    """The images get at least the default room, and more for a deep image."""
    token = uuid.uuid4().hex[:8]
    names = {
        key: f"cf_test_{key}_{token}"
        for key in shared_memory.resolve_segment_names()
    }
    segments = shared_memory.create_segments(names, image_pixels)
    try:
        _, bmode, pdi, *_ = segments
        assert bmode.size >= expected
        assert pdi.size >= expected
    finally:
        shared_memory.close_segments(*segments)


def test_an_image_without_signal_reads_as_the_floor() -> None:
    """A blank image is the bottom of the scale, and a real one peaks at 0 dB."""
    token = uuid.uuid4().hex[:8]
    names = {
        key: f"cf_test_{key}_{token}"
        for key in shared_memory.resolve_segment_names()
    }
    segments = shared_memory.create_segments(names, 8 * 8)
    reader = shared_memory.ShmReader(names)
    try:
        assert (reader.read_bmode(8, 8) == shared_memory.BMODE_CONTRAST_LIMITS[0]).all()
        assert (reader.read_pdi(8, 8) == shared_memory.PDI_CONTRAST_LIMITS[0]).all()
        _, bmode, pdi, *_ = segments
        for segment in (bmode, pdi):
            image = np.ndarray((8, 8), dtype=np.float32, buffer=segment.buf)
            image[:] = 1.0
            image[0, 0] = 4.0
        assert reader.read_bmode(8, 8).max() == 0.0
        assert reader.read_pdi(8, 8).max() == 0.0
    finally:
        reader.close()
        shared_memory.close_segments(*segments)
