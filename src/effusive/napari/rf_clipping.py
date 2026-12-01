"""Display helpers for spotting A/D clipping in the RF snapshot.

MATLAB sends the peak absolute RF sample per depth and channel over a whole
ensemble, referred to unit receive gain (`effusive.rf.rfPeakProjection`). Dividing
by the clipping level, the stored value at which the A/D converter saturates, turns
it into a fraction of full scale, where 1 means clipping.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from napari.utils.colormaps import Colormap
from numpy.typing import NDArray

RF_SNAPSHOT_GAMMA = 0.2
"""Display gamma of the RF snapshot layer, which lifts weak signals."""

CLIP_FRACTION = 0.99
"""Fraction of the clipping level from which a sample counts as clipped.

A saturated sample need not land exactly on the nominal level: the A/D range is
asymmetric by one count, and the apodization division rounds.
"""

DEFAULT_CLIPPING_LEVEL = 16384
"""Stored value of A/D full scale at unit receive gain, as documented for 14 bit.

Verasonics documents that a full-scale A/D value is stored at half of int16 full
scale, leaving one bit of headroom. Whether that holds for every converter
resolution is not documented, which is why the level is a setting.
"""


@dataclass(frozen=True)
class ClippingSummary:
    """Clipping statistics of one RF snapshot.

    Attributes
    ----------
    n_clipped : int
        Depth-by-channel positions at or above the clipping fraction.
    n_positions : int
        Total depth-by-channel positions in the snapshot.
    n_channels_clipped : int
        Channels with at least one clipped position.
    n_channels : int
        Channels in the snapshot.
    peak_fraction : float
        Largest value in the snapshot as a fraction of the clipping level.
    """

    n_clipped: int
    n_positions: int
    n_channels_clipped: int
    n_channels: int
    peak_fraction: float

    @property
    def clipped(self) -> bool:
        """Whether any position is clipped.

        Returns
        -------
        bool
            `True` when at least one position is at or above the clipping fraction.
        """
        return self.n_clipped > 0


def clipping_colormap(
    gamma: float = RF_SNAPSHOT_GAMMA, clip_fraction: float = CLIP_FRACTION
) -> Colormap:
    """Build a gray colormap that turns red at the clipping level.

    Napari applies the layer gamma before the colormap lookup, so the control
    points are placed in gamma space.

    Parameters
    ----------
    gamma : float, default: `RF_SNAPSHOT_GAMMA`
        Gamma of the layer the colormap is used on.
    clip_fraction : float, default: `CLIP_FRACTION`
        Fraction of the clipping level where the colormap turns red. The layer
        contrast limits must be `(0, 1)` for this to be a fraction of the level.

    Returns
    -------
    Colormap
        Black to white up to the clipping fraction, then red.
    """
    red_start = float(clip_fraction**gamma)
    return Colormap(
        colors=[[0, 0, 0, 1], [1, 1, 1, 1], [1, 0, 0, 1], [1, 0, 0, 1]],
        controls=[0.0, red_start, min(red_start + 1e-4, 1.0), 1.0],
        interpolation="linear",
        name="rf_clipping",
    )


def to_fraction_of_full_scale(
    peak_counts: NDArray[np.integer], clipping_level: float
) -> NDArray[np.float32]:
    """Convert peak sample counts into a fraction of the clipping level.

    Parameters
    ----------
    peak_counts : numpy.ndarray
        Peak absolute sample per depth and channel at unit receive gain.
    clipping_level : float
        Stored value at which the A/D converter saturates.

    Returns
    -------
    numpy.ndarray
        `float32` array of the same shape, where 1 is the clipping level.

    Raises
    ------
    ValueError
        If `clipping_level` is not positive.
    """
    if clipping_level <= 0:
        raise ValueError(f"Clipping level must be positive, got {clipping_level}.")
    return peak_counts.astype(np.float32) / np.float32(clipping_level)


def summarize_clipping(
    fraction: NDArray[np.floating], clip_fraction: float = CLIP_FRACTION
) -> ClippingSummary:
    """Count the clipped positions of a snapshot.

    Parameters
    ----------
    fraction : numpy.ndarray
        Snapshot as a fraction of the clipping level, `[depth, channel]`.
    clip_fraction : float, default: `CLIP_FRACTION`
        Fraction from which a position counts as clipped.

    Returns
    -------
    ClippingSummary
        Counts and the peak value.
    """
    clipped = fraction >= clip_fraction
    return ClippingSummary(
        n_clipped=int(clipped.sum()),
        n_positions=int(fraction.size),
        n_channels_clipped=int(clipped.any(axis=0).sum()),
        n_channels=int(fraction.shape[1]),
        peak_fraction=float(fraction.max()) if fraction.size else 0.0,
    )


def format_clipping_summary(summary: ClippingSummary) -> str:
    """Describe a clipping summary in one line for the log.

    Parameters
    ----------
    summary : ClippingSummary
        Statistics of the snapshot.

    Returns
    -------
    str
        Message with the clipped count and the peak as a percentage of full scale.
    """
    peak = f"peak {summary.peak_fraction * 100:.0f}% of A/D full scale"
    if not summary.clipped:
        return f"no clipping, {peak}"
    return (
        f"clipping at {summary.n_clipped} of {summary.n_positions} depth×channel "
        f"positions ({summary.n_channels_clipped} of {summary.n_channels} "
        f"channels), {peak}"
    )
