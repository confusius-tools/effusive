"""Tests for the RF snapshot clipping helpers."""

from __future__ import annotations

import numpy as np
import pytest

from effusive.napari import rf_clipping


def _color(fraction: float) -> np.ndarray:
    """Map a snapshot value through the layer's gamma and colormap, as napari does."""
    cmap = rf_clipping.clipping_colormap()
    lookup = np.array([fraction**rf_clipping.RF_SNAPSHOT_GAMMA])
    return cmap.map(lookup)[0]


@pytest.mark.parametrize("fraction", [0.0, 0.2, 0.5, 0.9])
def test_below_the_clipping_level_is_gray(fraction: float) -> None:
    """Values well below the clipping level have no red tint."""
    r, g, b, _ = _color(fraction)
    assert r == pytest.approx(g, abs=1e-3)
    assert g == pytest.approx(b, abs=1e-3)


@pytest.mark.parametrize("fraction", [1.0, 1.5, 2.0])
def test_at_or_above_the_clipping_level_is_red(fraction: float) -> None:
    """Values at or above the clipping level are pure red."""
    r, g, b, _ = _color(fraction)
    assert (r, g, b) == (pytest.approx(1.0), pytest.approx(0.0), pytest.approx(0.0))


def test_fraction_of_full_scale() -> None:
    """Counts are divided by the clipping level."""
    counts = np.array([[0, 8192], [16384, 32767]], dtype=np.int16)
    fraction = rf_clipping.to_fraction_of_full_scale(counts, 16384)
    np.testing.assert_allclose(fraction, [[0.0, 0.5], [1.0, 32767 / 16384]], rtol=1e-6)
    assert fraction.dtype == np.float32


def test_fraction_rejects_a_non_positive_level() -> None:
    """A zero clipping level would divide by zero."""
    with pytest.raises(ValueError, match="positive"):
        rf_clipping.to_fraction_of_full_scale(np.zeros((2, 2), dtype=np.int16), 0)


def test_summary_counts_clipped_positions_and_channels() -> None:
    """Clipped positions and the channels they fall in are counted."""
    fraction = np.zeros((4, 3), dtype=np.float32)
    fraction[0, 0] = 1.0
    fraction[1, 0] = 1.2
    fraction[2, 2] = 0.995
    fraction[3, 1] = 0.5
    summary = rf_clipping.summarize_clipping(fraction)
    assert summary.n_clipped == 3
    assert summary.n_positions == 12
    assert summary.n_channels_clipped == 2
    assert summary.n_channels == 3
    assert summary.peak_fraction == pytest.approx(1.2)
    assert summary.clipped


def test_summary_without_clipping() -> None:
    """A snapshot below the clipping fraction is reported as unclipped."""
    summary = rf_clipping.summarize_clipping(np.full((4, 3), 0.5, dtype=np.float32))
    assert not summary.clipped
    assert rf_clipping.format_clipping_summary(summary) == (
        "no clipping, peak 50% of A/D full scale"
    )


def test_format_clipping_summary() -> None:
    """The log line gives counts and the peak."""
    summary = rf_clipping.ClippingSummary(412, 32768, 17, 128, 1.0)
    assert rf_clipping.format_clipping_summary(summary) == (
        "clipping at 412 of 32768 depth×channel positions (17 of 128 channels), "
        "peak 100% of A/D full scale"
    )
