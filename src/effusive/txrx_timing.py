"""TX/RX timing helpers.

The Verasonics sequencer takes the time between TX/RX events as a whole number of
microseconds (`timeToNextAcq`), so the frame rate it can realize is `1e6 / period`
for an integer period. These helpers turn a requested rate into that period.
"""

from __future__ import annotations

import math
from typing import NamedTuple

MIN_TXRX_PERIOD_US = 10
"""Shortest `timeToNextAcq` the sequencer accepts [us]."""

MAX_TXRX_PERIOD_US = 4_190_000
"""Longest `timeToNextAcq` the sequencer accepts [us]."""

# A realized rate is shown rounded to 0.1 Hz, and typing it back must give the same
# period instead of the next one up. So a request up to half that step above a
# realizable rate snaps to it.
RATE_SNAP_HZ = 0.05

# At low rates that step is a large part of a period, so the snap is capped. 0.1 us
# covers every rate from about 700 Hz up, above the 1 kHz the controls go down to.
_MAX_SNAP_US = 0.1


DEFAULT_SOUND_SPEED_M_S = 1510.0
"""Speed of sound of the sequence, the default of `configurePowerDopplerSequence`."""


class TxrxTiming(NamedTuple):
    """A TX/RX period the sequencer can take, and the rate it realizes.

    Attributes
    ----------
    period_us : int
        Time between TX/RX events [us].
    rate_hz : float
        Realized frame rate, `1e6 / period_us` [Hz].
    """

    period_us: int
    rate_hz: float


def period_to_rate(period_us: int) -> float:
    """Return the frame rate that a TX/RX period realizes.

    Parameters
    ----------
    period_us : int
        Time between TX/RX events [us].

    Returns
    -------
    float
        Frame rate [Hz].
    """
    return 1e6 / period_us


def quantize_txrx_rate(rate_hz: float) -> TxrxTiming:
    """Round a requested frame rate to one the sequencer can realize.

    The period is rounded **up**, so the realized rate never exceeds the requested
    one, which is the safe direction for acoustic output. 12 kHz becomes 84 us
    (11,905 Hz) rather than 83 us (12,048 Hz). The exception is a request within
    `RATE_SNAP_HZ` above a realizable rate, which snaps to it so that a rate shown
    rounded can be typed back.

    Parameters
    ----------
    rate_hz : float
        Requested frame rate [Hz].

    Returns
    -------
    TxrxTiming
        The period and the rate it realizes. The period is clamped to what the
        sequencer accepts.

    Raises
    ------
    ValueError
        If `rate_hz` is not a positive finite number.
    """
    if not math.isfinite(rate_hz) or rate_hz <= 0:
        raise ValueError(f"The frame rate must be positive, got {rate_hz}.")
    period_tolerance_us = min(1e6 * RATE_SNAP_HZ / rate_hz**2, _MAX_SNAP_US)
    period_us = math.ceil(1e6 / rate_hz - period_tolerance_us)
    period_us = min(max(period_us, MIN_TXRX_PERIOD_US), MAX_TXRX_PERIOD_US)
    return TxrxTiming(period_us, period_to_rate(period_us))


def min_txrx_period_us(
    depth_mm: float,
    sound_speed_m_s: float = DEFAULT_SOUND_SPEED_M_S,
    echo_delay_us: float = 0.0,
) -> int:
    """Return the shortest period that lets an echo from the full depth return.

    This is the round trip to `depth_mm`, plus the delay the lens and the pulse add
    to every echo (see `budget.echo_delay_us`). It is a lower bound: VSX also needs
    time for the transmit, and checks the real limit itself.

    Parameters
    ----------
    depth_mm : float
        Depth the receive window reaches [mm].
    sound_speed_m_s : float, default: 1510.0
        Speed of sound [m/s].
    echo_delay_us : float, default: 0.0
        Delay of the echo peak beyond the time of flight [us].

    Returns
    -------
    int
        Period [us], never below the sequencer's own minimum.

    Raises
    ------
    ValueError
        If `depth_mm` or `sound_speed_m_s` is not positive, or `echo_delay_us` is
        negative.
    """
    if depth_mm <= 0 or sound_speed_m_s <= 0:
        raise ValueError("The depth and the speed of sound must be positive.")
    if echo_delay_us < 0:
        raise ValueError(f"The echo delay must not be negative, got {echo_delay_us}.")
    round_trip_us = 2 * depth_mm * 1e3 / sound_speed_m_s + echo_delay_us
    # A depth on the boundary can round one ULP above an integer period.
    return max(MIN_TXRX_PERIOD_US, math.ceil(math.nextafter(round_trip_us, 0.0)))
