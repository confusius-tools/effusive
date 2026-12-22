"""Pre-flight budget of an acquisition: what it asks of the host, the GPU and the drive.

The arithmetic mirrors what MATLAB builds at startup (`configureReceiveSpec`, the
reconstruction grid of `initializeImageReconstruction`) and the main GPU buffers
allocated by EchoFrame's Fourier beamformer and covariance PDI path.
`tests/fixtures/budget_from_matlab.json` holds reference values from MATLAB.

Errors are conditions that lose data or make the acquisition fail, and they block
starting. Warnings do not.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from effusive import txrx_timing

Severity = Literal["error", "warning", "info"]

SUPER_FRAME_LIMIT_BYTES = 2**31
"""Largest RF super-frame the Verasonics receive buffer can hold: 2 GiB, as the paper
on continuous Verasonics acquisitions states."""

N_CHANNELS = 128
"""Receive channels of the Vantage 128 that effusive targets."""

BYTES_PER_RF_SAMPLE = 2
"""RF is stored as int16."""

BYTES_PER_BF_PIXEL = 8
"""Beamformed IQ is complex single."""

BYTES_PER_PDI_PIXEL = 4
"""Power Doppler is single."""

BYTES_PER_TIME_TAG = 8
"""One double per TX/RX event."""

DEFAULT_N_BUFFERS = 4
"""Depth of the receive ring, the default of `configurePowerDopplerSequence`."""

RECEIVE_BUFFER_LIMIT_BYTES = 2**32
"""Largest receive buffer, all frames together, the Vantage can fill: 4 GiB. Found on
hardware: the transfer into the frame that crossed it never completed."""

DEFAULT_EXTRA_VOXELS_X = 128
"""Lateral padding of the reconstruction grid, the default of
`configurePowerDopplerSequence`."""

DEFAULT_EXTRA_VOXELS_Z = 0
"""Axial padding of the reconstruction grid, the default of
`configurePowerDopplerSequence`."""

GPU_CONTEXT_BYTES = int(0.45 * 2**30)
"""The CUDA context and the library handles of the MEX. Measured: a worker with almost
no data (1 angle, 16 repeats) took 0.43 GiB."""

GPU_TRANSIENT_BYTES = 2**29
"""Allowance for workspace allocated and freed while EchoFrame initializes. Measured:
the memory in use on the GPU peaked up to 0.36 GiB above what the worker kept."""

HOST_RAM_WARNING_FRACTION = 0.5
"""Pinned receive buffers above this share of the host RAM draw a warning."""

HOST_RAM_ERROR_FRACTION = 0.8
"""Pinned receive buffers above this share of the host RAM draw an error. The rest has
to hold the operating system, MATLAB and napari."""

GPU_WARNING_FRACTION = 0.85
"""A GPU estimate above this share of the free VRAM draws a warning."""

DMA_WARNING_FRACTION = 0.7
"""The RF rate above this share of the DMA link draws a warning: the link is rarely
used at its full theoretical rate, and a burst has no room."""

DMA_ERROR_FRACTION = 0.95
"""The RF rate above this share of the DMA link draws an error. The paper on
continuous Verasonics acquisitions calls the DMA rate an absolute limit that cannot
be exceeded."""

DISK_FREE_ERROR_S = 60.0
"""Recording is refused when the free space holds less than this much recording."""

DISK_FREE_WARNING_S = 600.0
"""Recording draws a warning when the free space holds less than this much."""

DISK_MARGIN = 1.1
"""Free space is checked against the data rate with this margin."""

LENS_DELAY_US = {
    "L22-14v": 1e3 * (0.05 / 2145 + 0.48 / 1147),
    "L35-16vX": 0.1 / 1.540,
    "MiniProbe": 0.0,
}
"""One-way delay through the lens of each probe [us]. The L22-14v and L35-16vX values
come from `computeTrans` in Vantage, which gives the lens as a path in tissue: for the
L22-14v from the thickness and speed of its layers, and for the L35-16vX as 0.1 mm,
taken here at 1540 m/s."""

MAX_HIGH_VOLTAGE_V = {"L22-14v": 25.0, "L35-16vX": 40.0, "MiniProbe": 15.0}
"""Transmit voltage limit of each probe [V], as VSX enforces it through
`Trans.maxHighVoltage`. VSX clamps to it silently (`setTpcProfileHighVoltage`), so the
controls stop there to show what is sent. A probe missing here gets the lowest limit.

- L22-14v: the `computeTrans` default, below the 30 V of the Vantage probe table.
- L35-16vX: `5 - Trans.elBias` in VSX, 40 V at the -35 V bias `computeTrans` sets.
- MiniProbe: set by `configureMiniProbeTransducer`; VSX has no limit of its own for it.
"""

PULSE_PEAK_BOUND_US = 0.7
"""Upper bound on `TW.peak`, the delay from the start of the transmit waveform to the
peak of its envelope [us]. VSX gives at most 0.70 us across the probes, the 1 to 10
half-cycle pulses and the 5 to 40 MHz the controls offer (3.48 wavelengths at 5 MHz on
the L22-14v). MATLAB uses the exact value to start the receive window."""

_SAMPLES_PER_WAVELENGTH = {
    "BS50BW": 1.0,
    "BS67BW": 4.0 / 3.0,
    "BS100BW": 2.0,
    "NS200BW": 4.0,
}


def echo_delay_us(probe_name: str) -> float:
    """Return how much later than its time of flight an echo peaks.

    An echo crosses the lens twice, and its envelope peaks `TW.peak` after the start
    of the transmit. MATLAB starts the receive window that much later
    (`computeEchoDelay`), so the window ends that much later too. The pulse peak is
    bounded from above (`PULSE_PEAK_BOUND_US`), so this errs on the long side.

    Parameters
    ----------
    probe_name : str
        Probe identifier.

    Returns
    -------
    float
        Delay [us].

    Raises
    ------
    ValueError
        If the probe is unknown.
    """
    if probe_name not in LENS_DELAY_US:
        raise ValueError(f"Unknown probe {probe_name!r}.")
    return 2 * LENS_DELAY_US[probe_name] + PULSE_PEAK_BOUND_US


def default_sampling_mode(probe_name: str) -> str:
    """Return the sampling mode effusive uses for a probe.

    This mirrors `cfDefaultSamplingMode` in `setup.m`.

    Parameters
    ----------
    probe_name : str
        Probe identifier.

    Returns
    -------
    str
        `"BS67BW"` for the L35-16vX and `"BS100BW"` otherwise.
    """
    return "BS67BW" if probe_name == "L35-16vX" else "BS100BW"


def rf_samples_per_event(
    frequency_mhz: float,
    sampling_mode: str,
    depth_mm: float,
    sound_speed_m_s: float,
    start_depth_mm: float = 0.0,
) -> int:
    """Return the RF samples per channel per TX/RX event.

    This mirrors `configureReceiveSpec`: the depth gives a number of wavelengths,
    sampled at the rate of the sampling mode, and VSX takes samples in multiples of
    128, which is why a requested depth comes out a little deeper.

    Parameters
    ----------
    frequency_mhz : float
        Transmit frequency [MHz].
    sampling_mode : str
        One of `BS50BW`, `BS67BW`, `BS100BW` or `NS200BW`.
    depth_mm : float
        Requested end depth [mm].
    sound_speed_m_s : float
        Speed of sound [m/s].
    start_depth_mm : float, default: 0.0
        Start depth [mm].

    Returns
    -------
    int
        `nSamples`, the stored samples per channel per event.

    Raises
    ------
    ValueError
        If the sampling mode is unknown.
    """
    if sampling_mode not in _SAMPLES_PER_WAVELENGTH:
        raise ValueError(f"Unknown sampling mode {sampling_mode!r}.")
    samples_per_wavelength = _SAMPLES_PER_WAVELENGTH[sampling_mode]
    samples_per_metre = (frequency_mhz * 1e6 / sound_speed_m_s) * samples_per_wavelength
    acquisition_length = (depth_mm - start_depth_mm) * 1e-3 * samples_per_metre
    # As in `configureReceiveSpec`, a whole number of blocks does not round up.
    return math.ceil(acquisition_length / 64 - 1e-9) * 64 * 2


def acquired_depth_mm(
    frequency_mhz: float,
    sampling_mode: str,
    depth_mm: float,
    sound_speed_m_s: float,
    start_depth_mm: float = 0.0,
) -> float:
    """Return the depth the receive window actually reaches.

    VSX takes samples in multiples of 128, so the window is deeper than the depth
    requested, by up to the depth of 128 samples (about 3 mm at 15.6 MHz). It is the
    echo from this depth, not from the requested one, that has to return before the
    next transmit. This mirrors `ReceiveSpec.actualEndDepthMm` in
    `configureReceiveSpec`.

    Parameters
    ----------
    frequency_mhz : float
        Transmit frequency [MHz].
    sampling_mode : str
        One of `BS50BW`, `BS67BW`, `BS100BW` or `NS200BW`.
    depth_mm : float
        Requested end depth [mm].
    sound_speed_m_s : float
        Speed of sound [m/s].
    start_depth_mm : float, default: 0.0
        Start depth [mm].

    Returns
    -------
    float
        Depth of the last sample of the window [mm].
    """
    n_samples = rf_samples_per_event(
        frequency_mhz, sampling_mode, depth_mm, sound_speed_m_s, start_depth_mm
    )
    samples_per_metre = (
        frequency_mhz * 1e6 / sound_speed_m_s
    ) * _SAMPLES_PER_WAVELENGTH[sampling_mode]
    return n_samples / samples_per_metre * 1e3 / 2 + start_depth_mm


def depth_block_mm(
    frequency_mhz: float, sampling_mode: str, sound_speed_m_s: float
) -> float:
    """Return the depth one block of 128 samples covers.

    VSX takes the samples of a receive window in blocks of 128, so the windows it can
    acquire are whole numbers of blocks deep.

    Parameters
    ----------
    frequency_mhz : float
        Transmit frequency [MHz].
    sampling_mode : str
        One of `BS50BW`, `BS67BW`, `BS100BW` or `NS200BW`.
    sound_speed_m_s : float
        Speed of sound [m/s].

    Returns
    -------
    float
        Depth of one block [mm].

    Raises
    ------
    ValueError
        If the sampling mode is unknown.
    """
    if sampling_mode not in _SAMPLES_PER_WAVELENGTH:
        raise ValueError(f"Unknown sampling mode {sampling_mode!r}.")
    samples_per_metre = (
        frequency_mhz * 1e6 / sound_speed_m_s
    ) * _SAMPLES_PER_WAVELENGTH[sampling_mode]
    return 128 / samples_per_metre * 1e3 / 2


def depth_blocks(depth_mm: float, block_mm: float) -> int:
    """Return how many blocks VSX acquires for a depth: at least one, rounded up.

    Parameters
    ----------
    depth_mm : float
        Requested depth [mm].
    block_mm : float
        Depth of one block, from `depth_block_mm` [mm].

    Returns
    -------
    int
        Number of blocks.
    """
    # A depth already on a block boundary, as `n * block_mm` gives, stays there.
    return max(1, math.ceil(depth_mm / block_mm - 1e-9))


def max_depth_blocks(
    period_us: int,
    block_mm: float,
    sound_speed_m_s: float,
    echo_delay_us: float,
    dma_bandwidth_bytes_s: float | None = None,
) -> int:
    """Return the most blocks whose receive window fits the TX/RX period.

    The echo from the end of the window has to return before the next transmit, and
    the RF it records has to fit the link to the host as `_check_dma` judges it.

    Parameters
    ----------
    period_us : int
        Time between TX/RX events [us].
    block_mm : float
        Depth of one block, from `depth_block_mm` [mm].
    sound_speed_m_s : float
        Speed of sound [m/s].
    echo_delay_us : float
        Delay of the echo peak beyond the time of flight, from `echo_delay_us` [us].
    dma_bandwidth_bytes_s : float, optional
        Bandwidth of the link that carries the RF to the host [bytes/s]. No limit
        when omitted.

    Returns
    -------
    int
        Number of blocks, at least one even when none fits.
    """
    # The round trip alone bounds the depth; the loop below adds the echo delay.
    round_trip_mm = sound_speed_m_s * period_us * 1e-3 / 2
    n_blocks = max(1, math.floor(round_trip_mm / block_mm + 1e-9))
    if dma_bandwidth_bytes_s:
        # A block is 128 samples on every channel, once per period.
        block_rate = 128 * N_CHANNELS * BYTES_PER_RF_SAMPLE / (period_us * 1e-6)
        n_blocks = min(
            n_blocks,
            max(1, math.floor(DMA_ERROR_FRACTION * dma_bandwidth_bytes_s / block_rate)),
        )
    while n_blocks > 1 and (
        txrx_timing.min_txrx_period_us(
            n_blocks * block_mm, sound_speed_m_s, echo_delay_us
        )
        > period_us
    ):
        n_blocks -= 1
    return n_blocks


def _even(value: int) -> int:
    """Round up to an even number, as the reconstruction grid does."""
    return value + value % 2


@dataclass(frozen=True)
class AcquisitionInputs:
    """What the controls ask of the acquisition.

    Attributes
    ----------
    frequency_mhz : float
        Transmit frequency [MHz].
    sampling_mode : str
        Sampling mode of the probe.
    n_transmissions : int
        Plane-wave angles per ensemble.
    n_repeats : int
        Ensemble size.
    txrx_period_us : int
        Time between TX/RX events [us].
    depth_mm : float
        Imaging depth [mm].
    sound_speed_m_s : float
        Speed of sound [m/s].
    save_rf, save_bf, save_pdi, save_time_tags : bool
        Which streams are recorded.
    n_buffers : int, default: DEFAULT_N_BUFFERS
        Depth of the receive ring.
    rf_queue_depth : int, optional
        Depth of the RF write queue when it was set apart from the ring, through
        `EF_RF_STORAGE_BUFFERS`. None means it follows the ring.
    extra_voxels_x, extra_voxels_z : int
        Padding of the reconstruction grid.
    echo_delay_us : float, default: 0.0
        Delay of the echo peak beyond the time of flight, from `echo_delay_us` [us].
    """

    frequency_mhz: float
    sampling_mode: str
    n_transmissions: int
    n_repeats: int
    txrx_period_us: int
    depth_mm: float
    sound_speed_m_s: float
    save_rf: bool = True
    save_bf: bool = True
    save_pdi: bool = True
    save_time_tags: bool = True
    n_buffers: int = DEFAULT_N_BUFFERS
    rf_queue_depth: int | None = None
    extra_voxels_x: int = DEFAULT_EXTRA_VOXELS_X
    extra_voxels_z: int = DEFAULT_EXTRA_VOXELS_Z
    echo_delay_us: float = 0.0


@dataclass(frozen=True)
class SystemResources:
    """What the machine has to give, where it could be found out.

    Attributes
    ----------
    host_ram_bytes : int, optional
        Total host memory, or None when unknown.
    gpu_free_bytes : int, optional
        Free GPU memory now, or None when unknown.
    dma_bandwidth_bytes_s : float, optional
        Bandwidth of the DMA link from the Verasonics hardware to the host [bytes/s],
        or None when it is not set. It is a property of the hardware and the host
        slot, not something that can be read, so it comes from the configuration.
    """

    host_ram_bytes: int | None = None
    gpu_free_bytes: int | None = None
    dma_bandwidth_bytes_s: float | None = None


@dataclass(frozen=True)
class Finding:
    """One result of a check.

    Attributes
    ----------
    severity : {"error", "warning", "info"}
        Errors block starting or recording, warnings do not.
    key : str
        Short name of the check.
    message : str
        What was found and what to change, for the readout.
    """

    severity: Severity
    key: str
    message: str


@dataclass(frozen=True)
class AcquisitionBudget:
    """What an acquisition costs, and what is wrong with it.

    Attributes
    ----------
    n_samples : int
        RF samples per channel per event.
    nz, nx : int
        Reconstruction grid.
    ensemble_period_s : float
        Time to acquire one ensemble [s].
    rf_ensemble_bytes : int
        One RF super-frame.
    bf_ensemble_bytes, pdi_ensemble_bytes, time_tag_ensemble_bytes : int
        What one ensemble adds to each other stream.
    rf_rate_bytes_s : float
        RF produced by the hardware [bytes/s].
    saved_rate_bytes_s : float
        What the recorded streams write [bytes/s].
    host_ring_bytes : int
        Pinned host memory of the receive ring and the BF slots.
    n_buffers : int
        Depth of the receive ring, see `ring_depth`.
    gpu_estimate_bytes : float
        Estimated peak GPU use: the buffers, the CUDA context and an allowance for
        transient workspace.
    findings : tuple[Finding, ...]
        Everything the checks found, errors first.
    dma_utilization : float, optional
        The RF rate as a share of the DMA link, or None when the bandwidth is not set.
    dma_seconds : float, optional
        Time the DMA of one ensemble takes, or None when the bandwidth is not set. It
        runs in the background, so it is the time a receive frame is held, not time
        added to the processing.
    """

    n_samples: int
    nz: int
    nx: int
    ensemble_period_s: float
    rf_ensemble_bytes: int
    bf_ensemble_bytes: int
    pdi_ensemble_bytes: int
    time_tag_ensemble_bytes: int
    rf_rate_bytes_s: float
    saved_rate_bytes_s: float
    host_ring_bytes: int
    n_buffers: int
    gpu_estimate_bytes: float
    findings: tuple[Finding, ...]
    dma_utilization: float | None = None
    dma_seconds: float | None = None

    @property
    def status(self) -> Literal["ok", "warning", "error"]:
        """Summarize the findings by their worst severity.

        Returns
        -------
        {"ok", "warning", "error"}
            The worst severity among the findings, with `info` counting as ok.
        """
        severities = {finding.severity for finding in self.findings}
        if "error" in severities:
            return "error"
        if "warning" in severities:
            return "warning"
        return "ok"

    @property
    def errors(self) -> tuple[Finding, ...]:
        """List the findings that block.

        Returns
        -------
        tuple[Finding, ...]
            The findings with severity `error`.
        """
        return tuple(f for f in self.findings if f.severity == "error")


def format_bytes(n_bytes: float) -> str:
    """Format a size in binary units, which is what every readout uses.

    Parameters
    ----------
    n_bytes : float
        Size [bytes].

    Returns
    -------
    str
        For example `"1.10 GiB"`, `"150 MiB"`, `"541 KiB"` or `"12 B"`.
    """
    for exponent, unit in ((4, "TiB"), (3, "GiB")):
        if n_bytes >= 1024**exponent:
            return f"{n_bytes / 1024**exponent:.2f} {unit}"
    if n_bytes >= 1024**2:
        return f"{n_bytes / 1024**2:.0f} MiB"
    if n_bytes >= 1024:
        return f"{n_bytes / 1024:.0f} KiB"
    return f"{n_bytes:.3g} B"


def gpu_breakdown(
    n_samples_iq: int,
    n_channels: int,
    n_transmissions: int,
    n_repeats: int,
    nz: int,
    nx: int,
    pdi_ensemble_size: int,
    pdi_shift_size: int,
) -> dict[str, float]:
    """Estimate the main GPU buffers for uncropped Fourier/covariance reconstruction.

    EchoFrame keeps the raw and formatted RF alongside both Fourier work arrays.
    PDI also keeps two full-size scratch arrays in addition to beamformed IQ.
    This uses all receive channels for the estimate, even if some are inactive.

    Parameters
    ----------
    n_samples_iq : int
        IQ samples per channel per event.
    n_channels : int
        Receive channels, including inactive ones.
    n_transmissions : int
        Plane-wave angles per ensemble.
    n_repeats : int
        Ensemble size.
    nz, nx : int
        Reconstruction grid.
    pdi_ensemble_size : int
        Slow-time samples per PDI estimate.
    pdi_shift_size : int
        Slow-time stride between PDIs.

    Returns
    -------
    dict[str, float]
        Bytes per buffer, without the CUDA context and the transient allowance.
    """
    complex_bytes = 8
    float_bytes = 4
    int_bytes = 4
    iq_values = n_samples_iq * n_transmissions * n_repeats * n_channels
    rf_iq_bytes = iq_values * complex_bytes
    pixels = nz * nx
    pdi_values = pixels * pdi_ensemble_size
    n_pdi = max(0, (n_repeats - pdi_ensemble_size) // pdi_shift_size + 1)
    return {
        "rfRaw": iq_values * 2 * BYTES_PER_RF_SAMPLE,
        "rfFormatted": rf_iq_bytes,
        "rfPadded": rf_iq_bytes,
        "rfFourier": rf_iq_bytes,
        "bf": pixels * n_repeats * complex_bytes,
        "bmode": pixels * float_bytes,
        "delayIndices": n_samples_iq * n_channels * n_transmissions * int_bytes,
        "interpWeights": n_samples_iq * n_channels * n_transmissions * complex_bytes,
        "pdi": pixels * n_pdi * float_bytes,
        "pdiReconstructed": pdi_values * complex_bytes,
        "pdiAbsolute": pdi_values * float_bytes,
        "covariance": 3 * pdi_ensemble_size**2 * complex_bytes,
    }


def compute_acquisition_budget(
    inputs: AcquisitionInputs,
    resources: SystemResources | None = None,
    *,
    check_startup: bool = True,
) -> AcquisitionBudget:
    """Work out what an acquisition costs and check it against the machine.

    Parameters
    ----------
    inputs : AcquisitionInputs
        What the controls ask for.
    resources : SystemResources, optional
        What the machine has. Checks that need something unknown are skipped.
    check_startup : bool, default: True
        Include startup findings. Disable when updating an active recording's rate.

    Returns
    -------
    AcquisitionBudget
        The sizes, the rates and the findings.
    """
    resources = resources or SystemResources()
    n_samples = rf_samples_per_event(
        inputs.frequency_mhz,
        inputs.sampling_mode,
        inputs.depth_mm,
        inputs.sound_speed_m_s,
    )
    n_samples_iq = n_samples // 2
    nz = _even(n_samples_iq + inputs.extra_voxels_z)
    nx = _even(N_CHANNELS + inputs.extra_voxels_x)
    n_events = inputs.n_transmissions * inputs.n_repeats

    rf_bytes = n_samples * n_events * N_CHANNELS * BYTES_PER_RF_SAMPLE
    bf_bytes = nz * nx * inputs.n_repeats * BYTES_PER_BF_PIXEL
    pdi_bytes = nz * nx * BYTES_PER_PDI_PIXEL  # One PDI per ensemble.
    tag_bytes = n_events * BYTES_PER_TIME_TAG

    period_s = n_events * inputs.txrx_period_us * 1e-6
    saved_bytes = (
        (rf_bytes if inputs.save_rf else 0)
        + (bf_bytes if inputs.save_bf else 0)
        + (pdi_bytes if inputs.save_pdi else 0)
        + (tag_bytes if inputs.save_time_tags else 0)
    )

    # The receive ring is pinned host memory, and so are the BF slots that keep a
    # write in flight from being overwritten (see `configureEchoFrameEnvironment`).
    n_buffers = ring_depth(rf_bytes, inputs.n_buffers)
    host_ring = n_buffers * rf_bytes
    if inputs.save_bf:
        host_ring += n_buffers * bf_bytes

    gpu = gpu_breakdown(
        n_samples_iq,
        N_CHANNELS,
        inputs.n_transmissions,
        inputs.n_repeats,
        nz,
        nx,
        inputs.n_repeats,
        inputs.n_repeats,
    )
    # The buffers match what `python -m effusive.gpu_probe` measures to within 0.5%.
    # The fixed overhead replaces a 30% multiplier, which asked for 2 GiB more than
    # the worker ever took at the default size.
    gpu_estimate = sum(gpu.values()) + GPU_CONTEXT_BYTES + GPU_TRANSIENT_BYTES

    dma_bandwidth = resources.dma_bandwidth_bytes_s
    findings: list[Finding] = []
    if check_startup:
        _check_super_frame(findings, rf_bytes)
        _check_queue(findings, inputs.rf_queue_depth, n_buffers)
        _check_period(findings, inputs)
        _check_host_ram(findings, host_ring, resources)
        _check_gpu(findings, gpu_estimate, resources)
        _check_dma(findings, rf_bytes / period_s, resources)
        findings.sort(key=lambda f: ("error", "warning", "info").index(f.severity))

    return AcquisitionBudget(
        n_samples=n_samples,
        nz=nz,
        nx=nx,
        ensemble_period_s=period_s,
        rf_ensemble_bytes=rf_bytes,
        bf_ensemble_bytes=bf_bytes,
        pdi_ensemble_bytes=pdi_bytes,
        time_tag_ensemble_bytes=tag_bytes,
        rf_rate_bytes_s=rf_bytes / period_s,
        saved_rate_bytes_s=saved_bytes / period_s,
        host_ring_bytes=host_ring,
        n_buffers=n_buffers,
        gpu_estimate_bytes=gpu_estimate,
        findings=tuple(findings),
        dma_utilization=(
            rf_bytes / period_s / dma_bandwidth if dma_bandwidth else None
        ),
        dma_seconds=rf_bytes / dma_bandwidth if dma_bandwidth else None,
    )


def _check_super_frame(findings: list[Finding], rf_bytes: int) -> None:
    """Check one ensemble of RF against the receive buffer limit."""
    if rf_bytes > SUPER_FRAME_LIMIT_BYTES:
        findings.append(
            Finding(
                "error",
                "super_frame",
                f"RF: {format_bytes(rf_bytes)} exceeds the 2 GiB buffer limit. "
                "Reduce repeats, angles or depth.",
            )
        )
    elif rf_bytes > 0.9 * SUPER_FRAME_LIMIT_BYTES:
        findings.append(
            Finding(
                "warning",
                "super_frame",
                f"RF: {format_bytes(rf_bytes)} is near the 2 GiB buffer limit.",
            )
        )


def ring_depth(rf_bytes: int, requested: int = DEFAULT_N_BUFFERS) -> int:
    """Return the depth of the receive ring that `configurePowerDopplerSequence` uses.

    Parameters
    ----------
    rf_bytes : int
        RF of one ensemble [bytes].
    requested : int, default: DEFAULT_N_BUFFERS
        Depth asked for.

    Returns
    -------
    int
        The requested depth, reduced to keep the ring within
        `RECEIVE_BUFFER_LIMIT_BYTES`, rounded down to an even number as VSX requires,
        and never below 2.
    """
    fit = min(requested, RECEIVE_BUFFER_LIMIT_BYTES // max(rf_bytes, 1))
    return max(2, fit - fit % 2)


def _check_queue(
    findings: list[Finding], rf_queue_depth: int | None, n_buffers: int
) -> None:
    """Check that the RF write queue is no deeper than the receive ring."""
    if rf_queue_depth is not None and rf_queue_depth > n_buffers:
        findings.append(
            Finding(
                "error",
                "queue",
                f"RF queue ({rf_queue_depth}) exceeds receive ring "
                f"({n_buffers}); frames may be overwritten. "
                "Unset EF_RF_STORAGE_BUFFERS.",
            )
        )


def _check_period(findings: list[Finding], inputs: AcquisitionInputs) -> None:
    """Check that an echo from the end of the receive window returns in time."""
    reached = acquired_depth_mm(
        inputs.frequency_mhz,
        inputs.sampling_mode,
        inputs.depth_mm,
        inputs.sound_speed_m_s,
    )
    shortest = txrx_timing.min_txrx_period_us(
        reached, inputs.sound_speed_m_s, inputs.echo_delay_us
    )
    if inputs.txrx_period_us < shortest:
        findings.append(
            Finding(
                "error",
                "period",
                f"TX/RX: {inputs.txrx_period_us} µs is below the {shortest} µs "
                f"needed for the {reached:.1f} mm window acquired at "
                f"{inputs.depth_mm:.1f} mm.",
            )
        )


def _check_dma(
    findings: list[Finding], rf_rate_bytes_s: float, resources: SystemResources
) -> None:
    """Check the RF rate against the DMA link that carries it to the host."""
    bandwidth = resources.dma_bandwidth_bytes_s
    if not bandwidth:
        return
    share = rf_rate_bytes_s / bandwidth
    text = (
        f"DMA: RF needs {format_bytes(rf_rate_bytes_s)}/s of the "
        f"{format_bytes(bandwidth)}/s link ({share:.0%})."
    )
    if share > DMA_ERROR_FRACTION:
        findings.append(
            Finding(
                "error",
                "dma",
                f"{text} The hardware cannot move it to the host. Reduce the frame "
                "rate, the angles, the repeats or the depth.",
            )
        )
    elif share > DMA_WARNING_FRACTION:
        findings.append(Finding("warning", "dma", text))


def _check_host_ram(
    findings: list[Finding], host_ring: int, resources: SystemResources
) -> None:
    """Check the pinned receive ring against the host memory."""
    if resources.host_ram_bytes is None:
        return
    share = host_ring / resources.host_ram_bytes
    text = f"Host RAM: buffers pin {format_bytes(host_ring)} ({share:.0%} of total)."
    if share > HOST_RAM_ERROR_FRACTION:
        findings.append(Finding("error", "host_ram", f"{text} Reduce ensemble size."))
    elif share > HOST_RAM_WARNING_FRACTION:
        findings.append(Finding("warning", "host_ram", text))


def _check_gpu(
    findings: list[Finding], estimate: float, resources: SystemResources
) -> None:
    """Check the GPU estimate against the free VRAM."""
    if resources.gpu_free_bytes is None:
        findings.append(
            Finding("info", "gpu", "GPU memory not checked: free VRAM unavailable.")
        )
        return
    text = (
        f"VRAM: ~{format_bytes(estimate)} needed; "
        f"{format_bytes(resources.gpu_free_bytes)} free."
    )
    if estimate > resources.gpu_free_bytes:
        findings.append(
            Finding(
                "error",
                "gpu",
                f"{text} Reduce repeats or angles, or free GPU memory.",
            )
        )
    elif estimate > GPU_WARNING_FRACTION * resources.gpu_free_bytes:
        findings.append(Finding("warning", "gpu", text))


def check_recording(
    budget: AcquisitionBudget, free_disk_bytes: int | None
) -> tuple[Finding, ...]:
    """Check that the drive has room for a recording at the current data rate.

    Parameters
    ----------
    budget : AcquisitionBudget
        The budget of the running acquisition.
    free_disk_bytes : int, optional
        Free space on the drive of the storage folder, or None when unknown.

    Returns
    -------
    tuple[Finding, ...]
        Nothing when no stream is recorded or the space is unknown; otherwise one
        finding with the length of recording that fits.
    """
    if free_disk_bytes is None or budget.saved_rate_bytes_s <= 0:
        return ()
    seconds = free_disk_bytes / (budget.saved_rate_bytes_s * DISK_MARGIN)
    text = (
        f"Disk space: ~{_format_duration(seconds)} of recording at "
        f"{format_bytes(budget.saved_rate_bytes_s)}/s."
    )
    if seconds < DISK_FREE_ERROR_S:
        return (
            Finding(
                "error", "disk", f"{text} Free some space or record fewer streams."
            ),
        )
    if seconds < DISK_FREE_WARNING_S:
        return (Finding("warning", "disk", text),)
    return (Finding("info", "disk", text),)


def _format_duration(seconds: float) -> str:
    """Format a duration in seconds, minutes or hours."""
    if seconds < 120:
        return f"{seconds:.0f} s"
    if seconds < 7200:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def host_ram_bytes() -> int | None:
    """Return the total host memory, or None when it cannot be read.

    Returns
    -------
    int or None
        Total physical memory [bytes].
    """
    try:
        if sys.platform == "win32":
            import ctypes  # noqa: PLC0415

            class _MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("length", ctypes.c_ulong),
                    ("memory_load", ctypes.c_ulong),
                    ("total_phys", ctypes.c_ulonglong),
                    ("avail_phys", ctypes.c_ulonglong),
                    ("total_page_file", ctypes.c_ulonglong),
                    ("avail_page_file", ctypes.c_ulonglong),
                    ("total_virtual", ctypes.c_ulonglong),
                    ("avail_virtual", ctypes.c_ulonglong),
                    ("avail_extended_virtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatus()
            status.length = ctypes.sizeof(_MemoryStatus)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))  # type: ignore[attr-defined]
            return int(status.total_phys) or None
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError):
        return None


def gpu_memory_bytes() -> tuple[int, int] | None:
    """Return the free and total GPU memory, or None when it cannot be read.

    This asks `nvidia-smi`, which does not create a CUDA context, as EchoFrame's own
    check does.

    Returns
    -------
    tuple[int, int] or None
        Free and total memory of the first GPU [bytes].
    """
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.free,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        free_mib, total_mib = (
            float(value) for value in result.stdout.splitlines()[0].split(",")
        )
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    return int(free_mib * 1024**2), int(total_mib * 1024**2)


def query_system_resources(
    dma_bandwidth_gib_s: float | None = None,
) -> SystemResources:
    """Read what the machine has to give.

    Parameters
    ----------
    dma_bandwidth_gib_s : float, optional
        Bandwidth of the DMA link in GiB/s, from the configuration, since it cannot
        be read from the machine.

    Returns
    -------
    SystemResources
        Host memory and GPU memory, with None for what could not be read.
    """
    gpu = gpu_memory_bytes()
    return SystemResources(
        host_ram_bytes=host_ram_bytes(),
        gpu_free_bytes=gpu[0] if gpu else None,
        dma_bandwidth_bytes_s=(
            dma_bandwidth_gib_s * 1024**3 if dma_bandwidth_gib_s else None
        ),
    )


def free_disk_bytes(path_text: str) -> int | None:
    """Return the free space of the drive that holds a storage folder.

    The folder need not exist yet: the nearest existing parent is asked.

    Parameters
    ----------
    path_text : str
        Storage folder as typed.

    Returns
    -------
    int or None
        Free space [bytes], or None when the path is empty or no parent exists.
    """
    if not path_text.strip():
        return None
    candidate = Path(path_text).expanduser()
    for directory in (candidate, *candidate.parents):
        if directory.is_dir():
            try:
                return shutil.disk_usage(directory).free
            except OSError:
                return None
    return None
