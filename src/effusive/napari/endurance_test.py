"""The system test of the pre-flight panel, which finds out if the machine can run a sequence.

The measuring is done by `effusive.endurance_worker` in a subprocess, the verdict by
`effusive.endurance`. This module owns the state of one test, remembers verdicts per
sequence and storage folder, and tells the pre-flight groups what to show.
"""

from __future__ import annotations

import dataclasses
import datetime
import html
import re
import subprocess
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from qtpy.QtCore import QObject, Signal

from effusive import budget, endurance, endurance_run, worker_process
from effusive.napari import runtime as runtime_polling
from effusive.napari import worker as worker_helpers

if TYPE_CHECKING:
    from effusive.napari.panels.sequence import SequencePanel
    from effusive.napari.widget import EffusiveWidget

_VERDICT_TEXT = {
    "sustainable": ("ok", "can run this sequence"),
    "marginal": ("warning", "can run this sequence, with little to spare"),
    "not_sustainable": ("error", "cannot sustain this sequence"),
    "does_not_fit": ("error", "cannot keep up with this sequence, even at the start"),
}


def describe(verdict: endurance.EnduranceVerdict) -> str:
    """Summarize a verdict in a sentence.

    Parameters
    ----------
    verdict : endurance.EnduranceVerdict
        The verdict to describe.

    Returns
    -------
    str
        What the machine can do and the numbers behind it.
    """
    _, text = _VERDICT_TEXT[verdict.verdict]
    rate = budget.format_bytes(verdict.settled_bytes_s)
    need = budget.format_bytes(verdict.need_bytes_s)
    detail = f"settled at {rate}/s for {need}/s needed ({verdict.margin:.2f}×)"
    replay = verdict.replay
    if replay.delayed:
        detail += (
            f", would delay {replay.delayed} of {replay.ensembles} ensembles, "
            f"losing {60 * replay.lost_s / replay.duration_s:.1f} s a minute"
        )
    if verdict.turned_at is not None:
        detail += f", fell behind after {verdict.turned_at} ensembles"
    return f"{text} ({detail})"


class EnduranceTest(QObject):
    """State and actions of the system test.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that provides the controls, the configuration and the log.
    sequence_panel : SequencePanel
        Source of the sequence settings and Qt parent of the test.

    Attributes
    ----------
    progress : tuple of int or None
        Processed and total ensembles, or None before measurement starts.
    """

    changed = Signal()
    _logged = Signal()
    _worker_status = Signal(str)
    _finished = Signal(object, object)

    def __init__(self, widget: EffusiveWidget, sequence_panel: SequencePanel) -> None:
        """Start idle, with nothing measured."""
        super().__init__(sequence_panel)
        self._widget = widget
        self._sequence_panel = sequence_panel
        self._cache = endurance.EnduranceCache()
        self._process: subprocess.Popen[str] | None = None
        self._cancelled = False
        self._error = ""
        # The settings `_error` is about: other settings show their own verdict.
        self._error_for: tuple[dict[str, Any], Path] | None = None
        self._stage = ""
        self.progress: tuple[int, int] | None = None
        self.running = False
        self._worker_status.connect(self._update_progress)
        self._finished.connect(self._on_finished)
        self._logged.connect(self._show_log)

    def _log(self, message: str) -> None:
        """Write a line to the viewer log."""
        stamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
        self._widget._log_queue.put(f"[{stamp}] [viewer] System test: {message}\n")
        self._logged.emit()

    def _show_log(self) -> None:
        """Show the queued lines on the Qt thread.

        Only the acquisition timer drains the log otherwise, and the test runs while
        no acquisition does: without this its lines, crash output included, never
        reach the log pane.
        """
        runtime_polling.drain_log(self._widget)

    def _sequence_and_folder(self) -> tuple[dict[str, Any], Path] | None:
        """Describe what is tested, or None when the storage folder is not set."""
        folder_text = self._widget._metadata_panel._storage_edit.text().strip()
        if not folder_text:
            return None
        sequence = dataclasses.asdict(self._sequence_panel.acquisition_inputs())
        sequence["probe"] = self._sequence_panel._probe_combo.currentText()
        # The verdict replays the transfers at this rate: a new measurement voids it.
        sequence["dma_bandwidth_gib_s"] = (
            self._widget._config.system.dma_bandwidth_gib_s
        )
        return sequence, Path(folder_text).expanduser()

    def cached(self) -> endurance.CachedVerdict | None:
        """Return the remembered verdict for the current settings, if still valid.

        Returns
        -------
        endurance.CachedVerdict or None
            The verdict measured for the current sequence and storage folder, or None.
        """
        described = self._sequence_and_folder()
        if described is None:
            return None
        sequence, folder = described
        free = budget.free_disk_bytes(str(folder))
        if free is None:
            return None
        return self._cache.lookup(endurance.signature(sequence, folder), free)

    def blocked_reason(self) -> str | None:
        """Say why the test cannot start now.

        Returns
        -------
        str or None
            The reason, or None when it can start.
        """
        widget = self._widget
        if widget._run_button_state != "ready":
            return "Stop the acquisition first."
        if self._sequence_and_folder() is None:
            return "Choose a storage folder first."
        system = widget._config.system
        if not system.echoframe_mex_root.strip():
            return "Set the EchoFrame MEX folder in System."
        if not system.vantage_root.strip():
            return "Set the Vantage folder in System."
        return None

    def button_text(self) -> str:
        """Return the label of the test button for the current state.

        Returns
        -------
        str
            "Cancel the test" while it runs, "Test this machine" otherwise.
        """
        return "Cancel the test" if self.running else "Test this machine"

    def status(self, *, dark: bool) -> tuple[str, str]:
        """Render a compact status and optional tooltip details.

        Parameters
        ----------
        dark : bool
            Use colors suitable for a dark background.

        Returns
        -------
        tuple of str
            Rich text for the label and plain text for its tooltip.
        """
        colors = (
            {"ok": "#44d17a", "warning": "#f0b04a", "error": "#ff5a5a"}
            if dark
            else {"ok": "#16713b", "warning": "#855600", "error": "#b22222"}
        )
        if self.running:
            return f"<b>System test:</b> {html.escape(self._stage)}", ""
        if self._error and self._error_for == self._sequence_and_folder():
            return (
                f'<span style="color:{colors["error"]}"><b>System test failed:</b> '
                f"{html.escape(self._error)}</span>",
                "",
            )
        system = self._widget._config.system
        unmeasured, assumption = (
            ("", "")
            if system.dma_bandwidth_measured_on
            else (
                " (DMA link not measured)",
                f"Assumes the DMA link carries the default "
                f"{system.dma_bandwidth_gib_s:.2f} GiB/s: measure it in System.",
            )
        )
        cached = self.cached()
        if cached is None:
            return (
                f"<b>System test:</b> not run for these settings{unmeasured}",
                assumption,
            )
        severity, summary = _VERDICT_TEXT[cached.verdict.verdict]
        age = datetime.datetime.fromtimestamp(cached.measured_at).strftime(
            "%Y-%m-%d %H:%M"
        )
        details = f"{describe(cached.verdict)}\nMeasured {age}"
        return (
            f'<span style="color:{colors[severity]}"><b>System test:</b> {summary}'
            f"</span>{unmeasured}",
            f"{details}\n{assumption}" if assumption else details,
        )

    def toggle(self) -> None:
        """Start the test, or cancel it while it runs."""
        if self.running:
            self.cancel()
            return
        reason = self.blocked_reason()
        if reason is not None:
            self._error = reason
            self._error_for = self._sequence_and_folder()
            self.changed.emit()
            return
        self.start()

    def start(self) -> None:
        """Run the benchmark in a subprocess without blocking the viewer."""
        widget = self._widget
        described = self._sequence_and_folder()
        assert described is not None  # noqa: S101 (checked by `blocked_reason`)
        sequence, folder = described
        config = worker_helpers.build_worker_config(widget)
        config.update(
            samplingMode=sequence["sampling_mode"],
            saveRF=bool(sequence["save_rf"]),
            saveBF=bool(sequence["save_bf"]),
            savePDI=bool(sequence["save_pdi"]),
            saveRFTimeTag=bool(sequence["save_time_tags"]),
            enduranceGiB=endurance_run.DEFAULT_ENDURANCE_GIB,
            maxSeconds=endurance_run.MAX_TEST_S,
            storagePath=str(folder),
        )
        self.running = True
        self._cancelled = False
        self._error = ""
        self._error_for = described
        self._stage = "Starting…"
        self.progress = None
        self._log("started.")
        self.changed.emit()
        threading.Thread(
            target=self._work, args=(config, sequence, folder), daemon=True
        ).start()

    def cancel(self) -> None:
        """Stop a running test."""
        if not self.running:
            return
        self._cancelled = True
        process = self._process
        if process is not None:
            worker_process.force_stop_worker(process)

    def _work(
        self, config: dict[str, Any], sequence: dict[str, Any], folder: Path
    ) -> None:
        """Run on a thread: measure, judge and report through `_finished`."""
        try:
            raw = endurance_run.run_worker(
                config, on_line=self._on_line, on_start=self._remember_process
            )
            times = endurance_run.times_from_result(
                raw, self._widget._config.system.dma_bandwidth_gib_s * 1024**3
            )
            verdict = endurance.judge(times)
            free = budget.free_disk_bytes(str(folder)) or 0
            self._cache.store(endurance.signature(sequence, folder), verdict, free)
            self._finished.emit(verdict, "")
        except Exception as exc:
            self._finished.emit(None, str(exc))

    def _remember_process(self, process: subprocess.Popen[str]) -> None:
        """Keep the process so that `cancel` can end it."""
        self._process = process
        if self._cancelled:
            worker_process.force_stop_worker(process)

    def _on_line(self, line: str) -> None:
        """Forward a line of the worker to the log."""
        self._log(line)
        if line.startswith("[endurance] "):
            self._worker_status.emit(line.removeprefix("[endurance] "))

    def _update_progress(self, status: str) -> None:
        """Update the status and ensemble count on the Qt thread."""
        if not self.running:
            return
        match = re.fullmatch(r"Progress: (\d+)/([1-9]\d*)", status)
        if match:
            completed, total = map(int, match.groups())
            if completed > total:
                return
            self.progress = completed, total
            self._stage = "Measuring…" if completed < total else "Finalizing…"
        else:
            self._stage = status
        self.changed.emit()

    def _on_finished(
        self, verdict: endurance.EnduranceVerdict | None, error: str
    ) -> None:
        """Back on the Qt thread: record the outcome and refresh the readouts."""
        self.running = False
        self._process = None
        self.progress = None
        if self._cancelled:
            self._error = "cancelled."
        elif verdict is None:
            self._error = error.splitlines()[0] if error else "unknown error."
            self._log(f"failed: {error}")
        else:
            self._log(describe(verdict))
        self.changed.emit()
