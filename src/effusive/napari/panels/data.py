"""Data-to-save section for the Effusive napari widget."""

from __future__ import annotations

from typing import TYPE_CHECKING

from qtpy.QtWidgets import (
    QCheckBox,
    QGroupBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from effusive import budget
from effusive.napari import commands

if TYPE_CHECKING:
    from effusive.napari.widget import EffusiveWidget


class DataPanel(QWidget):
    """Choice of data streams to save.

    This is a section of the Storage panel, not an accordion panel of its own. The
    record button lives in the widget header.

    Parameters
    ----------
    widget : EffusiveWidget
        Parent widget owning the config and viewer.
    """

    def __init__(self, widget: "EffusiveWidget") -> None:
        super().__init__()
        self._widget = widget
        self._setup_ui()

    def _setup_ui(self) -> None:
        widget = self._widget
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        save_group = QGroupBox("Data to save")
        save_layout = QVBoxLayout(save_group)
        save_layout.setSpacing(4)
        save_layout.setContentsMargins(8, 12, 8, 8)

        self._save_rf_checkbox = QCheckBox("RF")
        self._save_rf_checkbox.stateChanged.connect(
            lambda _: commands.handle_save_options(widget)
        )
        save_layout.addWidget(self._save_rf_checkbox)

        self._save_rf_time_tag_checkbox = QCheckBox("RF timestamps")
        self._save_rf_time_tag_checkbox.setChecked(True)
        self._save_rf_time_tag_checkbox.stateChanged.connect(
            lambda _: commands.handle_save_options(widget)
        )
        save_layout.addWidget(self._save_rf_time_tag_checkbox)

        self._save_bf_checkbox = QCheckBox("Beamformed IQ")
        self._save_bf_checkbox.setChecked(True)
        self._save_bf_checkbox.stateChanged.connect(
            lambda _: commands.handle_save_options(widget)
        )
        save_layout.addWidget(self._save_bf_checkbox)

        self._save_pdi_checkbox = QCheckBox("Power Doppler")
        self._save_pdi_checkbox.setChecked(True)
        self._save_pdi_checkbox.stateChanged.connect(
            lambda _: commands.handle_save_options(widget)
        )
        save_layout.addWidget(self._save_pdi_checkbox)

        self._write_rate = QLabel()
        self._write_rate.setWordWrap(True)
        self._write_rate.setToolTip(
            "Estimated throughput for the selected streams, not measured drive speed."
        )
        save_layout.addWidget(self._write_rate)

        self._save_group = save_group
        layout.addWidget(save_group)

    def set_write_rate(self, bytes_per_second: float) -> None:
        """Show the estimated throughput for the selected recording streams.

        Parameters
        ----------
        bytes_per_second : float
            Estimated write rate of the selected streams [bytes/s]. Zero or less
            says that no stream is selected.

        Returns
        -------
        None
            This method updates the label in place.
        """
        text = (
            f"Estimated write rate: {budget.format_bytes(bytes_per_second)}/s"
            if bytes_per_second > 0
            else "No streams selected"
        )
        self._write_rate.setText(text)
