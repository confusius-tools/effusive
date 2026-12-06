"""Run the endurance benchmark in a subprocess and read what it measured.

`effusive.endurance_worker` does the measuring in MATLAB and writes JSON. This module
starts it, and turns the JSON into the inputs of `effusive.endurance.judge`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from effusive.endurance import EnduranceTimes

DEFAULT_ENDURANCE_GIB = 100
"""Volume the benchmark writes. It has to outlast the cache of the drive, which is
tens of GiB on a consumer SSD."""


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
        options: dict[str, Any] = {}
        if os.name == "posix":
            options["start_new_session"] = True
        elif os.name == "nt":
            options["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        process = subprocess.Popen(
            [sys.executable, "-u", "-m", "effusive.endurance_worker", json.dumps(full)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=os.environ,
            **options,
        )
        if on_start is not None:
            on_start(process)
        tail: list[str] = []
        assert process.stdout is not None  # noqa: S101 (PIPE was requested above)
        for line in process.stdout:
            text = line.rstrip("\n")
            tail = [*tail, text][-8:]
            if on_line is not None:
                on_line(text)
        code = process.wait()
        if code != 0 or not result_file.is_file():
            detail = "\n".join(tail)
            raise RuntimeError(
                f"The benchmark did not finish (exit code {code}).\n{detail}"
            )
        return json.loads(result_file.read_text())
