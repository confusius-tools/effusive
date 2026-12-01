"""Tests for `effusive.bids.next_free_run`."""

from __future__ import annotations

from pathlib import Path

from effusive import bids


def _touch_run(root: Path, run: int) -> None:
    """Create a file that makes `run` count as taken for subject 01, session 01."""
    directory = bids.build_bids_dir(root, "01", "01", bids.FUSI_DATATYPE)
    stem = bids.build_bids_stem(
        subject="01",
        session="01",
        task="awake",
        acq="",
        run=run,
        proc="",
        datatype=bids.FUSI_DATATYPE,
    )
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{stem}_seq.mat").touch()


def _next(root: Path, start: int) -> int:
    return bids.next_free_run(
        root,
        datatype=bids.FUSI_DATATYPE,
        subject="01",
        session="01",
        task="awake",
        start=start,
    )


def test_returns_start_when_free(tmp_path: Path) -> None:
    """An unused run index is returned unchanged."""
    assert _next(tmp_path, 1) == 1


def test_skips_taken_runs(tmp_path: Path) -> None:
    """Consecutive taken runs are skipped."""
    for run in (1, 2, 3):
        _touch_run(tmp_path, run)
    assert _next(tmp_path, 1) == 4


def test_does_not_go_backwards(tmp_path: Path) -> None:
    """A free run before `start` is not returned."""
    _touch_run(tmp_path, 5)
    assert _next(tmp_path, 5) == 6
    assert _next(tmp_path, 7) == 7
