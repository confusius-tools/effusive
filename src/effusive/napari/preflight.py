"""Pre-flight readout and gates of the napari widget.

The arithmetic is in `effusive.budget`. This module turns a budget into text for the
pre-flight group above the console, and decides whether starting or recording is
allowed.
"""

from __future__ import annotations

import html
import os
from typing import TYPE_CHECKING

from napari.utils.notifications import show_error, show_warning
from qtpy.QtCore import Qt
from qtpy.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from effusive import budget

if TYPE_CHECKING:
    from effusive.napari.widget import EffusiveWidget

STATUS_COLORS = {"ok": "#44d17a", "warning": "#f0b04a", "error": "#ff5a5a"}
"""Colours of the readout headline, as for the viewer status text."""

IDLE_LABELS = {
    "ok": "Ready",
    "warning": "Pre-flight warnings",
    "error": "Pre-flight errors",
}

_HEADLINES = {
    "ok": "Pre-flight: ready",
    "warning": "Pre-flight: warnings",
    "error": "Pre-flight: error",
}

_LIGHT_COLORS = {"ok": "#16713b", "warning": "#855600", "error": "#b22222"}
_MARKS = {"ok": "✓", "error": "×", "warning": "⚠", "info": "ℹ"}


class PreflightGroup(QGroupBox):
    """The startup budget and the system test, summed up in one line.

    The checks depend on the Sequence, Storage and System panels, so the group sits
    outside them, above the console. The details open from the summary.
    """

    def __init__(self) -> None:
        """Build the summary, and the checks and RF ensemble readout under it."""
        super().__init__("Pre-flight checks")
        layout = QVBoxLayout(self)
        summary_row = QHBoxLayout()
        self._summary = QLabel()
        self._summary.setTextFormat(Qt.TextFormat.RichText)
        self._summary.setWordWrap(True)
        self._details_button = QToolButton()
        self._details_button.setText("Details")
        self._details_button.setCheckable(True)
        self._details_button.setArrowType(Qt.ArrowType.RightArrow)
        self._details_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        )
        self._details_button.toggled.connect(self._show_details)
        summary_row.addWidget(self._summary, stretch=1)
        summary_row.addWidget(self._details_button)
        layout.addLayout(summary_row)
        self._details = QWidget()
        details_layout = QVBoxLayout(self._details)
        details_layout.setContentsMargins(0, 0, 0, 0)
        self._details.hide()
        self._headline = ""
        self._test_status = ""
        self._checks = QLabel()
        self._checks.setTextFormat(Qt.TextFormat.RichText)
        self._checks.setWordWrap(True)
        self._checks.setToolTip("Errors block startup; warnings do not.")
        self._ensemble = QLabel()
        self._ensemble.setWordWrap(True)
        self._ensemble.setToolTip(
            "Ensemble period · RF of one ensemble × ensembles in the receive ring · "
            "RF rate · share of the DMA link. The ring holds 4 ensembles, or fewer "
            "when 4 would pass the 4 GiB the Vantage can fill."
        )
        self._output_rate = QLabel()
        self._output_rate.setWordWrap(True)
        self._output_rate.setToolTip(
            "One image of each type per RF ensemble, assuming no stalls."
        )
        self._test_progress = QProgressBar()
        self._test_progress.setAccessibleName("System test progress")
        self._test_progress.hide()
        self.test_button = QPushButton("Test this machine")
        self.test_button.setToolTip(
            "Beamform, compute power Doppler and write random RF of this sequence's exact "
            "size to the storage folder, to find out whether the machine can sustain it. "
            "It writes up to 400 GiB, for at most 5 minutes of acquisition, and needs "
            "the GPU: stop the acquisition first."
        )
        details_layout.addWidget(self._checks)
        details_layout.addWidget(self._ensemble)
        details_layout.addWidget(self._output_rate)
        details_layout.addWidget(self.test_button)
        layout.addWidget(self._details)
        # Outside the details, so a running test shows its progress either way.
        layout.addWidget(self._test_progress)

    def _show_details(self, shown: bool) -> None:
        """Open or close the details under the summary.

        Parameters
        ----------
        shown : bool
            Whether the details are shown.
        """
        self._details.setVisible(shown)
        self._details_button.setArrowType(
            Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow
        )

    def _refresh_summary(self) -> None:
        """Show the pre-flight headline and the system test in one line."""
        self._summary.setText(
            " · ".join(p for p in (self._headline, self._test_status) if p)
        )

    def set_budget(self, result: budget.AcquisitionBudget, *, dark: bool) -> None:
        """Show the diagnostics alongside the planned RF ensemble.

        Parameters
        ----------
        result : budget.AcquisitionBudget
            The budget of the controls as they are.
        dark : bool
            Use colors suitable for a dark background.

        Returns
        -------
        None
            This method updates the labels in place.
        """
        findings = format_readout(result, dark=dark)
        self._checks.setText(findings)
        self._checks.setVisible(bool(findings))
        self._headline = format_headline(result, dark=dark)
        self._refresh_summary()
        dma = (
            f" · DMA {result.dma_utilization:.0%}"
            if result.dma_utilization is not None
            else ""
        )
        self._ensemble.setText(
            f"RF ensemble: {result.ensemble_period_s:.3g} s · "
            f"{budget.format_bytes(result.rf_ensemble_bytes)} × {result.n_buffers} · "
            f"{budget.format_bytes(result.rf_rate_bytes_s)}/s{dma}"
        )
        self._output_rate.setText(
            f"B-mode / Power Doppler: {1 / result.ensemble_period_s:.3g} Hz nominal"
        )

    def set_endurance(
        self,
        status_html: str,
        button_text: str,
        *,
        details: str,
        busy: bool,
        progress: tuple[int, int] | None,
    ) -> None:
        """Show the state and progress of the system test.

        Parameters
        ----------
        status_html : str
            Rich text saying what the test found, or that it is running or failed.
        button_text : str
            Label of the test button.
        details : str
            Optional measurement details for the status tooltip.
        busy : bool
            True while the test runs, when the button cancels it.
        progress : tuple of int or None
            Processed and total ensembles, or None while the count is unknown.
        """
        self._test_status = status_html
        self._summary.setToolTip(details)
        self._refresh_summary()
        self.test_button.setText(button_text)
        self.test_button.setProperty("busy", busy)
        if busy:
            completed, total = progress or (0, 0)
            self._test_progress.setRange(0, total)
            self._test_progress.setValue(completed)
        self._test_progress.setVisible(busy)


def format_headline(result: budget.AcquisitionBudget, *, dark: bool = True) -> str:
    """Format the overall status of a budget as coloured rich text.

    Parameters
    ----------
    result : budget.AcquisitionBudget
        The budget of the controls as they are.
    dark : bool, default: True
        Use colors suitable for a dark background.

    Returns
    -------
    str
        The mark and headline of the worst finding, in its colour.
    """
    colors = STATUS_COLORS if dark else _LIGHT_COLORS
    status = result.status
    return (
        f'<b style="color:{colors[status]}">{_MARKS[status]} {_HEADLINES[status]}</b>'
    )


def format_readout(result: budget.AcquisitionBudget, *, dark: bool = True) -> str:
    """Format the findings of a budget as rich text, errors first.

    Parameters
    ----------
    result : budget.AcquisitionBudget
        The budget of the controls as they are.
    dark : bool, default: True
        Use colors suitable for a dark background.

    Returns
    -------
    str
        One line per finding, coloured by severity. Empty when there is none.
    """
    colors = STATUS_COLORS if dark else _LIGHT_COLORS
    lines = []
    for finding in result.findings:
        severity = finding.severity
        line = f"<b>{_MARKS[severity]}</b> {html.escape(finding.message)}"
        if severity != "info":
            line = f'<span style="color:{colors[severity]}">{line}</span>'
        lines.append(line)
    return "<br>".join(lines)


def rf_queue_depth_override() -> int | None:
    """Return the RF write queue depth set through the environment, if any.

    Returns
    -------
    int or None
        `EF_RF_STORAGE_BUFFERS` as an integer, or None when it is unset or invalid.
    """
    try:
        return int(os.environ["EF_RF_STORAGE_BUFFERS"])
    except (KeyError, ValueError):
        return None


def startup_block_reason(widget: "EffusiveWidget", fresh: bool = False) -> str | None:
    """Return why the budget forbids starting, or None when it allows it.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the Sequence panel and its budget.
    fresh : bool, default: False
        Read the memory of the machine again first, as when Run is pressed.

    Returns
    -------
    str or None
        The first error, ready for a tooltip or the log.
    """
    panel = getattr(widget, "_sequence_panel", None)
    if panel is None:
        return None
    # The test holds the GPU, the storage drive and a MATLAB of its own.
    if panel.endurance.running:
        return "The system test is running. Wait for it, or cancel it."
    if fresh:
        panel.refresh_budget(fresh_resources=True)
    if panel.budget is None or not panel.budget.errors:
        return None
    return f"Pre-flight check failed: {panel.budget.errors[0].message}"


def allow_recording(widget: "EffusiveWidget", storage_root: str) -> bool:
    """Check the drive against the data rate as a recording starts.

    Errors refuse the recording. Warnings are shown and the recording goes on.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the Sequence panel and the log.
    storage_root : str
        Storage folder as typed.

    Returns
    -------
    bool
        False when the free space is too small to record.
    """
    panel = widget._sequence_panel
    if panel.budget is None:
        return True
    findings = budget.check_recording(
        panel.budget, budget.free_disk_bytes(storage_root)
    )
    for finding in findings:
        if finding.severity == "error":
            show_error(f"Cannot record: {finding.message}")
            return False
        if finding.severity == "warning":
            show_warning(finding.message)
    return True
