"""Exercise Stop, Close and viewer loss without MATLAB or hardware."""

from __future__ import annotations

import queue
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import Mock

import pytest

from effusive import worker_process
from effusive.napari import worker

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux watchdog")

_FAKE_WORKER = """
import subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
Path(sys.argv[1]).write_text(f'{child.pid}\\n')
while not Path(sys.argv[2]).exists():
    time.sleep(0.01)
"""


def _command(folder: Path) -> list[str]:
    """Set up a worker that exits on request and leaves behind a child."""
    return [
        sys.executable,
        "-c",
        _FAKE_WORKER,
        str(folder / "pid"),
        str(folder / "exit"),
    ]


def _until(condition: Callable[[], bool]) -> None:
    """Wait for a test process without allowing an unbounded test hang."""
    deadline = time.monotonic() + 10
    while not condition():
        if time.monotonic() >= deadline:
            pytest.fail("Timed out waiting for subprocess state")
        time.sleep(0.02)


def _child_pid(folder: Path) -> int:
    """Wait until the worker has started its child."""
    path = folder / "pid"
    _until(lambda: path.exists() and path.read_text().endswith("\n"))
    return int(path.read_text())


@pytest.mark.parametrize("mode", ["stop", "close", "stop_then_close", "timeout"])
def test_stop_and_close_reap_workers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: Literal["stop", "close", "stop_then_close", "timeout"],
) -> None:
    """Keep ownership until the worker and its child are gone."""
    worker_command = Mock()
    if mode == "timeout":
        monkeypatch.setattr(worker, "STOP_TIMEOUT_S", 0)
    else:
        worker_command.side_effect = lambda **_: (tmp_path / "exit").touch()
    finished = Mock()
    monkeypatch.setattr(worker, "finish_stop", finished)
    monkeypatch.setattr(worker.controls, "set_runtime_controls_enabled", Mock())
    monkeypatch.setattr(worker.controls, "set_run_button_state", Mock())
    with worker_process.start_worker(_command(tmp_path)) as process:
        pid = _child_pid(tmp_path)
        widget = SimpleNamespace(
            _worker=process,
            _stop_deadline=None,
            _stop_forced=False,
            _timer=None,
            _log_queue=queue.Queue(),
            _log_file=None,
            _dma_measurement=None,
            _shared_memory_reader=None,
            _shared_memory_segments=(),
            _set_viewer_status_overlay=Mock(),
            write_shared_memory_command=worker_command,
        )
        if mode != "close":
            worker.stop_acquisition(widget)
            assert widget._worker is process
            finished.assert_not_called()
        if mode in {"close", "stop_then_close"}:
            worker.stop_acquisition(widget, from_close=True)
            finished.assert_not_called()
        else:
            _until(lambda: worker.poll_stop(widget) and widget._worker is None)
            finished.assert_called_once_with(widget)
        worker_command.assert_called_once_with(vsExit=1)
        assert (process.returncode != 0) == (mode == "timeout")
        assert widget._worker is None
        assert not Path(f"/proc/{pid}").exists()


def test_worker_cannot_outlive_a_killed_viewer(tmp_path: Path) -> None:
    """A killed viewer closes the watchdog pipe without running cleanup callbacks."""
    viewer_script = """
import sys, time
from effusive.worker_process import start_worker
worker = start_worker(sys.argv[1:])
time.sleep(60)
"""
    with subprocess.Popen(
        [sys.executable, "-c", viewer_script, *_command(tmp_path)]
    ) as viewer:
        try:
            pid = _child_pid(tmp_path)
        finally:
            viewer.kill()
            viewer.wait(timeout=10)
        _until(lambda: not Path(f"/proc/{pid}").exists())
