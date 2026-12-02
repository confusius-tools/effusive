"""Pre-flight budget of an acquisition: what it asks of the host, the GPU and the drive.

The arithmetic mirrors what MATLAB builds at startup (`configureReceiveSpec`, the
reconstruction grid of `initializeImageReconstruction`) and EchoFrame's
`check_gpu_memory_fit`. `tests/fixtures/budget_from_matlab.json` holds values computed
by the MATLAB functions, and the tests compare against them, so a change on either
side that makes them disagree fails a test.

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

DEFAULT_EXTRA_VOXELS_X = 128
"""Lateral padding of the reconstruction grid, the default of
`configurePowerDopplerSequence`."""

DEFAULT_EXTRA_VOXELS_Z = 0
"""Axial padding of the reconstruction grid, the default of
`configurePowerDopplerSequence`."""

GPU_SAFETY_FACTOR = 1.3
"""Headroom for cuFFT workspace and transient allocations, as in EchoFrame's
`check_gpu_memory_fit`."""

HOST_RAM_WARNING_FRACTION = 0.5
"""Pinned receive buffers above this share of the host RAM draw a warning."""

HOST_RAM_ERROR_FRACTION = 0.8
"""Pinned receive buffers above this share of the host RAM draw an error. The rest has
to hold the operating system, MATLAB and napari."""

GPU_WARNING_FRACTION = 0.85
"""A GPU estimate above this share of the free VRAM draws a warning."""

DISK_FREE_ERROR_S = 60.0
"""Recording is refused when the free space holds less than this much recording."""

DISK_FREE_WARNING_S = 600.0
"""Recording draws a warning when the free space holds less than this much."""

DISK_MARGIN = 1.1
"""Free space is checked against the data rate with this margin."""

_SAMPLES_PER_WAVELENGTH = {
    "BS50BW": 1.0,
    "BS67BW": 4.0 / 3.0,
    "BS100BW": 2.0,
    "NS200BW": 4.0,
}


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
    return math.ceil(acquisition_length / 64) * 64 * 2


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


@dataclass(frozen=True)
class SystemResources:
    """What the machine has to give, where it could be found out.

    Attributes
    ----------
    host_ram_bytes : int, optional
        Total host memory, or None when unknown.
    gpu_free_bytes : int, optional
        Free GPU memory now, or None when unknown.
    gpu_total_bytes : int, optional
        Total GPU memory, or None when unknown.
    """

    host_ram_bytes: int | None = None
    gpu_free_bytes: int | None = None
    gpu_total_bytes: int | None = None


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
    gpu_estimate_bytes : float
        Estimated peak GPU use, with headroom.
    findings : tuple[Finding, ...]
        Everything the checks found, errors first.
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
    gpu_estimate_bytes: float
    findings: tuple[Finding, ...]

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
    """Format a size in gigabytes or megabytes.

    Parameters
    ----------
    n_bytes : float
        Size [bytes].

    Returns
    -------
    str
        For example `"1.18 GB"` or `"157 MB"`.
    """
    if n_bytes >= 1e9:
        return f"{n_bytes / 1e9:.2f} GB"
    return f"{n_bytes / 1e6:.0f} MB"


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
    """Estimate the GPU buffers of EchoFrame, in bytes.

    This is the arithmetic of EchoFrame's `check_gpu_memory_fit`, an upper bound.

    Parameters
    ----------
    n_samples_iq : int
        IQ samples per channel per event.
    n_channels : int
        Receive channels.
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
        Bytes per buffer, with the names `check_gpu_memory_fit` uses.
    """
    complex_bytes = 8
    float_bytes = 4
    int_bytes = 4
    rf_padded = n_samples_iq * n_transmissions * n_repeats * n_channels * complex_bytes
    n_pdi = max(0, (n_repeats - pdi_ensemble_size) // pdi_shift_size + 1)
    return {
        "rfPadded": rf_padded,
        "rfFourier": rf_padded,
        "bf": nz * nx * n_repeats * complex_bytes,
        "delayIndices": n_samples_iq * n_channels * n_transmissions * int_bytes,
        "interpWeights": n_samples_iq * n_channels * n_transmissions * complex_bytes,
        "pdi": nz * nx * n_pdi * float_bytes,
        "covariance": pdi_ensemble_size**2 * float_bytes,
        "cufftExtra": round(rf_padded * 0.1),
    }


def compute_acquisition_budget(
    inputs: AcquisitionInputs, resources: SystemResources | None = None
) -> AcquisitionBudget:
    """Work out what an acquisition costs and check it against the machine.

    Parameters
    ----------
    inputs : AcquisitionInputs
        What the controls ask for.
    resources : SystemResources, optional
        What the machine has. Checks that need something unknown are skipped.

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
    host_ring = inputs.n_buffers * rf_bytes
    if inputs.save_bf:
        host_ring += inputs.n_buffers * bf_bytes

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
    gpu_estimate = sum(gpu.values()) * GPU_SAFETY_FACTOR

    findings: list[Finding] = []
    _check_super_frame(findings, rf_bytes, inputs)
    _check_queue(findings, inputs)
    _check_period(findings, inputs)
    _check_host_ram(findings, host_ring, resources)
    _check_gpu(findings, gpu_estimate, resources)
    streams = [
        name
        for name, saved in (
            ("RF", inputs.save_rf),
            ("beamformed IQ", inputs.save_bf),
            ("power Doppler", inputs.save_pdi),
            ("timestamps", inputs.save_time_tags),
        )
        if saved
    ]
    recording = (
        f"Recording {', '.join(streams)} writes {format_bytes(saved_bytes / period_s)}/s."
        if streams
        else "No stream is selected for recording."
    )
    findings.append(
        Finding(
            "info",
            "rate",
            f"{format_bytes(rf_bytes)} of RF per ensemble every {period_s:.2f} s "
            f"({format_bytes(rf_bytes / period_s)}/s). {recording}",
        )
    )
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
        gpu_estimate_bytes=gpu_estimate,
        findings=tuple(findings),
    )


def _check_super_frame(
    findings: list[Finding], rf_bytes: int, inputs: AcquisitionInputs
) -> None:
    """Check one ensemble of RF against the receive buffer limit."""
    if rf_bytes > SUPER_FRAME_LIMIT_BYTES:
        findings.append(
            Finding(
                "error",
                "super_frame",
                f"One ensemble of RF is {format_bytes(rf_bytes)}, above the 2 GiB "
                f"receive buffer limit. Reduce the ensemble size "
                f"({inputs.n_repeats}), the angles ({inputs.n_transmissions}) or "
                f"the imaging depth.",
            )
        )
    elif rf_bytes > 0.9 * SUPER_FRAME_LIMIT_BYTES:
        findings.append(
            Finding(
                "warning",
                "super_frame",
                f"One ensemble of RF is {format_bytes(rf_bytes)}, close to the 2 GiB "
                f"receive buffer limit.",
            )
        )


def _check_queue(findings: list[Finding], inputs: AcquisitionInputs) -> None:
    """Check that the RF write queue is no deeper than the receive ring."""
    if inputs.rf_queue_depth is not None and inputs.rf_queue_depth > inputs.n_buffers:
        findings.append(
            Finding(
                "error",
                "queue",
                f"The RF write queue ({inputs.rf_queue_depth}) is deeper than the "
                f"receive ring ({inputs.n_buffers}), so the hardware could overwrite "
                f"a frame that is still being written. Unset EF_RF_STORAGE_BUFFERS.",
            )
        )


def _check_period(findings: list[Finding], inputs: AcquisitionInputs) -> None:
    """Check that an echo from the full depth returns before the next transmit."""
    shortest = txrx_timing.min_txrx_period_us(inputs.depth_mm, inputs.sound_speed_m_s)
    if inputs.txrx_period_us < shortest:
        findings.append(
            Finding(
                "error",
                "period",
                f"A TX/RX period of {inputs.txrx_period_us} µs is shorter than "
                f"the {shortest} µs an echo from {inputs.depth_mm:.1f} mm "
                f"needs to return.",
            )
        )


def _check_host_ram(
    findings: list[Finding], host_ring: int, resources: SystemResources
) -> None:
    """Check the pinned receive ring against the host memory."""
    if resources.host_ram_bytes is None:
        return
    share = host_ring / resources.host_ram_bytes
    text = (
        f"The receive ring and BF slots pin {format_bytes(host_ring)}, "
        f"{share:.0%} of the {format_bytes(resources.host_ram_bytes)} of host memory."
    )
    if share > HOST_RAM_ERROR_FRACTION:
        findings.append(Finding("error", "host_ram", f"{text} Reduce the ensemble."))
    elif share > HOST_RAM_WARNING_FRACTION:
        findings.append(Finding("warning", "host_ram", text))


def _check_gpu(
    findings: list[Finding], estimate: float, resources: SystemResources
) -> None:
    """Check the GPU estimate against the free VRAM."""
    if resources.gpu_free_bytes is None:
        findings.append(
            Finding(
                "info", "gpu", "GPU memory could not be read, so it was not checked."
            )
        )
        return
    text = (
        f"EchoFrame needs about {format_bytes(estimate)} of GPU memory, and "
        f"{format_bytes(resources.gpu_free_bytes)} is free."
    )
    if estimate > resources.gpu_free_bytes:
        findings.append(
            Finding(
                "error",
                "gpu",
                f"{text} Reduce the ensemble size or the angles, or close other "
                f"programs that use the GPU.",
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
        f"The free space ({format_bytes(free_disk_bytes)}) holds about "
        f"{_format_duration(seconds)} of recording at "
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


def query_system_resources() -> SystemResources:
    """Read what the machine has to give.

    Returns
    -------
    SystemResources
        Host memory and GPU memory, with None for what could not be read.
    """
    gpu = gpu_memory_bytes()
    return SystemResources(
        host_ram_bytes=host_ram_bytes(),
        gpu_free_bytes=gpu[0] if gpu else None,
        gpu_total_bytes=gpu[1] if gpu else None,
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
