"""Measure the DMA link that moves the RF from the Verasonics hardware to the host.

The calibration runs a sequence that asks for more RF than the link carries, with every
element's transmit apodization at zero and without EchoFrame, so nothing is transmitted
and the GPU plays no part. The hardware then starts each ensemble only once the link has
freed a buffer, so the time tags of the ensembles give the rate the link sustains. The
acquisition publishes the frame counter and the time tag of each ensemble as usual.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from effusive import budget

CALIBRATION_PERIOD_US = 100
"""TX/RX period of the calibration [us]. A long period wastes less of it on the echo
delay than a short one, so the receive window fills more of it."""

CALIBRATION_ENSEMBLE_BYTES = 2**30
"""RF per ensemble, a transfer as large as in a real acquisition [bytes]."""

CALIBRATION_VOLTAGE_V = 1.6
"""Transmit voltage of the calibration, the lowest the Vantage allows [V]. Nothing is
transmitted: this only bounds the power should a transmit ever slip through."""

CALIBRATION_SECONDS = 20.0
"""How long the calibration acquires after its first frame [s]."""

SETTLING_ENSEMBLES = 3
"""Ensembles left out at the start, while the receive ring fills."""

MIN_ENSEMBLES = 10
"""Fewest ensembles between the first and last sample for a measurement."""

SLOWED_FRACTION = 1.05
"""An ensemble period this much longer than the nominal one shows the link set it."""

WAIT_FRACTION = 0.1
"""MATLAB waiting at least this share of the period shows the GPU kept up."""


@dataclass(frozen=True)
class DmaSample:
    """One published ensemble, as the viewer read it.

    Attributes
    ----------
    frame : int
        Frame counter of the ensemble.
    time_s : float
        Hardware time tag of the start of the ensemble [s].
    wait_ms : float
        How long MATLAB waited for the ensemble to arrive [ms].
    """

    frame: int
    time_s: float
    wait_ms: float


@dataclass(frozen=True)
class DmaMeasurement:
    """Result of a calibration.

    Attributes
    ----------
    verdict : {"measured", "link_faster", "gpu_bound", "failed"}
        `measured` when the link set the pace, so the bandwidth can be saved;
        `link_faster` when the link carried all the calibration asked for, and
        `gpu_bound` when processing set the pace, both lower bounds; `failed` when
        there was too little to measure.
    bandwidth_bytes_s : float, optional
        Bandwidth, or its lower bound [bytes/s]. None when the calibration failed.
    message : str
        One sentence for the log and the notification.
    """

    verdict: Literal["measured", "link_faster", "gpu_bound", "failed"]
    bandwidth_bytes_s: float | None
    message: str


def calibration_inputs(
    probe_name: str,
    frequency_mhz: float,
    sound_speed_m_s: float,
    n_transmissions: int,
) -> budget.AcquisitionInputs:
    """Return the sequence of the calibration, recording nothing.

    The receive window is the deepest that fits `CALIBRATION_PERIOD_US`, so the
    hardware asks for nearly as much as it can acquire, about 7 GiB/s at 2 samples
    per wavelength, and the repeats make an ensemble of about
    `CALIBRATION_ENSEMBLE_BYTES`.

    Parameters
    ----------
    probe_name : str
        Probe identifier.
    frequency_mhz : float
        Transmit frequency [MHz].
    sound_speed_m_s : float
        Speed of sound [m/s].
    n_transmissions : int
        Plane-wave angles per ensemble.

    Returns
    -------
    budget.AcquisitionInputs
        The calibration sequence, with every stream off.
    """
    sampling_mode = budget.default_sampling_mode(probe_name)
    echo_delay = budget.echo_delay_us(probe_name)
    block_mm = budget.depth_block_mm(frequency_mhz, sampling_mode, sound_speed_m_s)
    # No ceiling: the depth only has to fill the period.
    n_blocks = budget.max_depth_blocks(
        CALIBRATION_PERIOD_US, block_mm, sound_speed_m_s, echo_delay, 1e4
    )
    depth_mm = n_blocks * block_mm
    event_bytes = (
        budget.rf_samples_per_event(
            frequency_mhz, sampling_mode, depth_mm, sound_speed_m_s
        )
        * budget.N_CHANNELS
        * budget.BYTES_PER_RF_SAMPLE
    )
    n_repeats = max(
        2, round(CALIBRATION_ENSEMBLE_BYTES / (n_transmissions * event_bytes))
    )
    return budget.AcquisitionInputs(
        frequency_mhz=frequency_mhz,
        sampling_mode=sampling_mode,
        n_transmissions=n_transmissions,
        n_repeats=n_repeats,
        txrx_period_us=CALIBRATION_PERIOD_US,
        depth_mm=depth_mm,
        sound_speed_m_s=sound_speed_m_s,
        save_rf=False,
        save_bf=False,
        save_pdi=False,
        save_time_tags=False,
        echo_delay_us=echo_delay,
    )


def measure_bandwidth(
    samples: list[DmaSample], rf_bytes: int, nominal_period_s: float
) -> DmaMeasurement:
    """Work out the link bandwidth from the ensembles of a calibration.

    The viewer does not see every ensemble, but the frame counter says how many
    passed between two it saw, so the rate is the RF of those ensembles over the
    time between their time tags.

    Parameters
    ----------
    samples : list of DmaSample
        Ensembles read during the calibration, in order.
    rf_bytes : int
        RF per ensemble [bytes].
    nominal_period_s : float
        Duration of an ensemble when nothing slows the hardware [s].

    Returns
    -------
    DmaMeasurement
        The bandwidth and whether it can be saved.
    """
    kept = [s for s in samples if s.frame > SETTLING_ENSEMBLES]
    if len(kept) < 2 or kept[-1].frame - kept[0].frame < MIN_ENSEMBLES:
        return DmaMeasurement(
            "failed",
            None,
            "The DMA measurement stopped before it had enough ensembles.",
        )
    first, last = kept[0], kept[-1]
    period_s = (last.time_s - first.time_s) / (last.frame - first.frame)
    if period_s <= 0:
        return DmaMeasurement(
            "failed", None, "The time tags of the DMA measurement went backwards."
        )
    bandwidth = rf_bytes / period_s
    rate = f"{bandwidth / 2**30:.2f} GiB/s"
    wait_s = sorted(s.wait_ms for s in kept)[len(kept) // 2] / 1e3
    detail = (
        f" ({last.frame - first.frame} ensembles of "
        f"{budget.format_bytes(rf_bytes)} from #{first.frame} in "
        f"{last.time_s - first.time_s:.3f} s: {period_s * 1e3:.1f} ms each, "
        f"{nominal_period_s * 1e3:.1f} ms nominal, MATLAB waiting "
        f"{wait_s * 1e3:.0f} ms for each.)"
    )
    if period_s < SLOWED_FRACTION * nominal_period_s:
        return DmaMeasurement(
            "link_faster",
            bandwidth,
            f"The DMA link carried all the measurement asked for: at least {rate}. "
            "The setting was not changed." + detail,
        )
    if wait_s < WAIT_FRACTION * period_s:
        return DmaMeasurement(
            "gpu_bound",
            bandwidth,
            f"Processing, not the DMA link, set the pace: the link carries at least "
            f"{rate}. The setting was not changed." + detail,
        )
    return DmaMeasurement(
        "measured", bandwidth, f"The DMA link carries {rate}." + detail
    )


def round_down_gib_s(bandwidth_bytes_s: float) -> float:
    """Return a bandwidth in GiB/s rounded down to 0.01, as the setting stores it.

    Parameters
    ----------
    bandwidth_bytes_s : float
        Bandwidth [bytes/s].

    Returns
    -------
    float
        Bandwidth [GiB/s], never above the measured one.
    """
    return math.floor(bandwidth_bytes_s / 2**30 * 100) / 100
