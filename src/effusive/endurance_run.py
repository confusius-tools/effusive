"""Run the endurance benchmark in a subprocess and read what it measured.

`effusive.endurance_worker` does the measuring in MATLAB and writes JSON. This module
starts it, and turns the JSON into the inputs of `effusive.endurance.judge`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from effusive.endurance import EnduranceTimes
from effusive.worker_process import start_worker

DEFAULT_ENDURANCE_GIB = 400
"""Volume the benchmark writes. It has to outlast the fast cache of the drive: the
Samsung PM9A1 of a test machine slowed down after about 250 GB."""

MAX_TEST_S = 300
"""Acquisition time after which the benchmark stops, whatever it wrote. The cache only
matters for a sequence that writes faster than the drive once the cache is full, and
any such sequence writes `DEFAULT_ENDURANCE_GIB` well within this time. Without it, a
sequence saving only Power Doppler would run for hours."""

BENCHMARK_FOLDER = "effusive_benchmark"
"""Folder under the storage folder that `measureEndurance.m` writes into."""


def times_from_result(
    result: dict[str, Any], dma_bandwidth_bytes_s: float
) -> EnduranceTimes:
    """Build the timings of a run from the JSON that MATLAB wrote.

    Parameters
    ----------
    result : dict
        Decoded `measureEndurance` result.
    dma_bandwidth_bytes_s : float
        Bandwidth of the link from the Verasonics hardware to the host. The DMA is
        modelled, not measured: it moves the RF of an ensemble whether or not it is
        saved.

    Returns
    -------
    EnduranceTimes
        The measurements, with the modelled DMA time.

    Raises
    ------
    ValueError
        If the result lacks a field or the bandwidth is not positive.
    """
    if dma_bandwidth_bytes_s <= 0:
        raise ValueError("The DMA bandwidth must be positive.")
    try:
        service = result["serviceS"]
        # MATLAB encodes a single value as a number, not a list.
        service = [service] if isinstance(service, (int, float)) else service
        return EnduranceTimes(
            service_s=tuple(float(value) for value in service),
            write_latency_s=float(result["writeLatencyS"]),
            bytes_per_ensemble=int(result["bytesPerEnsemble"]),
            period_s=float(result["periodS"]),
            dma_s=float(result["rfBytes"]) / dma_bandwidth_bytes_s,
            n_buffers=int(result["nBuffers"]),
        )
    except KeyError as exc:
        raise ValueError(f"The benchmark result lacks {exc}.") from exc


def run_worker(
    config: dict[str, Any],
    on_line: Callable[[str], None] | None = None,
    on_start: Callable[[subprocess.Popen[str]], None] | None = None,
) -> dict[str, Any]:
    """Run the MATLAB benchmark worker and return its result.

    Parameters
    ----------
    config : dict
        Worker configuration, see `effusive.endurance_worker`. `resultFile` is chosen
        here.
    on_line : callable, optional
        Called with each line the worker prints.
    on_start : callable, optional
        Called with the process once it runs, so that the caller can cancel it.

    Returns
    -------
    dict
        Decoded result of `measureEndurance`.

    Raises
    ------
    RuntimeError
        If the worker exits with an error or writes no result. The message ends with
        the last lines the worker printed.
    """
    with tempfile.TemporaryDirectory(prefix="effusive_endurance_") as folder:
        result_file = Path(folder) / "result.json"
        full = {**config, "resultFile": str(result_file)}
        command = [
            sys.executable,
            "-u",
            "-m",
            "effusive.endurance_worker",
            json.dumps(full),
        ]
        tail: list[str] = []
        try:
            with start_worker(command) as process:
                if on_start is not None:
                    on_start(process)
                assert process.stdout is not None  # noqa: S101 (PIPE was requested above)
                for line in process.stdout:
                    text = line.rstrip("\n")
                    tail = [*tail, text][-8:]
                    if on_line is not None:
                        on_line(text)
                code = process.wait()
        finally:
            if config.get("storagePath"):
                remove_benchmark_folder(Path(config["storagePath"]), on_line)
        if code != 0 or not result_file.is_file():
            detail = "\n".join(tail)
            raise RuntimeError(
                f"The benchmark did not finish (exit code {code}).\n{detail}"
            )
        return json.loads(result_file.read_text())


def remove_benchmark_folder(
    storage_path: Path, on_line: Callable[[str], None] | None = None
) -> None:
    """Delete what the benchmark wrote, however its worker ended.

    MATLAB removes the folder when the run ends normally, but not when the worker is
    cancelled (killed) or crashes, and the folder holds up to
    `DEFAULT_ENDURANCE_GIB`.

    Parameters
    ----------
    storage_path : pathlib.Path
        Storage folder the benchmark ran in.
    on_line : callable, optional
        Called with a message when the folder cannot be removed.
    """
    folder = storage_path / BENCHMARK_FOLDER
    for _ in range(20):
        if not folder.exists():
            return
        shutil.rmtree(folder, ignore_errors=True)
        # A killed MATLAB can hold its files open a moment longer.
        time.sleep(0.5)
    if on_line is not None:
        on_line(f"Could not remove {folder}; delete it by hand.")
