"""Pre-flight readout and gates of the napari widget.

The arithmetic is in `effusive.budget`. This module turns a budget into text for the
Sequence panel, and decides whether starting or recording is allowed.
"""

from __future__ import annotations

import html
import os
from typing import TYPE_CHECKING

from napari.utils.notifications import show_error, show_warning

from effusive import budget

if TYPE_CHECKING:
    from effusive.napari.widget import EffusiveWidget

STATUS_COLORS = {"ok": "#44d17a", "warning": "#f0b04a", "error": "#ff5a5a"}
"""Colours of the readout headline, as for the viewer status text."""

_HEADLINES = {
    "ok": "Pre-flight: ready",
    "warning": "Pre-flight: check the warnings",
    "error": "Pre-flight: cannot start",
}

_MARKS = {"error": "✖", "warning": "⚠", "info": "•"}


def format_readout(result: budget.AcquisitionBudget) -> str:
    """Format a budget as rich text for the readout.

    Parameters
    ----------
    result : budget.AcquisitionBudget
        The budget of the controls as they are.

    Returns
    -------
    str
        A coloured headline and one line per finding, errors first.
    """
    lines = [
        f'<b style="color:{STATUS_COLORS[result.status]}">'
        f"● {_HEADLINES[result.status]}</b>"
    ]
    lines.extend(
        f"{_MARKS[finding.severity]} {html.escape(finding.message)}"
        for finding in result.findings
    )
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
