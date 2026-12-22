"""Tests for the DMA measurement's place in the run's lifecycle."""

from __future__ import annotations

import queue
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from effusive.napari import dma_link, worker


def test_the_result_reaches_the_log_file(tmp_path: Path) -> None:
    """The measurement is judged before the run's log file closes."""
    log_path = tmp_path / "run.log"
    widget = SimpleNamespace(
        _timer=None,
        _worker=None,
        _stop_deadline=None,
        _stop_forced=False,
        _shared_memory_reader=None,
        _shared_memory_segments=(),
        _log_queue=queue.Queue(),
        _log_text=MagicMock(),
        _log_file=log_path.open("w"),
        _dma_measurement=dma_link.MeasurementRun(rf_bytes=2**30, nominal_period_s=0.1),
        _system_panel=MagicMock(),
    )
    with patch.object(dma_link, "show_warning") as warning:
        worker.release_acquisition(widget, unlink=False)
    assert widget._log_file is None
    assert widget._dma_measurement is None
    warning.assert_called_once()
    assert warning.call_args.args[0] in log_path.read_text()


def test_the_crop_roi_is_shown_again_after_the_measurement() -> None:
    """The crop ROI hidden for the DMA check comes back when it ends."""
    layer = SimpleNamespace(visible=False)
    widget = SimpleNamespace(
        _dma_measurement=dma_link.MeasurementRun(
            rf_bytes=2**30, nominal_period_s=0.1, hidden_layer=layer
        ),
        _log_queue=queue.Queue(),
        _log_file=None,
        _system_panel=MagicMock(),
    )
    with patch.object(dma_link, "show_warning"):
        dma_link.finish_measurement(widget)
    assert layer.visible
