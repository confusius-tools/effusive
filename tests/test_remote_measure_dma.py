"""Tests for the remote command that measures the DMA link."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from effusive.napari import remote_control

MEASURE_DMA = remote_control.COMMANDS["measure_dma"][0]


def _widget(simulate: bool = False) -> SimpleNamespace:
    """Return an idle widget whose Measure start is refused."""
    return SimpleNamespace(
        _run_button_state="ready",
        _config=SimpleNamespace(system=SimpleNamespace(simulate_mode=simulate)),
        measure_dma_link=MagicMock(),
        _log_text=MagicMock(
            toPlainText=lambda: "[12:00:00.000] [viewer] Cannot measure the DMA link."
        ),
    )


def test_refused_in_simulation() -> None:
    """Simulation has no link to measure, as the button says."""
    widget = _widget(simulate=True)
    with pytest.raises(remote_control.RemoteError, match="simulation"):
        MEASURE_DMA(widget, {})
    widget.measure_dma_link.assert_not_called()


def test_a_refused_start_gives_the_console_reason() -> None:
    """A measurement that did not start fails with the reason the console shows."""
    widget = _widget()
    with (
        patch.object(remote_control.runtime, "drain_log"),
        pytest.raises(remote_control.RemoteError, match="Cannot measure the DMA link"),
    ):
        MEASURE_DMA(widget, {})
    widget.measure_dma_link.assert_called_once()
