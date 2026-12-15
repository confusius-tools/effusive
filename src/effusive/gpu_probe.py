"""Measure how much GPU memory EchoFrame really takes, and compare it with the estimate.

The pre-flight budget estimates the GPU memory that EchoFrame will allocate. This
watches `nvidia-smi` while you start Effusive and reports what the MATLAB worker
actually took, next to the estimate for the same settings, so the estimate can be
checked on the machine that matters.

Usage, with the GPU otherwise idle (close other programs that use it):

```bash
uv run python -m effusive.gpu_probe
```

Then press Run in Effusive. The probe prints a report once the worker's memory has
stopped changing, or when you press Ctrl+C. Settings default to the saved
configuration; pass `--angles`, `--repeats`, `--depth`, `--frequency` or `--period-us`
for what you set in the controls since, which the configuration only saves on close.
"""

from __future__ import annotations

import argparse
import subprocess
import time
from dataclasses import dataclass

from effusive import budget
from effusive import config as cf_config
from effusive import txrx_timing

POLL_S = 0.1
"""Time between readings."""

STEADY_S = 15.0
"""The worker's memory counts as settled when it has not grown for this long."""

MIB = 1024**2


def parse_compute_apps(text: str) -> dict[int, int]:
    """Parse `nvidia-smi --query-compute-apps=pid,used_memory` output.

    Parameters
    ----------
    text : str
        The CSV output, without header and without units.

    Returns
    -------
    dict[int, int]
        Memory in bytes by process id. Lines that cannot be read are skipped.
    """
    apps: dict[int, int] = {}
    for line in text.splitlines():
        try:
            pid, mib = (int(value) for value in line.split(","))
        except ValueError:
            continue
        apps[pid] = mib * MIB
    return apps


@dataclass
class ProbeResult:
    """What the probe saw while the worker started.

    Attributes
    ----------
    baseline_gpu_bytes : int
        Memory in use on the whole GPU before the worker started.
    peak_gpu_bytes : int
        The most memory in use on the whole GPU afterwards.
    worker_peak_bytes : int
        The most the new processes took together.
    worker_final_bytes : int
        What the new processes took at the end.
    """

    baseline_gpu_bytes: int
    peak_gpu_bytes: int
    worker_peak_bytes: int
    worker_final_bytes: int


def summarize(
    baseline_pids: set[int],
    baseline_gpu_bytes: int,
    samples: list[tuple[int, dict[int, int]]],
) -> ProbeResult:
    """Reduce the readings to the figures that matter.

    Only processes that were not there at the start count as the worker, so other
    programs on the GPU do not change the answer, though they do change how much room
    there is.

    Parameters
    ----------
    baseline_pids : set[int]
        Processes using the GPU before the worker started.
    baseline_gpu_bytes : int
        Memory in use on the whole GPU before the worker started.
    samples : list[tuple[int, dict[int, int]]]
        One entry per reading: memory in use on the whole GPU, and the memory by
        process.

    Returns
    -------
    ProbeResult
        The peaks and the final worker memory.
    """
    worker_totals = [
        sum(used for pid, used in apps.items() if pid not in baseline_pids)
        for _, apps in samples
    ]
    return ProbeResult(
        baseline_gpu_bytes=baseline_gpu_bytes,
        peak_gpu_bytes=max((gpu for gpu, _ in samples), default=baseline_gpu_bytes),
        worker_peak_bytes=max(worker_totals, default=0),
        worker_final_bytes=worker_totals[-1] if worker_totals else 0,
    )


def read_gpu() -> tuple[int, dict[int, int]]:
    """Read the memory in use on the GPU, in total and by process.

    Returns
    -------
    tuple[int, dict[int, int]]
        Bytes in use on the first GPU, and bytes by process id.

    Raises
    ------
    RuntimeError
        If `nvidia-smi` is missing or fails.
    """
    try:
        total = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout
        apps = subprocess.run(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,used_memory",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"Could not run nvidia-smi: {error}") from error
    return int(float(total.splitlines()[0])) * MIB, parse_compute_apps(apps)


def estimate_for(inputs: budget.AcquisitionInputs) -> tuple[float, float]:
    """Estimate the GPU memory of EchoFrame for some settings.

    Parameters
    ----------
    inputs : budget.AcquisitionInputs
        The acquisition settings.

    Returns
    -------
    tuple[float, float]
        The buffers EchoFrame allocates, and the same with the CUDA context and the
        transient allowance that the pre-flight check adds [bytes].
    """
    result = budget.compute_acquisition_budget(inputs)
    buffers = result.gpu_estimate_bytes - budget.GPU_CONTEXT_BYTES
    buffers -= budget.GPU_TRANSIENT_BYTES
    return buffers, result.gpu_estimate_bytes


def format_report(
    result: ProbeResult, buffers: float, with_overhead: float, free_bytes: int | None
) -> str:
    """Write the comparison of what was measured with what was estimated.

    Parameters
    ----------
    result : ProbeResult
        What the probe saw.
    buffers : float
        Estimated buffers, without the CUDA context [bytes].
    with_overhead : float
        Estimated need with the CUDA context and the transient allowance that the
        pre-flight check adds [bytes].
    free_bytes : int, optional
        Free GPU memory before the worker started, when known.

    Returns
    -------
    str
        A short report in GiB.
    """
    worker = result.worker_peak_bytes
    lines = [
        f"Measured, the MATLAB worker peaked at {budget.format_bytes(worker)} "
        f"and ended at {budget.format_bytes(result.worker_final_bytes)}.",
        f"Estimated buffers: {budget.format_bytes(buffers)}; with the CUDA context "
        f"and the transient allowance of the pre-flight check: "
        f"{budget.format_bytes(with_overhead)}.",
    ]
    if free_bytes is not None:
        lines.append(f"Free before the start: {budget.format_bytes(free_bytes)}.")
    if worker <= 0:
        lines.append("No new GPU process was seen: was Run pressed?")
    elif worker > with_overhead:
        lines.append(
            "The estimate is TOO LOW: the worker took more than the buffers, the CUDA "
            "context and the transient allowance together. The pre-flight check can "
            "pass and the start still run out of memory."
        )
    elif worker > buffers:
        lines.append(
            "The estimate is right: the worker took more than the buffers (the CUDA "
            "context is the difference) and less than the estimate with the overhead."
        )
    else:
        lines.append(
            "The estimate is on the safe side: the worker took less than the buffers "
            "alone, so the model counts something that is not allocated."
        )
    return "\n".join(lines)


def _inputs_from_args(args: argparse.Namespace) -> budget.AcquisitionInputs:
    """Build the settings to estimate from the saved config and the overrides."""
    config = cf_config.load_config()
    probe = config.get_probe(config.system.default_probe)
    period_us = (
        args.period_us
        or txrx_timing.quantize_txrx_rate(probe.txrx_frame_rate_hz).period_us
    )
    return budget.AcquisitionInputs(
        frequency_mhz=args.frequency or probe.transmit_frequency_mhz,
        sampling_mode=budget.default_sampling_mode(config.system.default_probe),
        n_transmissions=args.angles or probe.n_transmissions,
        n_repeats=args.repeats or probe.n_repeats,
        txrx_period_us=period_us,
        depth_mm=args.depth or config.sequence.imaging_depth_mm,
        sound_speed_m_s=config.sequence.sound_speed_m_s,
        echo_delay_us=budget.echo_delay_us(config.system.default_probe),
    )


def main() -> None:
    """Watch the GPU while Effusive starts, then report."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--angles", type=int, help="plane-wave angles per ensemble")
    parser.add_argument("--repeats", type=int, help="ensemble size")
    parser.add_argument("--depth", type=float, help="imaging depth [mm]")
    parser.add_argument("--frequency", type=float, help="transmit frequency [MHz]")
    parser.add_argument("--period-us", type=int, help="TX/RX period [us]")
    args = parser.parse_args()

    inputs = _inputs_from_args(args)
    buffers, with_overhead = estimate_for(inputs)
    print(
        f"Settings: {inputs.n_transmissions} angles x {inputs.n_repeats} repeats, "
        f"{inputs.depth_mm:.1f} mm, {inputs.frequency_mhz:.3f} MHz, "
        f"{inputs.txrx_period_us} us."
    )
    print(
        f"Estimated GPU need: {budget.format_bytes(buffers)} of buffers, "
        f"{budget.format_bytes(with_overhead)} with the CUDA context and allowance."
    )

    baseline_gpu, baseline_apps = read_gpu()
    baseline_pids = set(baseline_apps)
    free = budget.gpu_memory_bytes()
    print(
        f"GPU in use now: {budget.format_bytes(baseline_gpu)}"
        + (f", free {budget.format_bytes(free[0])}" if free else "")
        + ". Now press Run in Effusive; Ctrl+C to finish early."
    )

    samples: list[tuple[int, dict[int, int]]] = []
    last_growth = time.monotonic()
    worker_max = 0
    try:
        while True:
            gpu, apps = read_gpu()
            samples.append((gpu, apps))
            total = sum(u for pid, u in apps.items() if pid not in baseline_pids)
            if total > worker_max:
                worker_max, last_growth = total, time.monotonic()
            if worker_max > 0 and time.monotonic() - last_growth > STEADY_S:
                break
            time.sleep(POLL_S)
    except KeyboardInterrupt:
        pass

    result = summarize(baseline_pids, baseline_gpu, samples)
    print()
    print(format_report(result, buffers, with_overhead, free[0] if free else None))


if __name__ == "__main__":
    main()
