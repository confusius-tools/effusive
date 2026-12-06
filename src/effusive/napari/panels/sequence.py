"""Sequence configuration panel for the Effusive napari widget."""

from __future__ import annotations

import datetime
import time
from typing import TYPE_CHECKING

from qtpy.QtCore import Qt, Signal
from qtpy.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from effusive import budget, txrx_timing
from effusive import config as cf_config
from effusive.napari import commands, preflight
from effusive.napari.endurance_test import EnduranceTest
from effusive.napari.components import LogPeriodSlider, TxrxRateSpinBox
from effusive.napari.panels.common import (
    add_labeled_form_row,
    make_lock_hint,
    mark_dangerous_input,
    mark_dangerous_slider,
)

if TYPE_CHECKING:
    from effusive.napari.panels.data import DataPanel
    from effusive.napari.widget import EffusiveWidget

RESOURCES_MAX_AGE_S = 3.0
"""How long a reading of the host and GPU memory is reused by the readout."""

# The frame-rate controls span the sequencer's shortest period to 1 kHz.
MIN_PERIOD_US = txrx_timing.MIN_TXRX_PERIOD_US
MAX_PERIOD_US = 1000
MAX_DEPTH_TENTHS_MM = 500


class SequencePanel(QWidget):
    """Startup-only sequence configuration panel.

    Parameters
    ----------
    widget : EffusiveWidget
        Parent widget owning the config and viewer.
    """

    budget_changed = Signal()

    def __init__(self, widget: EffusiveWidget) -> None:
        super().__init__()
        self._widget = widget
        self._startup_only_widgets: list[QWidget] = []
        self._startup_only_labels: list[QLabel] = []
        self._spinbox_fields: list[tuple[QWidget, QSpinBox | QDoubleSpinBox]] = []
        self._setup_ui()

    def _setup_ui(self) -> None:
        widget = self._widget
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        self._sequence_lock_hint = make_lock_hint(
            "These controls apply when Effusive starts and stay locked while it is running."
        )
        layout.addWidget(self._sequence_lock_hint)

        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setSpacing(6)

        probe_names = widget._config.probe_names
        self._probe_combo = QComboBox()
        self._probe_combo.addItems(probe_names)
        default_probe = widget._worker_cfg.get(
            "probeName", widget._config.system.default_probe
        )
        if default_probe in probe_names:
            self._probe_combo.setCurrentText(default_probe)
        self._probe_combo.currentTextChanged.connect(self.on_probe_changed)
        self._probe_combo.currentTextChanged.connect(
            lambda text: setattr(widget._config.system, "default_probe", text)
        )
        form.addRow("Probe:", self._probe_combo)

        probe_name = self._probe_combo.currentText()
        probe = widget._config.get_probe(probe_name)

        freq_row = QHBoxLayout()
        self._freq_slider = mark_dangerous_slider(QSlider(Qt.Orientation.Horizontal))
        self._freq_slider.setRange(5000, 40000)
        default_freq = float(
            widget._worker_cfg.get("transmitFrequency", probe.transmit_frequency_mhz)
        )
        self._freq_slider.setValue(round(default_freq * 1000))
        self._freq_spinbox = mark_dangerous_input(QDoubleSpinBox())
        self._freq_spinbox.setRange(5.0, 40.0)
        self._freq_spinbox.setDecimals(3)
        self._freq_spinbox.setSingleStep(0.001)
        self._freq_spinbox.setSuffix(" MHz")
        self._freq_spinbox.setValue(default_freq)
        self._freq_slider.valueChanged.connect(
            lambda v: commands.handle_transmit_frequency(widget, v)
        )
        self._freq_spinbox.valueChanged.connect(
            lambda value: self._freq_slider.setValue(round(value * 1000))
        )
        freq_row.addWidget(self._freq_slider)
        freq_row.addWidget(self._spinbox_field(self._freq_spinbox))
        add_labeled_form_row(
            form,
            self._startup_only_labels,
            "Transmit frequency:",
            freq_row,
            dangerous=True,
        )

        fps_row = QHBoxLayout()
        default_period_us = int(
            widget._worker_cfg.get(
                "txrxPeriodUs",
                txrx_timing.quantize_txrx_rate(probe.txrx_frame_rate_hz).period_us,
            )
        )
        # The slider is logarithmic in the period, with the fastest rate at the right,
        # so the rates in use are not squeezed into the end of the track.
        self._fps_slider = LogPeriodSlider(
            MIN_PERIOD_US, MAX_PERIOD_US, default_period_us
        )
        mark_dangerous_slider(self._fps_slider)
        self._fps_slider.setToolTip(
            "Frame rate, in whole microseconds between TX/RX events. "
            "Right is faster, on a logarithmic scale."
        )
        self._fps_spinbox = TxrxRateSpinBox(
            default_period_us, MIN_PERIOD_US, MAX_PERIOD_US
        )
        mark_dangerous_input(self._fps_spinbox)
        self._fps_slider.period_changed.connect(
            lambda period_us: commands.handle_txrx_period(widget, period_us)
        )
        self._fps_spinbox.period_changed.connect(
            lambda period_us: commands.handle_txrx_period(widget, period_us)
        )
        fps_row.addWidget(self._fps_slider)
        fps_row.addWidget(self._spinbox_field(self._fps_spinbox))
        add_labeled_form_row(
            form,
            self._startup_only_labels,
            "Frame rate:",
            fps_row,
            dangerous=True,
        )

        pulse_row = QHBoxLayout()
        self._pulse_slider = mark_dangerous_slider(QSlider(Qt.Orientation.Horizontal))
        self._pulse_slider.setRange(1, 10)
        default_pulse = int(
            widget._worker_cfg.get(
                "transmitPulseLength", widget._config.sequence.transmit_pulse_length
            )
        )
        self._pulse_slider.setValue(default_pulse)
        self._pulse_spinbox = mark_dangerous_input(QSpinBox())
        self._pulse_spinbox.setRange(1, 10)
        self._pulse_spinbox.setSuffix(" ½ cy")
        self._pulse_spinbox.setValue(default_pulse)
        self._pulse_slider.valueChanged.connect(
            lambda v: commands.handle_pulse_length(widget, v)
        )
        self._pulse_spinbox.valueChanged.connect(self._pulse_slider.setValue)
        pulse_row.addWidget(self._pulse_slider)
        pulse_row.addWidget(self._spinbox_field(self._pulse_spinbox))
        add_labeled_form_row(
            form,
            self._startup_only_labels,
            "Pulse length:",
            pulse_row,
            dangerous=True,
        )

        tx_count_row = QHBoxLayout()
        self._tx_count_slider = QSlider(Qt.Orientation.Horizontal)
        self._tx_count_slider.setRange(1, 60)
        default_tx_count = int(
            widget._worker_cfg.get("nTransmissions", probe.n_transmissions)
        )
        self._tx_count_slider.setValue(default_tx_count)
        self._tx_count_spinbox = QSpinBox()
        self._tx_count_spinbox.setRange(1, 60)
        self._tx_count_spinbox.setValue(default_tx_count)
        self._tx_count_slider.valueChanged.connect(
            lambda v: commands.handle_n_transmissions(widget, v)
        )
        self._tx_count_spinbox.valueChanged.connect(self._tx_count_slider.setValue)
        tx_count_row.addWidget(self._tx_count_slider)
        tx_count_row.addWidget(self._spinbox_field(self._tx_count_spinbox))
        add_labeled_form_row(
            form, self._startup_only_labels, "Transmissions:", tx_count_row
        )

        ensemble_row = QHBoxLayout()
        self._ensemble_slider = QSlider(Qt.Orientation.Horizontal)
        self._ensemble_slider.setRange(10, 1000)
        default_ensemble = int(widget._worker_cfg.get("nRepeats", probe.n_repeats))
        self._ensemble_slider.setValue(default_ensemble)
        self._ensemble_spinbox = QSpinBox()
        self._ensemble_spinbox.setRange(10, 1000)
        self._ensemble_spinbox.setValue(default_ensemble)
        self._ensemble_slider.valueChanged.connect(
            lambda v: commands.handle_n_repeats(widget, v)
        )
        self._ensemble_spinbox.valueChanged.connect(self._ensemble_slider.setValue)
        ensemble_row.addWidget(self._ensemble_slider)
        ensemble_row.addWidget(self._spinbox_field(self._ensemble_spinbox))
        add_labeled_form_row(
            form, self._startup_only_labels, "Ensemble size:", ensemble_row
        )

        angle_row = QHBoxLayout()
        self._angle_slider = QSlider(Qt.Orientation.Horizontal)
        self._angle_slider.setRange(0, 60)
        default_angle = int(
            widget._worker_cfg.get(
                "planewaveOpeningAngle", probe.planewave_opening_angle_deg
            )
        )
        self._angle_slider.setValue(default_angle)
        self._angle_spinbox = QSpinBox()
        self._angle_spinbox.setRange(0, 60)
        self._angle_spinbox.setSuffix("°")
        self._angle_spinbox.setValue(default_angle)
        self._angle_slider.valueChanged.connect(
            lambda v: commands.handle_opening_angle(widget, v)
        )
        self._angle_spinbox.valueChanged.connect(self._angle_slider.setValue)
        angle_row.addWidget(self._angle_slider)
        angle_row.addWidget(self._spinbox_field(self._angle_spinbox))
        add_labeled_form_row(
            form, self._startup_only_labels, "Opening angle:", angle_row
        )

        depth_row = QHBoxLayout()
        self._depth_slider = QSlider(Qt.Orientation.Horizontal)
        self._depth_slider.setRange(10, MAX_DEPTH_TENTHS_MM)
        default_depth = float(
            widget._worker_cfg.get(
                "desiredEndDepthMm", widget._config.sequence.imaging_depth_mm
            )
        )
        self._depth_slider.setValue(round(default_depth * 10))
        self._depth_spinbox = QDoubleSpinBox()
        self._depth_spinbox.setRange(1.0, MAX_DEPTH_TENTHS_MM / 10)
        self._depth_spinbox.setDecimals(1)
        self._depth_spinbox.setSingleStep(0.1)
        self._depth_spinbox.setSuffix(" mm")
        self._depth_spinbox.setValue(default_depth)
        depth_row.addWidget(self._depth_slider)
        depth_row.addWidget(self._spinbox_field(self._depth_spinbox))
        add_labeled_form_row(
            form, self._startup_only_labels, "Imaging depth:", depth_row
        )

        sound_speed_default = float(
            widget._worker_cfg.get(
                "soundSpeed", widget._config.sequence.sound_speed_m_s
            )
        )
        self._sound_speed_spinbox = QDoubleSpinBox()
        self._sound_speed_spinbox.setRange(1300.0, 1800.0)
        self._sound_speed_spinbox.setDecimals(0)
        self._sound_speed_spinbox.setSingleStep(10.0)
        self._sound_speed_spinbox.setSuffix(" m/s")
        self._sound_speed_spinbox.setValue(sound_speed_default)
        self._sound_speed_spinbox.setToolTip(
            "Speed of sound assumed by the sequence and the reconstruction. It sets "
            "how many samples an imaging depth needs, the steering delays and the "
            "depth scale of the image. Along with the frame rate, it determines "
            "the maximum imaging depth. About 1480 m/s in water and 1540 m/s "
            "in soft tissue."
        )
        self._sound_speed_spinbox.valueChanged.connect(self._on_sound_speed_changed)
        add_labeled_form_row(
            form,
            self._startup_only_labels,
            "Speed of sound:",
            self._spinbox_field(self._sound_speed_spinbox),
        )

        self._max_depth_mm = MAX_DEPTH_TENTHS_MM / 10
        self._update_depth_limits()
        self._freq_slider.valueChanged.connect(lambda *_: self._update_depth_limits())
        self._depth_slider.valueChanged.connect(lambda *_: self._update_depth_tooltip())
        self._depth_slider.valueChanged.connect(
            lambda v: commands.handle_imaging_depth(widget, v)
        )
        self._depth_spinbox.valueChanged.connect(
            lambda value: self._depth_slider.setValue(round(value * 10))
        )

        self._startup_only_widgets = [
            self._probe_combo,
            self._freq_slider,
            self._freq_spinbox,
            self._fps_slider,
            self._fps_spinbox,
            self._pulse_slider,
            self._pulse_spinbox,
            self._tx_count_slider,
            self._tx_count_spinbox,
            self._ensemble_slider,
            self._ensemble_spinbox,
            self._angle_slider,
            self._angle_spinbox,
            self._depth_slider,
            self._depth_spinbox,
            self._sound_speed_spinbox,
        ]

        layout.addLayout(form)

        self._sequence_reset_button = QPushButton("Reset to defaults")
        self._sequence_reset_button.clicked.connect(self.reset_to_defaults)
        self._startup_only_widgets.append(self._sequence_reset_button)
        layout.addWidget(self._sequence_reset_button)

        # What the controls ask of the host and GPU.
        self.budget: budget.AcquisitionBudget | None = None
        self._resources = budget.SystemResources(
            dma_bandwidth_bytes_s=self._dma_bandwidth_bytes_s()
        )
        self._resources_read_at = float("-inf")
        self._data_panel: DataPanel | None = None
        group = preflight.PreflightGroup()
        self._preflight_groups = [group]
        layout.addWidget(group)
        self.endurance = EnduranceTest(widget, self)
        self.endurance.changed.connect(self.refresh_endurance)
        widget._metadata_panel._storage_edit.textChanged.connect(self.refresh_endurance)
        group.test_button.clicked.connect(self.endurance.toggle)
        for signal in (
            self._freq_slider.valueChanged,
            self._tx_count_slider.valueChanged,
            self._ensemble_slider.valueChanged,
            self._depth_slider.valueChanged,
            self._sound_speed_spinbox.valueChanged,
            self._probe_combo.currentTextChanged,
        ):
            signal.connect(lambda *_: self.refresh_budget())
        self.refresh_budget()
        layout.addStretch()

    # ------------------------------------------------------------------
    # Lock control
    # ------------------------------------------------------------------

    def _spinbox_field(self, spinbox: QSpinBox | QDoubleSpinBox) -> QWidget:
        """Wrap the input so napari's spinbox stylesheet cannot override its width."""
        field = QWidget()
        layout = QHBoxLayout(field)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(spinbox)
        self._spinbox_fields.append((field, spinbox))
        return field

    def align_spinbox_widths(self) -> None:
        """Align sequence fields while leaving room for the widest formatted value."""
        width = max(spinbox.sizeHint().width() for _, spinbox in self._spinbox_fields)
        for field, _ in self._spinbox_fields:
            field.setFixedWidth(width)

    def lock_for_run(self, locked: bool) -> None:
        """Enable or disable all startup-only sequence controls.

        Parameters
        ----------
        locked : bool
            Whether the controls should be locked (disabled).
        """
        from effusive.napari import controls

        for w in self._startup_only_widgets:
            w.setEnabled(not locked)
        controls.set_control_labels_locked(self._startup_only_labels, locked)

    def _set_period_us(self, period_us: int) -> None:
        """Show the new period and keep the depth and budget in sync."""
        self._fps_slider.set_period_us(period_us)
        self._fps_spinbox.set_period_us(period_us)
        self._update_depth_limits()
        self.refresh_budget()

    def attach_preflight_group(self, group: preflight.PreflightGroup) -> None:
        """Display the sequence's startup budget in another panel.

        Parameters
        ----------
        group : preflight.PreflightGroup
            Group in another panel that shows the same readout.

        Returns
        -------
        None
            This method adds the group and renders the current budget in it.
        """
        self._preflight_groups.append(group)
        group.test_button.clicked.connect(self.endurance.toggle)
        self.refresh_preflight_text()

    def set_preflight_active(self, active: bool) -> None:
        """Show startup checks only when idle; recheck after the worker stops.

        Parameters
        ----------
        active : bool
            True while Effusive is idle, so a start is possible.

        Returns
        -------
        None
            This method shows or hides the readouts and, when idle, reads the machine
            again.
        """
        for group in self._preflight_groups:
            group.setVisible(active)
        if active:
            self.refresh_budget(fresh_resources=True)

    def attach_data_panel(self, data_panel: DataPanel) -> None:
        """Follow the streams chosen for recording, which set the data rate.

        Parameters
        ----------
        data_panel : DataPanel
            Panel with the save checkboxes. It is built after this one.

        Returns
        -------
        None
            This method connects the checkboxes and refreshes the readout.
        """
        self._data_panel = data_panel
        for checkbox in (
            data_panel._save_rf_checkbox,
            data_panel._save_rf_time_tag_checkbox,
            data_panel._save_bf_checkbox,
            data_panel._save_pdi_checkbox,
        ):
            checkbox.toggled.connect(lambda *_: self.refresh_budget())
        self.refresh_budget()

    def acquisition_inputs(self) -> budget.AcquisitionInputs:
        """Read what the controls ask of the acquisition.

        Returns
        -------
        budget.AcquisitionInputs
            The sequence settings and the streams chosen for recording.
        """
        data = self._data_panel
        return budget.AcquisitionInputs(
            frequency_mhz=self._freq_slider.value() / 1000.0,
            sampling_mode=budget.default_sampling_mode(self._probe_combo.currentText()),
            n_transmissions=self._tx_count_slider.value(),
            n_repeats=self._ensemble_slider.value(),
            txrx_period_us=self._fps_slider.period_us(),
            depth_mm=self._depth_spinbox.value(),
            sound_speed_m_s=self._sound_speed_spinbox.value(),
            save_rf=True if data is None else data._save_rf_checkbox.isChecked(),
            save_bf=True if data is None else data._save_bf_checkbox.isChecked(),
            save_pdi=True if data is None else data._save_pdi_checkbox.isChecked(),
            save_time_tags=True
            if data is None
            else data._save_rf_time_tag_checkbox.isChecked(),
            rf_queue_depth=preflight.rf_queue_depth_override(),
        )

    def _dma_bandwidth_bytes_s(self) -> float:
        """Return the DMA bandwidth from the configuration, in bytes per second.

        Returns
        -------
        float
            Bandwidth of the link that carries the RF to the host.
        """
        return self._widget._config.system.dma_bandwidth_gib_s * 1024**3

    def refresh_budget(self, fresh_resources: bool = False) -> None:
        """Recompute the pre-flight budget and show it.

        Parameters
        ----------
        fresh_resources : bool, default: False
            Read the memory of the machine again. Otherwise a reading of the last few
            seconds is reused, so that dragging a slider does not call `nvidia-smi`
            at every step.

        Returns
        -------
        None
            This method updates `budget` and the readout in place.
        """
        idle = self._widget._run_button_state == "ready"
        now = time.monotonic()
        if idle and (
            fresh_resources or now - self._resources_read_at > RESOURCES_MAX_AGE_S
        ):
            self._resources = budget.query_system_resources(
                self._widget._config.system.dma_bandwidth_gib_s
            )
            self._resources_read_at = now
        self.budget = budget.compute_acquisition_budget(
            self.acquisition_inputs(), self._resources, check_startup=idle
        )
        if self._data_panel is not None:
            self._data_panel.set_write_rate(self.budget.saved_rate_bytes_s)
        if idle:
            self.refresh_preflight_text()
            self.budget_changed.emit()

    def refresh_preflight_text(self) -> None:
        """Render the findings in colors that suit the viewer theme."""
        if self.budget is not None and self._widget._run_button_state == "ready":
            dark = self._widget._is_dark()
            for group in self._preflight_groups:
                group.set_budget(self.budget, dark=dark)
        self.refresh_endurance()

    def refresh_endurance(self) -> None:
        """Show the system test in every pre-flight group, in the viewer theme."""
        status, details = self.endurance.status(dark=self._widget._is_dark())
        for group in self._preflight_groups:
            group.set_endurance(
                status,
                self.endurance.button_text(),
                details=details,
                busy=self.endurance.running,
                progress=self.endurance.progress,
            )

    def _on_sound_speed_changed(self, value: float) -> None:
        """Keep the config and depth limit in step with the speed of sound.

        Parameters
        ----------
        value : float
            New speed of sound [m/s].
        """
        self._widget._config.sequence.sound_speed_m_s = value
        ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
        self._widget._log_queue.put(
            f"[{ts}] [viewer] Speed of sound \u2192 {value:.0f} m/s.\n"
        )
        self._update_depth_limits()

    def _update_depth_limits(self) -> None:
        """Cap the depth at what the receive window can reach before the next transmit.

        The echo from the end of the window has to return before the next transmit.
        The window is deeper than the depth requested, because VSX takes samples in
        blocks of 128, so the cap follows the transmit frequency and the sampling mode
        as well as the period and the speed of sound. The frame rate is the acoustic
        safety parameter, so it is never changed for the depth: raising it lowers the
        depth, which is logged.
        """
        period_us = self._fps_slider.period_us()
        sound_speed = self._sound_speed_spinbox.value()
        frequency_mhz = self._freq_slider.value() / 1000.0
        mode = budget.default_sampling_mode(self._probe_combo.currentText())
        max_depth = budget.max_depth_tenths_mm(
            period_us, frequency_mhz, mode, sound_speed, MAX_DEPTH_TENTHS_MM
        )
        if self._depth_slider.value() > max_depth:
            ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
            self._widget._log_queue.put(
                f"[{ts}] [viewer] Imaging depth reduced to {max_depth / 10:.1f} mm "
                f"for the {period_us} µs TX/RX period at {sound_speed:.0f} m/s.\n"
            )
        self._depth_slider.setMaximum(max_depth)
        self._depth_spinbox.setMaximum(max_depth / 10)
        self._max_depth_mm = max_depth / 10
        self._update_depth_tooltip()

    def _update_depth_tooltip(self) -> None:
        """Say how deep the depth limit is, and how deep the window really goes."""
        period_us = self._fps_slider.period_us()
        sound_speed = self._sound_speed_spinbox.value()
        reached = budget.acquired_depth_mm(
            self._freq_slider.value() / 1000.0,
            budget.default_sampling_mode(self._probe_combo.currentText()),
            self._depth_spinbox.value(),
            sound_speed,
        )
        note = (
            f"Maximum depth at {period_us} \u00b5s and {sound_speed:.0f} m/s: "
            f"{self._max_depth_mm:.1f} mm. VSX takes samples in blocks of 128, so "
            f"this depth acquires down to {reached:.1f} mm."
        )
        self._depth_slider.setToolTip(note)
        self._depth_spinbox.setToolTip(note)

    # ------------------------------------------------------------------
    # Probe change
    # ------------------------------------------------------------------

    def on_probe_changed(self, probe_name: str) -> None:
        """Update sequence defaults when the probe selection changes.

        Parameters
        ----------
        probe_name : str
            Name of the newly selected probe.
        """
        probe = self._widget._config.probe_defaults.get(probe_name)
        if probe is None:
            return
        self._freq_slider.setValue(round(probe.transmit_frequency_mhz * 1000))
        self._set_period_us(
            txrx_timing.quantize_txrx_rate(probe.txrx_frame_rate_hz).period_us
        )
        self._tx_count_slider.setValue(probe.n_transmissions)
        self._ensemble_slider.setValue(probe.n_repeats)
        self._angle_slider.setValue(probe.planewave_opening_angle_deg)

    # ------------------------------------------------------------------
    # Reset
    # ------------------------------------------------------------------

    def reset_to_defaults(self) -> None:
        """Reset all sequence controls to the shipped defaults and save."""
        widget = self._widget
        defaults = cf_config.load_default_config()
        probe_name = self._probe_combo.currentText()
        probe = defaults.get_probe(probe_name)
        seq = defaults.sequence

        self._freq_slider.setValue(round(probe.transmit_frequency_mhz * 1000))
        self._set_period_us(
            txrx_timing.quantize_txrx_rate(probe.txrx_frame_rate_hz).period_us
        )
        self._tx_count_slider.setValue(probe.n_transmissions)
        self._ensemble_slider.setValue(probe.n_repeats)
        self._angle_slider.setValue(probe.planewave_opening_angle_deg)
        self._pulse_slider.setValue(seq.transmit_pulse_length)
        self._sound_speed_spinbox.setValue(seq.sound_speed_m_s)
        self._depth_spinbox.setValue(seq.imaging_depth_mm)
        seq.imaging_depth_mm = self._depth_spinbox.value()

        widget._config.probe_defaults[probe_name] = probe
        widget._config.sequence = seq
        cf_config.save_config(widget._config)
