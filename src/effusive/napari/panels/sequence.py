"""Sequence configuration panel for the Effusive napari widget."""

from __future__ import annotations

import datetime
import time
from typing import TYPE_CHECKING

from qtpy.QtCore import Qt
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

from effusive import config as cf_config
from effusive import budget, txrx_timing
from effusive.napari import commands
from effusive.napari import preflight
from effusive.napari.components import LogPeriodSlider, TxrxRateSpinBox
from effusive.napari.panels.common import (
    add_labeled_form_row,
    make_lock_hint,
    mark_dangerous_input,
    mark_dangerous_slider,
)

if TYPE_CHECKING:
    from effusive.napari.widget import EffusiveWidget

RESOURCES_MAX_AGE_S = 3.0
"""How long a reading of the host and GPU memory is reused by the readout."""

# The frame-rate controls span the sequencer's shortest period to 1 kHz. The shortest
# period actually reachable is set by the imaging depth, see `_update_period_limits`.
MIN_PERIOD_US = txrx_timing.MIN_TXRX_PERIOD_US
MAX_PERIOD_US = 1000


class SequencePanel(QWidget):
    """Startup-only sequence configuration panel.

    Parameters
    ----------
    widget : EffusiveWidget
        Parent widget owning the config and viewer.
    """

    def __init__(self, widget: "EffusiveWidget") -> None:
        super().__init__()
        self._widget = widget
        self._startup_only_widgets: list[QWidget] = []
        self._startup_only_labels: list[QLabel] = []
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
        freq_row.addWidget(self._freq_spinbox)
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
        self._fps_slider_tooltip = (
            "Frame rate, in whole microseconds between TX/RX events. "
            "Right is faster, on a logarithmic scale."
        )
        self._fps_slider.setToolTip(self._fps_slider_tooltip)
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
        fps_row.addWidget(self._fps_spinbox)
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
        pulse_row.addWidget(self._pulse_spinbox)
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
        tx_count_row.addWidget(self._tx_count_spinbox)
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
        ensemble_row.addWidget(self._ensemble_spinbox)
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
        angle_row.addWidget(self._angle_spinbox)
        add_labeled_form_row(
            form, self._startup_only_labels, "Opening angle:", angle_row
        )

        depth_row = QHBoxLayout()
        self._depth_slider = QSlider(Qt.Orientation.Horizontal)
        self._depth_slider.setRange(10, 500)
        default_depth = float(
            widget._worker_cfg.get(
                "desiredEndDepthMm", widget._config.sequence.imaging_depth_mm
            )
        )
        self._depth_slider.setValue(round(default_depth * 10))
        self._depth_spinbox = QDoubleSpinBox()
        self._depth_spinbox.setRange(1.0, 50.0)
        self._depth_spinbox.setDecimals(1)
        self._depth_spinbox.setSingleStep(0.1)
        self._depth_spinbox.setSuffix(" mm")
        self._depth_spinbox.setValue(default_depth)
        self._depth_slider.valueChanged.connect(
            lambda v: commands.handle_imaging_depth(widget, v)
        )
        self._depth_spinbox.valueChanged.connect(
            lambda value: self._depth_slider.setValue(round(value * 10))
        )
        depth_row.addWidget(self._depth_slider)
        depth_row.addWidget(self._depth_spinbox)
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
            "depth scale of the image, and with the imaging depth it limits the "
            "frame rate. About 1480 m/s in water and 1540 m/s in soft tissue."
        )
        self._sound_speed_spinbox.valueChanged.connect(self._on_sound_speed_changed)
        add_labeled_form_row(
            form,
            self._startup_only_labels,
            "Speed of sound:",
            self._sound_speed_spinbox,
        )

        self._depth_spinbox.valueChanged.connect(self._update_period_limits)
        self._update_period_limits()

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

        # What the controls ask of the host, the GPU and the drive.
        self.budget: budget.AcquisitionBudget | None = None
        self._resources = budget.SystemResources()
        self._resources_read_at = float("-inf")
        self._data_panel = None
        self._budget_label = QLabel()
        self._budget_label.setTextFormat(Qt.TextFormat.RichText)
        self._budget_label.setWordWrap(True)
        self._budget_label.setObjectName("budget_readout")
        self._budget_label.setToolTip(
            "What the current settings ask of the host memory, the GPU and the drive. "
            "Errors stop Effusive from starting; warnings do not."
        )
        layout.addWidget(self._budget_label)
        for signal in (
            self._freq_slider.valueChanged,
            self._tx_count_slider.valueChanged,
            self._ensemble_slider.valueChanged,
            self._depth_spinbox.valueChanged,
            self._sound_speed_spinbox.valueChanged,
            self._fps_slider.period_changed,
            self._fps_spinbox.period_changed,
            self._probe_combo.currentTextChanged,
        ):
            signal.connect(lambda *_: self.refresh_budget())
        self.refresh_budget()

        self._sequence_reset_button = QPushButton("Reset to defaults")
        self._sequence_reset_button.clicked.connect(self.reset_to_defaults)
        layout.addWidget(self._sequence_reset_button)

        layout.addStretch()

    # ------------------------------------------------------------------
    # Lock control
    # ------------------------------------------------------------------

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
        """Show a period on both frame-rate controls without announcing it."""
        self._fps_slider.set_period_us(period_us)
        self._fps_spinbox.set_period_us(period_us)

    def attach_data_panel(self, data_panel) -> None:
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
        now = time.monotonic()
        if fresh_resources or now - self._resources_read_at > RESOURCES_MAX_AGE_S:
            self._resources = budget.query_system_resources()
            self._resources_read_at = now
        self.budget = budget.compute_acquisition_budget(
            self.acquisition_inputs(), self._resources
        )
        self._budget_label.setText(preflight.format_readout(self.budget))

    def _on_sound_speed_changed(self, value: float) -> None:
        """Keep the config and the frame-rate limit in step with the speed of sound.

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
        self._update_period_limits()

    def _update_period_limits(self) -> None:
        """Keep the frame rate from asking for less than the depth round trip.

        The imaging depth and the frame rate are linked: an echo from the full depth
        must return before the next transmit. When the depth asks for a longer
        period than the current one, the depth wins and the rate drops, which is the
        safe direction, and the controls say so.
        """
        depth_mm = self._depth_spinbox.value()
        sound_speed_m_s = self._sound_speed_spinbox.value()
        depth_period_us = txrx_timing.min_txrx_period_us(depth_mm, sound_speed_m_s)
        min_period_us = max(MIN_PERIOD_US, depth_period_us)
        before_us = self._fps_slider.period_us()
        self._fps_slider.set_min_period_us(min_period_us)
        self._fps_spinbox.set_period_limits(min_period_us, MAX_PERIOD_US)

        note = ""
        if depth_period_us > MIN_PERIOD_US:
            note = (
                f"Limited by the imaging depth: an echo from {depth_mm:.1f} mm "
                f"takes {depth_period_us} \u00b5s to return at {sound_speed_m_s:.0f} "
                f"m/s, so the rate cannot exceed "
                f"{txrx_timing.period_to_rate(min_period_us):,.1f} Hz."
            )
        self._fps_spinbox.set_limit_note(note)
        self._fps_slider.setToolTip(
            f"{self._fps_slider_tooltip}\n\n{note}"
            if note
            else self._fps_slider_tooltip
        )

        after_us = self._fps_slider.period_us()
        if after_us != before_us:
            ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
            self._widget._log_queue.put(
                f"[{ts}] [viewer] Frame rate lowered to "
                f"{txrx_timing.period_to_rate(after_us):,.1f} Hz ({after_us} \u00b5s) "
                f"for the imaging depth.\n"
            )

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
        self._depth_spinbox.setValue(seq.imaging_depth_mm)
        self._sound_speed_spinbox.setValue(seq.sound_speed_m_s)

        widget._config.probe_defaults[probe_name] = probe
        widget._config.sequence = seq
        cf_config.save_config(widget._config)
