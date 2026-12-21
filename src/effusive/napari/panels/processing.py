"""Live-processing panel for the Effusive napari widget."""

from __future__ import annotations

from typing import TYPE_CHECKING

from qtpy.QtCore import QSignalBlocker, Qt
from qtpy.QtGui import QColor
from qtpy.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from superqt import QRangeSlider

from effusive import budget
from effusive import config as cf_config
from effusive.napari import commands
from effusive.napari import controls
from effusive.napari import crop as crop_helpers
from effusive.napari import runtime as runtime_polling
from effusive.napari import theme
from effusive.napari.panels.common import (
    add_labeled_form_row,
    make_lock_hint,
    mark_dangerous_input,
    mark_dangerous_slider,
)

if TYPE_CHECKING:
    from effusive.napari.widget import EffusiveWidget


VOLTAGE_CONFIRM_RISE_V = 2.0
"""A voltage typed this much above the current one asks for confirmation [V]. The
arrows step by 0.1 V and the slider is dragged, so this only catches typing, such as a
deleted decimal point."""


class ProcessingPanel(QWidget):
    """Live-processing control panel with voltage, apertures, TGC, and crop.

    Parameters
    ----------
    widget : EffusiveWidget
        Parent widget owning the config and viewer.
    """

    def __init__(self, widget: "EffusiveWidget") -> None:
        super().__init__()
        self._widget = widget
        # TGC state.
        self._tgc_sliders: list[QSlider] = []
        self._tgc_spinboxes: list[QSpinBox] = []
        self._tgc_base_points: list[float] = []
        self._tgc_all_gain: float = 0.0
        self._updating_tgc_controls: bool = False
        # Lock lists.
        self._record_locked_widgets: list[QWidget] = []
        self._record_locked_labels: list[QLabel] = []
        self._setup_ui()

    def _setup_ui(self) -> None:
        widget = self._widget
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        self._live_lock_hint = make_lock_hint(
            "Voltage, apertures, TGC, SVD, and crop stay live until recording starts."
        )
        layout.addWidget(self._live_lock_hint)

        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setSpacing(6)

        proc_cfg = widget._config.acquisition

        volt_row = QHBoxLayout()
        self._voltage_slider = mark_dangerous_slider(QSlider(Qt.Orientation.Horizontal))
        self._voltage_slider.setRange(16, 250)
        default_voltage = max(float(proc_cfg.voltage_v), 1.6)
        self._voltage_spinbox = mark_dangerous_input(QDoubleSpinBox())
        # Starts at the lowest voltage at every launch and is not saved: a program
        # driving Effusive gets more only once someone here decides so.
        self._remote_voltage_limit_spinbox = QDoubleSpinBox()
        self._remote_voltage_limit_spinbox.setDecimals(1)
        self._remote_voltage_limit_spinbox.setSingleStep(0.1)
        self._remote_voltage_limit_spinbox.setSuffix(" V")
        self._remote_voltage_limit_spinbox.setToolTip(
            "Highest voltage a program driving Effusive through the remote control "
            "may set. It can only be changed here, and goes back to the lowest "
            "voltage each time Effusive is launched."
        )
        probe_combo = widget._sequence_panel._probe_combo
        self.set_voltage_limit(probe_combo.currentText())
        probe_combo.currentTextChanged.connect(self._on_probe_changed)
        self._voltage_slider.setValue(round(default_voltage * 10))
        self._voltage_spinbox.setDecimals(1)
        self._voltage_spinbox.setSingleStep(0.1)
        self._voltage_spinbox.setSuffix(" V")
        self._voltage_spinbox.setValue(default_voltage)
        self._voltage_slider.valueChanged.connect(
            lambda v: commands.handle_voltage(widget, v)
        )
        self._voltage_spinbox.valueChanged.connect(self._on_voltage_typed)
        volt_row.addWidget(self._voltage_slider)
        volt_row.addWidget(self._voltage_spinbox)
        add_labeled_form_row(
            form, self._record_locked_labels, "Voltage:", volt_row, dangerous=True
        )
        form.addRow("Remote voltage limit:", self._remote_voltage_limit_spinbox)

        tx_row = QHBoxLayout()
        self._tx_aperture_slider = mark_dangerous_slider(
            QSlider(Qt.Orientation.Horizontal)
        )
        self._tx_aperture_slider.setRange(0, 100)
        default_tx_aperture = int(proc_cfg.tx_aperture_percent)
        self._tx_aperture_slider.setValue(default_tx_aperture)
        self._tx_aperture_spinbox = mark_dangerous_input(QSpinBox())
        self._tx_aperture_spinbox.setRange(0, 100)
        self._tx_aperture_spinbox.setSuffix("%")
        self._tx_aperture_spinbox.setValue(default_tx_aperture)
        self._tx_aperture_slider.valueChanged.connect(
            lambda v: commands.handle_tx_aperture(widget, v)
        )
        self._tx_aperture_spinbox.valueChanged.connect(
            self._tx_aperture_slider.setValue
        )
        tx_row.addWidget(self._tx_aperture_slider)
        tx_row.addWidget(self._tx_aperture_spinbox)
        add_labeled_form_row(
            form, self._record_locked_labels, "TX aperture:", tx_row, dangerous=True
        )

        rx_row = QHBoxLayout()
        self._rx_aperture_slider = QSlider(Qt.Orientation.Horizontal)
        self._rx_aperture_slider.setRange(0, 100)
        default_rx_aperture = int(proc_cfg.rx_aperture_percent)
        self._rx_aperture_slider.setValue(default_rx_aperture)
        self._rx_aperture_spinbox = QSpinBox()
        self._rx_aperture_spinbox.setRange(0, 100)
        self._rx_aperture_spinbox.setSuffix("%")
        self._rx_aperture_spinbox.setValue(default_rx_aperture)
        self._rx_aperture_slider.valueChanged.connect(
            lambda v: commands.handle_rx_aperture(widget, v)
        )
        self._rx_aperture_spinbox.valueChanged.connect(
            self._rx_aperture_slider.setValue
        )
        rx_row.addWidget(self._rx_aperture_slider)
        rx_row.addWidget(self._rx_aperture_spinbox)
        add_labeled_form_row(form, self._record_locked_labels, "RX aperture:", rx_row)

        ensemble = widget._sequence_panel._ensemble_slider
        svd_row = QHBoxLayout()
        self._svd_range = QRangeSlider(Qt.Orientation.Horizontal)
        self._svd_range.setBarMovesAllHandles(False)
        self._svd_range.setAccessibleName("Retained SVD components [%]")
        self._svd_range.setToolTip(
            "Keep the highlighted share of the ensemble. The left handle excludes "
            "strong tissue components; the right handle excludes weak noise "
            "components."
        )
        # Tenths of a percent, so that one component stays reachable up to 1000.
        self._svd_range.setRange(0, 1000)
        self._svd_first = QDoubleSpinBox()
        self._svd_last = QDoubleSpinBox()
        for spin, name in (
            (self._svd_first, "Start of the retained SVD components"),
            (self._svd_last, "End of the retained SVD components"),
        ):
            spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
            spin.setFixedWidth(56)
            spin.setDecimals(1)
            spin.setRange(0.0, 100.0)
            spin.setAccessibleName(f"{name} [%]")
            spin.setToolTip(
                f"{name}, in % of the ensemble ranked from strongest (0) to "
                "weakest (100)."
            )
        svd_row.addWidget(self._svd_first)
        svd_row.addWidget(self._svd_range, stretch=1)
        svd_row.addWidget(self._svd_last)
        add_labeled_form_row(
            form, self._record_locked_labels, "SVD filter (%):", svd_row
        )

        self.svd_percents = (0.0, 0.0)
        self.svd_cutoffs = (0, 0)
        self._set_svd_percents(
            proc_cfg.svd_tissue_percent, proc_cfg.svd_noise_percent, announce=False
        )
        self._svd_range.valueChanged.connect(
            lambda bounds: self._set_svd_percents(bounds[0] / 10, 100 - bounds[1] / 10)
        )
        self._svd_first.valueChanged.connect(
            lambda first: self._set_svd_percents(first, self.svd_percents[1])
        )
        self._svd_last.valueChanged.connect(
            lambda last: self._set_svd_percents(self.svd_percents[0], 100 - last)
        )
        # The sequence cannot change during a run, and Run sends the counts.
        ensemble.valueChanged.connect(
            lambda _: self._set_svd_percents(*self.svd_percents, announce=False)
        )

        layout.addLayout(form)

        tgc_group = QGroupBox("TGC")
        tgc_layout = QFormLayout(tgc_group)
        tgc_layout.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        tgc_layout.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow
        )
        tgc_layout.setSpacing(6)
        initial_tgc_points = self.get_initial_tgc_points()
        saved_all_gain = proc_cfg.tgc_all_gain
        saved_gain_factor = self.compute_tgc_gain_factor(saved_all_gain)
        # Back-compute base points so re-applying the saved gain reproduces saved
        # absolute TGC values without double-scaling.
        self._tgc_base_points = [
            v / (saved_gain_factor * 1023.0) for v in initial_tgc_points
        ]
        self._tgc_all_gain = saved_all_gain

        tgc_all_row = QHBoxLayout()
        self._tgc_all_slider = QSlider(Qt.Orientation.Horizontal)
        self._tgc_all_slider.setRange(-100, 100)
        self._tgc_all_slider.setValue(round(saved_all_gain * 100))
        self._tgc_all_spinbox = QDoubleSpinBox()
        self._tgc_all_spinbox.setRange(-1.0, 1.0)
        self._tgc_all_spinbox.setDecimals(2)
        self._tgc_all_spinbox.setSingleStep(0.01)
        self._tgc_all_spinbox.setValue(saved_all_gain)
        self._tgc_all_slider.valueChanged.connect(
            lambda v: commands.handle_tgc_all_gain(widget, v)
        )
        self._tgc_all_spinbox.valueChanged.connect(
            lambda value: self._tgc_all_slider.setValue(round(value * 100))
        )
        tgc_all_row.addWidget(self._tgc_all_slider)
        tgc_all_row.addWidget(self._tgc_all_spinbox)
        tgc_all_label = QLabel("TGC All Gain:")
        self._record_locked_labels.append(tgc_all_label)
        tgc_layout.addRow(tgc_all_label, tgc_all_row)

        self._tgc_sliders = []
        self._tgc_spinboxes = []
        for idx, initial_value in enumerate(initial_tgc_points, start=1):
            point_row = QHBoxLayout()
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 1023)
            slider.setValue(initial_value)
            spin = QSpinBox()
            spin.setRange(0, 1023)
            spin.setValue(initial_value)
            slider.valueChanged.connect(
                lambda value, i=idx - 1: commands.handle_tgc_point(widget, i, value)
            )
            spin.valueChanged.connect(slider.setValue)
            point_row.addWidget(slider)
            point_row.addWidget(spin)
            point_label = QLabel(f"Point {idx}:")
            self._record_locked_labels.append(point_label)
            tgc_layout.addRow(point_label, point_row)
            self._tgc_sliders.append(slider)
            self._tgc_spinboxes.append(spin)

        layout.addWidget(tgc_group)

        # The snapshot sits with the TGC controls because that is where its clipping
        # display is used. Neither control is record-locked: the level is a display
        # setting, and the snapshot is disabled while recording by its own rule.
        snapshot_group = QGroupBox("RF snapshot")
        snapshot_form = QFormLayout(snapshot_group)
        snapshot_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        snapshot_form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow
        )
        snapshot_form.setSpacing(6)
        snapshot_form.setContentsMargins(8, 12, 8, 8)

        self._clipping_level_spinbox = QSpinBox()
        self._clipping_level_spinbox.setRange(1024, 32767)
        self._clipping_level_spinbox.setSingleStep(1024)
        self._clipping_level_spinbox.setSuffix(" counts")
        self._clipping_level_spinbox.setValue(
            int(widget._config.system.rf_clipping_level)
        )
        self._clipping_level_spinbox.setToolTip(
            "Stored RF sample value at which the A/D converter saturates, at a "
            "receive apodization of 1. The RF snapshot shows values as a fraction "
            "of this level and marks anything at or above it in red.\n\n"
            "Verasonics documents 16384 for a 14-bit converter: a full-scale A/D "
            "value is stored at half of the int16 range. Use 32767 if your "
            "converter is not shifted down. To measure it, raise the gain on a "
            "strong reflector and read where the peak value stops growing."
        )
        self._clipping_level_spinbox.valueChanged.connect(
            self._on_clipping_level_changed
        )
        snapshot_form.addRow("Clipping level:", self._clipping_level_spinbox)

        self._rf_viewer_checkbox = QCheckBox("Show")
        self._rf_viewer_checkbox.setToolTip(
            "Show the RF snapshot in its own viewer beside the main canvas. Taking "
            "a snapshot shows it too."
        )
        self._rf_viewer_checkbox.toggled.connect(self._on_rf_viewer_toggled)
        snapshot_form.addRow("RF viewer:", self._rf_viewer_checkbox)

        self._snapshot_rf_button = QPushButton("Snapshot RF")
        self._snapshot_rf_button.clicked.connect(
            lambda: runtime_polling.request_rf_snapshot(widget)
        )
        snapshot_form.addRow(self._snapshot_rf_button)
        layout.addWidget(snapshot_group)

        crop_row = QHBoxLayout()
        self._crop_action_button = QPushButton()
        self._crop_action_button.clicked.connect(
            lambda: crop_helpers.toggle_crop(widget)
        )
        crop_row.addWidget(self._crop_action_button)
        layout.addLayout(crop_row)
        self._crop_action_button.setText("Apply Crop")
        self._crop_action_button.setObjectName("crop_btn_apply")
        self._crop_action_button.setToolTip(
            "Apply the current ROI crop and lock the ROI layer."
        )

        self._record_locked_widgets = [
            self._voltage_slider,
            self._voltage_spinbox,
            self._tx_aperture_slider,
            self._tx_aperture_spinbox,
            self._rx_aperture_slider,
            self._rx_aperture_spinbox,
            self._svd_range,
            self._svd_first,
            self._svd_last,
            self._tgc_all_slider,
            self._tgc_all_spinbox,
            *self._tgc_sliders,
            *self._tgc_spinboxes,
        ]

        self._processing_reset_button = QPushButton("Reset to defaults")
        self._processing_reset_button.clicked.connect(self.reset_to_defaults)
        layout.addWidget(self._processing_reset_button)

        layout.addStretch()

        # These controls act on the live acquisition: apply a typed value on Enter
        # or focus loss, not at every keystroke. Deleting the dot of "1.6" would
        # otherwise send 16 V at once, and typing "30" would apply 3 first.
        for spin in self.findChildren(QAbstractSpinBox):
            spin.setKeyboardTracking(False)

    # ------------------------------------------------------------------
    # Lock control
    # ------------------------------------------------------------------

    def lock_for_recording(self, locked: bool) -> None:
        """Enable or disable all record-locked processing controls.

        Parameters
        ----------
        locked : bool
            Whether the controls should be locked (disabled).
        """
        for w in self._record_locked_widgets:
            w.setEnabled(not locked)
        controls.set_control_labels_locked(self._record_locked_labels, locked)
        # superqt paints the range bar in one color whatever the state, and Qt
        # does not re-apply a `:disabled` stylesheet rule to it.
        is_dark = self._widget._is_dark()
        if locked:
            color = theme.DISABLED_BDR_DARK if is_dark else theme.DISABLED_BDR_LIGHT
        else:
            color = theme.ACCENT_DARK if is_dark else theme.ACCENT_LIGHT
        self._svd_range.barColor = QColor(color)

    # ------------------------------------------------------------------
    # TGC helpers
    # ------------------------------------------------------------------

    def _on_rf_viewer_toggled(self, checked: bool) -> None:
        """Show or hide the RF snapshot viewer.

        Parameters
        ----------
        checked : bool
            Whether the viewer should be shown.
        """
        viewer = self._widget.get_rf_viewer()
        if checked:
            viewer.show_viewer()
        else:
            viewer.hide_viewer()

    def set_rf_viewer_visible(self, visible: bool) -> None:
        """Check or uncheck the RF viewer toggle, which shows or hides the viewer.

        Parameters
        ----------
        visible : bool
            Whether the viewer should be shown.
        """
        self._rf_viewer_checkbox.setChecked(visible)

    def _on_clipping_level_changed(self, value: int) -> None:
        """Persist the RF clipping level.

        Parameters
        ----------
        value : int
            Stored sample value at which the A/D converter saturates.
        """
        self._widget._config.system.rf_clipping_level = int(value)
        cf_config.save_config(self._widget._config)

    def get_initial_tgc_points(self) -> list[int]:
        """Return the startup TGC control-point values from the worker config.

        Returns
        -------
        list of int
            Eight TGC control-point values in the range 0–1023.
        """
        widget = self._widget
        if len(widget._config.acquisition.tgc_control_points) == 8:
            return [
                int(min(max(v, 0), 1023))
                for v in widget._config.acquisition.tgc_control_points
            ]
        return [900] * 8

    def get_current_tgc_points(self) -> list[int]:
        """Return the current TGC control-point values from the slider widgets.

        Returns
        -------
        list of int
            Eight TGC control-point values as currently set in the UI.
        """
        return [slider.value() for slider in self._tgc_sliders]

    @staticmethod
    def compute_tgc_gain_factor(slider_value: float) -> float:
        """Compute the multiplicative gain factor for the TGC all-gain slider.

        Parameters
        ----------
        slider_value : float
            Normalised all-gain slider position in the range −1.0 to +1.0.

        Returns
        -------
        float
            Gain multiplier applied to the stored base TGC points.
        """
        return 1.05 * slider_value * slider_value + 1.95 * slider_value + 1.0

    # ------------------------------------------------------------------
    # Reset
    # ------------------------------------------------------------------

    def _on_voltage_typed(self, value: float) -> None:
        """Apply a voltage from the box, asking first before a large rise.

        Parameters
        ----------
        value : float
            Voltage entered in the box [V].
        """
        current_v = self._voltage_slider.value() / 10.0
        if value - current_v > VOLTAGE_CONFIRM_RISE_V:
            reply = QMessageBox.warning(
                self,
                "Raise the transmit voltage?",
                f"Raise the transmit voltage from {current_v:.1f} V to {value:.1f} V?",
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if reply != QMessageBox.StandardButton.Ok:
                with QSignalBlocker(self._voltage_spinbox):
                    self._voltage_spinbox.setValue(current_v)
                return
        self._voltage_slider.setValue(round(value * 10))

    def _on_probe_changed(self, probe_name: str) -> None:
        """Start a newly selected probe at the lowest voltage, within its limit.

        Parameters
        ----------
        probe_name : str
            Name of the newly selected probe.
        """
        self.set_voltage_limit(probe_name)
        self._voltage_slider.setValue(self._voltage_slider.minimum())

    def set_voltage_limit(self, probe_name: str) -> None:
        """Stop the voltage controls at the probe's limit.

        Parameters
        ----------
        probe_name : str
            Name of the selected probe. An unknown probe gets the lowest limit.
        """
        limit_v = budget.MAX_HIGH_VOLTAGE_V.get(
            probe_name, min(budget.MAX_HIGH_VOLTAGE_V.values())
        )
        self._voltage_slider.setRange(16, round(limit_v * 10))
        self._voltage_spinbox.setRange(1.6, limit_v)
        self._remote_voltage_limit_spinbox.setRange(1.6, limit_v)

    def _set_svd_percents(
        self, tissue: float, noise: float, *, announce: bool = True
    ) -> None:
        """Synchronize the range, the percent fields, the config and the counts.

        Parameters
        ----------
        tissue, noise : float
            Shares of the strongest and weakest components to drop [%].
        announce : bool, default: True
            Send the counts to MATLAB when they change.
        """
        size = self._widget._sequence_panel._ensemble_slider.value()
        # One component is always kept, so the shares stop one component short.
        keep = 100 / size
        tissue = round(min(max(0.0, tissue), 100 - keep), 1)
        noise = round(max(0.0, min(noise, 100 - keep - tissue)), 1)
        self.svd_percents = tissue, noise
        self._widget._config.acquisition.svd_tissue_percent = tissue
        self._widget._config.acquisition.svd_noise_percent = noise
        previous = self.svd_cutoffs
        tissue_count = min(round(tissue * size / 100), size - 1)
        noise_count = min(round(noise * size / 100), size - 1 - tissue_count)
        self.svd_cutoffs = tissue_count, noise_count
        first, last = tissue, 100 - noise
        with (
            QSignalBlocker(self._svd_range),
            QSignalBlocker(self._svd_first),
            QSignalBlocker(self._svd_last),
        ):
            self._svd_range.setValue((round(first * 10), round(last * 10)))
            self._svd_first.setRange(0.0, last)
            self._svd_first.setValue(first)
            self._svd_last.setRange(first, 100.0)
            self._svd_last.setValue(last)
        if announce and previous != self.svd_cutoffs:
            commands.handle_svd_range(self._widget, previous, self.svd_cutoffs)

    def reset_to_defaults(self) -> None:
        """Reset all processing controls to the shipped defaults and save."""
        widget = self._widget
        defaults = cf_config.load_default_config().acquisition

        self._voltage_slider.setValue(round(defaults.voltage_v * 10))
        self._tx_aperture_slider.setValue(defaults.tx_aperture_percent)
        self._rx_aperture_slider.setValue(defaults.rx_aperture_percent)
        self._set_svd_percents(defaults.svd_tissue_percent, defaults.svd_noise_percent)
        defaults.svd_tissue_percent, defaults.svd_noise_percent = self.svd_percents

        self._updating_tgc_controls = True
        for slider, spin, value in zip(
            self._tgc_sliders, self._tgc_spinboxes, defaults.tgc_control_points
        ):
            slider.setValue(value)
            spin.setValue(value)
        self._tgc_base_points = [v / 1023.0 for v in defaults.tgc_control_points]
        self._tgc_all_gain = 0.0
        self._tgc_all_slider.setValue(0)
        self._tgc_all_spinbox.setValue(0.0)
        self._updating_tgc_controls = False

        self._clipping_level_spinbox.setValue(
            cf_config.load_default_config().system.rf_clipping_level
        )

        widget._config.acquisition = defaults
        cf_config.save_config(widget._config)
