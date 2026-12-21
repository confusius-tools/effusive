"""Tests for the sizes of the shared-memory segments."""

from __future__ import annotations

import uuid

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
