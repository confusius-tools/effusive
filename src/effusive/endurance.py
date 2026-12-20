"""Verdict of the end-to-end endurance benchmark and its cache.

The benchmark runs in MATLAB (`effusive.benchmark.measureEndurance`): it pushes random RF
of the exact size of the sequence through EchoFrame, beamforming, PDI and the production
writer, and returns how long each ensemble took. Everything that interprets those times
lives here so that it can be tested without MATLAB or a GPU:

- `replay_ring` replays the times against the receive ring of the Verasonics hardware.
- `judge` turns the times into a verdict.
- `EnduranceCache` remembers verdicts per sequence and drive.

The ring replay and the verdict follow EchoFrame's `ring_replay.m` and
`storage_endurance.m`.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
import numpy.typing as npt
import platformdirs

Verdict = Literal["sustainable", "marginal", "not_sustainable", "does_not_fit"]

MARGIN_SUSTAINABLE = 1.25
"""The settled rate must exceed the rate needed by this factor to be called sustainable.
A judgement call: it leaves room for a drive that is slightly slower on another day."""

SETTLE_TAIL = 0.33
"""Fraction of the run, at its end, that defines the settled rate. The start is a burst
absorbed by the drive's cache, which is not a rate anything can be planned against."""

REPORT_EVERY = 8
"""Ensembles per interval when deciding whether the run ever kept up."""

CACHE_MAX_AGE_S = 30 * 24 * 3600
"""Cached verdicts older than this are not trusted: drives and their firmware age."""

CACHE_FREE_SPACE_TOLERANCE = 0.25
"""A cached verdict is stale when the free space of the drive changed by more than this
fraction, because a fuller drive writes slower."""


@dataclass(frozen=True)
class RingReplay:
    """What replaying the measured times against the receive ring shows.

    Attributes
    ----------
    overruns : int
        Acquisitions that would have started while every ring slot was still held.
    required_buffers : int
        Ring depth the run needed.
    buffers : int
        Ring depth the sequence has.
    lifetime_p50_s, lifetime_p99_s, lifetime_max_s : float
        How long a slot is held, from the start of its acquisition to the end of its
        write.
    lateness_max_s, lateness_mean_s : float
        How long an ensemble waits for the processing of the previous one.
    mean_service_s : float
        Mean processing time of one ensemble.
    stable : bool
        Whether the lateness stops growing at the end of the run.
    """

    overruns: int
    required_buffers: int
    buffers: int
    lifetime_p50_s: float
    lifetime_p99_s: float
    lifetime_max_s: float
    lateness_max_s: float
    lateness_mean_s: float
    mean_service_s: float
    stable: bool


@dataclass(frozen=True)
class EnduranceTimes:
    """The measurements of one benchmark run.

    Attributes
    ----------
    service_s : tuple of float
        Wall-clock time of `process()` for each ensemble, with the writer on.
    write_latency_s : float
        Mean time from queueing an RF write to its completion.
    bytes_per_ensemble : int
        Bytes written for one ensemble, all streams together.
    period_s : float
        Acquisition time of one ensemble.
    dma_s : float
        Modelled time for the hardware to move one ensemble to the host.
    n_buffers : int
        Depth of the receive ring.
    """

    service_s: tuple[float, ...]
    write_latency_s: float
    bytes_per_ensemble: int
    period_s: float
    dma_s: float
    n_buffers: int


@dataclass(frozen=True)
class EnduranceVerdict:
    """Whether the machine can run the sequence, and the numbers behind it.

    Attributes
    ----------
    verdict : {"sustainable", "marginal", "not_sustainable", "does_not_fit"}
        `sustainable` keeps up with room to spare and never overruns the ring.
        `marginal` keeps up with less than 25% to spare or fills the ring.
        `not_sustainable` settles below the rate needed or overruns the ring.
        `does_not_fit` never kept up, not even at the start.
    settled_bytes_s : float
        Write rate over the last part of the run.
    need_bytes_s : float
        Rate the sequence produces.
    margin : float
        `settled_bytes_s / need_bytes_s`.
    turned_at : int or None
        Ensemble after which the run fell behind, when it had kept up before.
    replay : RingReplay
        The ring replay of the settled part of the run.
    ensembles : int
        Ensembles measured.
    """

    verdict: Verdict
    settled_bytes_s: float
    need_bytes_s: float
    margin: float
    turned_at: int | None
    replay: RingReplay
    ensembles: int


def _percentile(values: npt.NDArray[np.float64], percent: float) -> float:
    """Linear-interpolated percentile of `values`."""
    return float(np.percentile(values, percent))


def replay_ring(
    service_s: npt.ArrayLike,
    write_s: float,
    period_s: float,
    dma_s: float,
    n_buffers: int,
) -> RingReplay:
    """Replay measured processing times against the receive ring.

    Acquisition of ensemble `k` runs during `[k T, (k + 1) T]`. Its data reach the host
    one DMA later, are processed in order, and its ring slot is released once the write
    completes. An overrun is an acquisition that starts while every slot is held: the
    hardware would overwrite a frame that is still in use.

    Parameters
    ----------
    service_s : array-like of float
        Processing time of each ensemble [s].
    write_s : float
        Time from the end of processing to the end of the write [s].
    period_s : float
        Acquisition time of one ensemble [s].
    dma_s : float
        Time to move one ensemble to the host [s].
    n_buffers : int
        Depth of the receive ring.

    Returns
    -------
    RingReplay
        Overruns, the ring depth needed, slot lifetimes and lateness.

    Raises
    ------
    ValueError
        If there are no processing times, or the period is not positive.
    """
    service = np.asarray(service_s, dtype=np.float64).ravel()
    if service.size == 0:
        raise ValueError("There are no service times to replay.")
    if period_s <= 0:
        raise ValueError("The period must be positive.")

    n = service.size
    start_acquisition = np.arange(n) * period_s
    arrival = start_acquisition + period_s + dma_s
    release = np.zeros(n)
    lateness = np.zeros(n)
    busy = np.zeros(n, dtype=int)
    finish = -np.inf
    released = 0
    overruns = 0

    for k in range(n):
        # Releases only grow with `k`, so one pointer is enough.
        while released < k and release[released] <= start_acquisition[k]:
            released += 1
        busy[k] = k - released
        if busy[k] >= n_buffers:
            overruns += 1
        start = max(arrival[k], finish)
        lateness[k] = start - arrival[k]
        finish = start + service[k]
        release[k] = finish + write_s

    lifetime = release - start_acquisition
    quarter = max(1, n // 4)
    return RingReplay(
        overruns=overruns,
        required_buffers=int(busy.max()) + 1,
        buffers=int(n_buffers),
        lifetime_p50_s=_percentile(lifetime, 50),
        lifetime_p99_s=_percentile(lifetime, 99),
        lifetime_max_s=float(lifetime.max()),
        lateness_max_s=float(lateness.max()),
        lateness_mean_s=float(lateness.mean()),
        mean_service_s=float(service.mean()),
        stable=bool(
            lateness[-quarter:].mean() <= lateness[:quarter].mean() + 0.5 * period_s
        ),
    )


def _kept_up(times: EnduranceTimes, need_bytes_s: float) -> tuple[bool, int | None]:
    """Whether any reporting interval kept up, and when the run turned.

    A run that was behind from its first interval never turned: saying that it fell
    behind after a few ensembles would invite someone to record that many and expect
    them to be fine.
    """
    service = np.asarray(times.service_s)
    kept_up = False
    turned_at: int | None = None
    for start in range(0, service.size, REPORT_EVERY):
        end = min(start + REPORT_EVERY, service.size)
        rate = (
            (end - start)
            * times.bytes_per_ensemble
            / max(float(service[start:end].sum()), np.finfo(float).eps)
        )
        if rate >= need_bytes_s:
            kept_up = True
        elif kept_up and turned_at is None:
            turned_at = end
    return kept_up, turned_at


def judge(times: EnduranceTimes) -> EnduranceVerdict:
    """Turn the measured times into a verdict.

    Parameters
    ----------
    times : EnduranceTimes
        Measurements of one benchmark run.

    Returns
    -------
    EnduranceVerdict
        The verdict and the numbers behind it.

    Raises
    ------
    ValueError
        If there are no measured ensembles.
    """
    service = np.asarray(times.service_s, dtype=np.float64)
    if service.size == 0:
        raise ValueError("There are no measured ensembles.")

    need = times.bytes_per_ensemble / times.period_s
    tail_from = max(0, round(service.size * (1 - SETTLE_TAIL)))
    tail = service[tail_from:]
    settled = (
        tail.size
        * times.bytes_per_ensemble
        / max(float(tail.sum()), np.finfo(float).eps)
    )
    margin = settled / need
    replay = replay_ring(
        tail, times.write_latency_s, times.period_s, times.dma_s, times.n_buffers
    )
    kept_up, turned_at = _kept_up(times, need)

    verdict: Verdict
    if not kept_up:
        verdict = "does_not_fit"
    elif margin < 1 or replay.overruns > 0 or not replay.stable:
        verdict = "not_sustainable"
    elif margin < MARGIN_SUSTAINABLE or replay.required_buffers >= times.n_buffers:
        verdict = "marginal"
    else:
        verdict = "sustainable"
    return EnduranceVerdict(
        verdict=verdict,
        settled_bytes_s=settled,
        need_bytes_s=need,
        margin=margin,
        turned_at=turned_at,
        replay=replay,
        ensembles=int(service.size),
    )


def signature(sequence: dict[str, object], storage_dir: Path) -> str:
    """Identify what a verdict is valid for: the sequence and the drive.

    Parameters
    ----------
    sequence : dict
        Everything that changes the data or the work: sizes, rates and the streams
        saved.
    storage_dir : pathlib.Path
        Folder the benchmark wrote to. The path and device identify the location.

    Returns
    -------
    str
        A short hash.
    """
    folder = storage_dir.resolve()
    device = folder.stat().st_dev if folder.exists() else None
    payload = json.dumps(
        {"sequence": sequence, "folder": str(folder), "device": device}, sort_keys=True
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class CachedVerdict:
    """A verdict with what it was measured on.

    Attributes
    ----------
    verdict : EnduranceVerdict
        The measured verdict.
    measured_at : float
        Unix time of the measurement.
    free_bytes : int
        Free space of the drive when it was measured.
    """

    verdict: EnduranceVerdict
    measured_at: float
    free_bytes: int


class EnduranceCache:
    """Verdicts remembered per sequence and storage folder in the user's cache.

    Parameters
    ----------
    path : pathlib.Path, optional
        JSON file holding the verdicts. Defaults to `endurance.json` in the user cache
        folder.
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or (
            Path(platformdirs.user_cache_dir("effusive")) / "endurance.json"
        )

    def _read(self) -> dict[str, dict[str, Any]]:
        """Read the file, treating a missing or damaged one as empty."""
        try:
            data = json.loads(self._path.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def store(
        self,
        key: str,
        verdict: EnduranceVerdict,
        free_bytes: int,
        now: float | None = None,
    ) -> None:
        """Remember a verdict.

        Parameters
        ----------
        key : str
            Result of `signature`.
        verdict : EnduranceVerdict
            The measured verdict.
        free_bytes : int
            Free space of the drive now.
        now : float, optional
            Unix time, for tests. Defaults to the current time.
        """
        entries = self._read()
        entries[key] = {
            "verdict": asdict(verdict),
            "measured_at": time.time() if now is None else now,
            "free_bytes": int(free_bytes),
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(entries, indent=2))

    def lookup(
        self, key: str, free_bytes: int, now: float | None = None
    ) -> CachedVerdict | None:
        """Return the remembered verdict if it still applies.

        Parameters
        ----------
        key : str
            Result of `signature`.
        free_bytes : int
            Free space of the drive now.
        now : float, optional
            Unix time, for tests. Defaults to the current time.

        Returns
        -------
        CachedVerdict or None
            `None` when nothing is remembered, it is too old, or the free space changed
            by more than `CACHE_FREE_SPACE_TOLERANCE`.
        """
        entry = self._read().get(key)
        if entry is None:
            return None
        try:
            raw = entry["verdict"]
            measured_at = float(entry["measured_at"])
            stored_free = int(entry["free_bytes"])
            replay = RingReplay(**raw.pop("replay"))
            verdict = EnduranceVerdict(replay=replay, **raw)
        except (KeyError, TypeError, ValueError, AttributeError):
            return None
        current = time.time() if now is None else now
        if current - measured_at > CACHE_MAX_AGE_S:
            return None
        if stored_free <= 0 or (
            abs(free_bytes - stored_free) / stored_free > CACHE_FREE_SPACE_TOLERANCE
        ):
            return None
        return CachedVerdict(verdict, measured_at, stored_free)
