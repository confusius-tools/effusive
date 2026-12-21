"""Z-stack panel for the Effusive napari widget."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

import numpy as np
from qtpy.QtCore import Qt
from serial.tools import list_ports
from superqt import QLabeledDoubleRangeSlider
from qtpy.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from effusive import config as cf_config
from effusive import shared_memory
from effusive.motor_controller import read_motor_state
from effusive.napari import stack as stack_helpers
from effusive.napari.components import ElidedPathLabel
from effusive.napari.panels.common import make_lock_hint

if TYPE_CHECKING:
    from effusive.motor_controller import MotorController
    from effusive.napari.widget import EffusiveWidget


class MotorComboBox(QComboBox):
    """Choice of the stack motor: the dummy motor or a serial port.

    The serial ports are listed again each time the list opens, so a motor
    connected after startup appears.

    Parameters
    ----------
    port : str
        Serial port to select. Empty selects the dummy motor.
    """

    def __init__(self, port: str) -> None:
        super().__init__()
        self._list_ports(port)

    def port(self) -> str:
        """Return the selected serial port.

        Returns
        -------
        str
            Serial port such as `COM1`, or an empty string for the dummy motor.
        """
        return self.currentData() or ""

    def showPopup(self) -> None:
        """List the serial ports again, then open the list."""
        self._list_ports(self.port())
        super().showPopup()

    def _list_ports(self, selected: str) -> None:
        """Fill the list with the dummy motor and the serial ports of the machine.

        Parameters
        ----------
        selected : str
            Port to keep selected. A port that is no longer present stays listed,
            marked as not found, so the choice never changes silently.
        """
        self.blockSignals(True)
        self.clear()
        self.addItem("Dummy (no motion)", "")
        for info in sorted(list_ports.comports()):
            label = info.description or info.device
            if info.device not in label:
                label = f"{info.device} — {label}"
            self.addItem(label, info.device)
        if self.findData(selected) < 0:
            self.addItem(f"{selected} — not found", selected)
        self.setCurrentIndex(self.findData(selected))
        self.blockSignals(False)


class StackPanel(QWidget):
    """Z-stack acquisition panel with motor control and stack preview state.

    Parameters
    ----------
    widget : EffusiveWidget
        Parent widget owning the config and viewer.
    """

    def __init__(self, widget: "EffusiveWidget") -> None:
        super().__init__()
        self._widget = widget

        # Runtime state.
        self._stack_active: bool = False
        self._stack_error: bool = False
        self._stack_status_code: int = shared_memory.STACK_STATUS_IDLE
        self._stack_current_slice: int = -1
        self._stack_total_slices: int = 0
        self._stack_target_position_um: int = 0
        self._manual_motor_position_um: int | None = None
        self._stack_motor_homed: bool = False
        # Travel the chosen motor reports [mm], or None when none answered.
        self._motor_travel_mm: float | None = None
        self._stack_motor_controller: MotorController | None = None
        self._last_stack_status: tuple[int, int, int, int, int, int] | None = None

        # Preview accumulation state.
        self._stack_preview_volume: np.ndarray | None = None
        self._stack_preview_bmode_volume: np.ndarray | None = None
        self._stack_preview_sum: np.ndarray | None = None
        self._stack_preview_bmode_sum: np.ndarray | None = None
        self._stack_preview_count: int = 0
        self._stack_preview_slice_index: int = -1
        self._stack_preview_paused_on_complete: bool = False
        self._stack_preview_hold_display: bool = False

        # Lock widget lists (populated during _setup_ui).
        self._stack_shared_widgets: list[QWidget] = []
        self._stack_start_widgets: list[QWidget] = []

        self._setup_ui()

    def _setup_ui(self) -> None:
        widget = self._widget
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        self._stack_lock_hint = make_lock_hint(
            "Start Effusive with the play button before recording a z-stack."
        )
        layout.addWidget(self._stack_lock_hint)

        self._angio_preview = ElidedPathLabel()
        self._angio_preview.setObjectName("cf_info_value")
        self._angio_preview.setToolTip(
            "Resolved output path preview for the next angio export."
        )

        self._collision_warning = QLabel("")
        self._collision_warning.setObjectName("cf_info_value")
        self._collision_warning.setStyleSheet("color: #d14343; font-weight: 700;")
        self._collision_warning.setWordWrap(True)
        self._collision_warning.setVisible(False)
        self._collision_warning.setMaximumHeight(0)
        preview_group = QGroupBox("Output path(s)")
        preview_layout = QVBoxLayout(preview_group)
        preview_layout.setSpacing(4)
        preview_layout.setContentsMargins(8, 12, 8, 8)
        preview_layout.addWidget(self._angio_preview)
        preview_layout.addWidget(self._collision_warning)
        layout.addWidget(preview_group)

        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setSpacing(6)

        self._stack_motor_combo = MotorComboBox(widget._config.stack.motor_port)
        self._stack_motor_combo.setToolTip(
            "Motor that moves the probe between slices. MATLAB opens this port when "
            "the acquisition starts, so choose it before starting."
        )
        self._stack_motor_combo.currentIndexChanged.connect(self._on_motor_changed)
        form.addRow("Motor:", self._stack_motor_combo)

        self._stack_limits_slider = QLabeledDoubleRangeSlider(Qt.Orientation.Horizontal)
        self._stack_limits_slider.setDecimals(1)
        # superqt annotates its double sliders with the integer signatures of Qt.
        self._stack_limits_slider.setSingleStep(0.1)  # ty: ignore[invalid-argument-type]
        self._stack_limits_slider.setToolTip(
            "Positions the motor may move to [mm]. The full range is the travel the "
            "motor reports; narrow it to keep the probe clear of an obstacle."
        )
        self._stack_limits_slider.valueChanged.connect(self._on_limits_changed)
        form.addRow("Travel limits:", self._stack_limits_slider)
        self._read_motor_travel()

        self._stack_start_mm_spinbox = QDoubleSpinBox()
        self._stack_start_mm_spinbox.setRange(-100.0, 100.0)
        self._stack_start_mm_spinbox.setDecimals(3)
        self._stack_start_mm_spinbox.setSingleStep(0.001)
        self._stack_start_mm_spinbox.setSuffix(" mm")
        form.addRow("Start position:", self._stack_start_mm_spinbox)

        stack_cfg = widget._config.stack

        self._stack_step_mm_spinbox = QDoubleSpinBox()
        self._stack_step_mm_spinbox.setRange(-100.0, 100.0)
        self._stack_step_mm_spinbox.setDecimals(3)
        self._stack_step_mm_spinbox.setValue(stack_cfg.step_mm)
        self._stack_step_mm_spinbox.setSingleStep(0.001)
        self._stack_step_mm_spinbox.setSuffix(" mm")
        self._stack_step_mm_spinbox.valueChanged.connect(
            lambda v: setattr(widget._config.stack, "step_mm", v)
        )
        form.addRow("Step size:", self._stack_step_mm_spinbox)

        self._stack_n_slices_spinbox = QSpinBox()
        self._stack_n_slices_spinbox.setRange(1, 10000)
        self._stack_n_slices_spinbox.setValue(stack_cfg.n_slices)
        self._stack_n_slices_spinbox.valueChanged.connect(
            lambda v: setattr(widget._config.stack, "n_slices", v)
        )
        form.addRow("Slices:", self._stack_n_slices_spinbox)

        self._stack_npdi_per_slice_spinbox = QSpinBox()
        self._stack_npdi_per_slice_spinbox.setRange(1, 100000)
        self._stack_npdi_per_slice_spinbox.setValue(stack_cfg.frames_per_slice)
        self._stack_npdi_per_slice_spinbox.valueChanged.connect(
            lambda v: setattr(widget._config.stack, "frames_per_slice", v)
        )
        form.addRow("Frames / slice:", self._stack_npdi_per_slice_spinbox)

        self._stack_settle_ms_spinbox = QSpinBox()
        self._stack_settle_ms_spinbox.setRange(0, 3_600_000)
        self._stack_settle_ms_spinbox.setValue(stack_cfg.settle_ms)
        self._stack_settle_ms_spinbox.setSuffix(" ms")
        self._stack_settle_ms_spinbox.valueChanged.connect(
            lambda v: setattr(widget._config.stack, "settle_ms", v)
        )
        form.addRow("Settle time:", self._stack_settle_ms_spinbox)

        layout.addLayout(form)

        jog_row = QHBoxLayout()
        self._stack_home_button = QPushButton("Home")
        self._stack_home_button.setObjectName("stack_btn_home")
        self._stack_home_button.clicked.connect(
            lambda: stack_helpers.request_home_stack_motor(widget)
        )
        jog_row.addWidget(self._stack_home_button)
        self._stack_jog_back_button = QPushButton("<- Back")
        self._stack_jog_back_button.clicked.connect(
            lambda: stack_helpers.jog_stack(widget, -1)
        )
        jog_row.addWidget(self._stack_jog_back_button)
        self._stack_jog_front_button = QPushButton("Front ->")
        self._stack_jog_front_button.clicked.connect(
            lambda: stack_helpers.jog_stack(widget, 1)
        )
        jog_row.addWidget(self._stack_jog_front_button)
        layout.addLayout(jog_row)

        stack_runtime_group = QGroupBox("Runtime")
        stack_runtime_layout = QVBoxLayout(stack_runtime_group)
        stack_runtime_layout.setSpacing(4)
        stack_runtime_layout.setContentsMargins(8, 12, 8, 8)

        self._stack_target_label = QLabel()
        self.show_motor_position()
        self._stack_position_button = QPushButton("Read")
        self._stack_position_button.setToolTip(
            "Ask the motor where it is, for example after turning its knob."
        )
        self._stack_position_button.clicked.connect(self._on_motor_changed)
        position_row = QHBoxLayout()
        position_row.addWidget(self._stack_target_label, 1)
        position_row.addWidget(self._stack_position_button)
        stack_runtime_layout.addLayout(position_row)
        layout.addWidget(stack_runtime_group)

        self._stack_action_button = QPushButton()
        self._stack_action_button.clicked.connect(
            lambda: stack_helpers.dispatch_stack_action(widget)
        )
        layout.addWidget(self._stack_action_button)

        self._stack_shared_widgets = [
            self._stack_step_mm_spinbox,
        ]
        self._stack_start_widgets = [
            self._stack_start_mm_spinbox,
            self._stack_n_slices_spinbox,
            self._stack_npdi_per_slice_spinbox,
            self._stack_settle_ms_spinbox,
        ]

        self._stack_reset_button = QPushButton("Reset to defaults")
        self._stack_reset_button.clicked.connect(self.reset_to_defaults)
        layout.addWidget(self._stack_reset_button)

        stack_helpers.refresh_stack_controls(widget)
        layout.addStretch()

    def _on_motor_changed(self) -> None:
        """Drop the connection to the motor and ask the chosen one for its state."""
        widget = self._widget
        widget._config.stack.motor_port = self._stack_motor_combo.port()
        stack_helpers.close_motor_controller(widget)
        self._read_motor_travel()
        self.show_motor_position()
        stack_helpers.refresh_stack_controls(widget)

    def show_motor_position(self) -> None:
        """Show the last known position of the motor, or why there is none."""
        position_um = self._manual_motor_position_um
        if position_um is not None:
            text = f"{position_um / 1000.0:.3f} mm"
        elif self._stack_motor_combo.port() and not self._stack_motor_homed:
            text = "not homed"
        else:
            text = "-"
        self._stack_target_label.setText(f"Motor position: {text}")

    def _read_motor_travel(self) -> None:
        """Ask the chosen motor for its state and show the limits within its travel.

        A motor that reports a valid home reference needs no homing here.
        """
        widget = self._widget
        port = self._stack_motor_combo.port()
        self._motor_travel_mm = None
        self._stack_motor_homed = False
        self._manual_motor_position_um = None
        if port:
            try:
                travel_mm, homed, position_mm = read_motor_state(port)
                self._motor_travel_mm = travel_mm
                self._stack_motor_homed = homed
                # A position means nothing before the motor has found its home.
                if homed and position_mm is not None:
                    self._manual_motor_position_um = round(position_mm * 1000.0)
            except Exception as exc:  # noqa: BLE001
                ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
                widget._log_queue.put(
                    f"[{ts}] [viewer] The motor on {port} did not report its "
                    f"travel: {exc}\n"
                )
        travel = self._motor_travel_mm
        if travel is None:
            return
        stack = widget._config.stack
        low = min(max(stack.motor_min_mm, 0.0), travel)
        high = max(min(stack.motor_max_mm, travel), low)
        self._stack_limits_slider.blockSignals(True)
        self._stack_limits_slider.setRange(0.0, travel)  # ty: ignore[invalid-argument-type]
        self._stack_limits_slider.setValue((low, high))
        self._stack_limits_slider.blockSignals(False)

    def _on_limits_changed(self, limits: tuple[float, float]) -> None:
        """Keep the limits chosen on the slider.

        Parameters
        ----------
        limits : tuple of float
            Lowest and highest positions the motor may move to [mm].
        """
        widget = self._widget
        low, high = limits
        # Dragging a handle gives any value while the label shows one decimal: keep
        # what the label shows, so the motor stops where the user reads the limit.
        widget._config.stack.motor_min_mm = round(low, 1)
        # A handle left at the end of the travel is no limit: another motor, with
        # a longer travel, is then not held to this one's.
        at_end = self._motor_travel_mm is not None and high >= self._motor_travel_mm
        widget._config.stack.motor_max_mm = float("inf") if at_end else round(high, 1)
        # The open controller holds the previous limits.
        stack_helpers.close_motor_controller(widget)

    def set_angio_collision_warning(self, text: str) -> None:
        """Set an inline collision warning for z-stack output.

        Parameters
        ----------
        text : str
            Warning text. Empty text hides the warning.

        Returns
        -------
        None
            This helper updates the warning label in place.
        """
        has_text = bool(text)
        self._collision_warning.setText(text)
        self._collision_warning.setVisible(has_text)
        self._collision_warning.setMaximumHeight(16777215 if has_text else 0)

    def set_angio_preview(self, text: str) -> None:
        """Update the read-only next z-stack preview.

        Parameters
        ----------
        text : str
            Preview path or validation message.

        Returns
        -------
        None
            This helper updates the preview label in place.
        """
        self._angio_preview.set_full_text(text)

    # ------------------------------------------------------------------
    # Reset
    # ------------------------------------------------------------------

    def reset_to_defaults(self) -> None:
        """Reset all stack controls to the shipped defaults and save."""
        widget = self._widget
        defaults = cf_config.load_default_config().stack

        self._stack_step_mm_spinbox.setValue(defaults.step_mm)
        self._stack_n_slices_spinbox.setValue(defaults.n_slices)
        self._stack_npdi_per_slice_spinbox.setValue(defaults.frames_per_slice)
        self._stack_settle_ms_spinbox.setValue(defaults.settle_ms)

        # The motor and its limits describe the machine, not an acquisition: keep
        # them. Resetting must never widen a limit that protects the probe.
        defaults.motor_port = widget._config.stack.motor_port
        defaults.motor_min_mm = widget._config.stack.motor_min_mm
        defaults.motor_max_mm = widget._config.stack.motor_max_mm
        widget._config.stack = defaults
        cf_config.save_config(widget._config)
