"""Remote control of Effusive over a local TCP port.

Another program, such as an agent or a script, sends commands as lines of JSON and
gets one line back for each; `effusive.client` describes the protocol. The server
lives on the Qt main thread, so a command acts exactly as the matching control of
the window does, and the window keeps showing what happens.

Only the local machine can connect. No command opens a dialog: where the window
asks for a confirmation, the command needs `confirm=true`.
"""

from __future__ import annotations

import datetime
import inspect
import json
import textwrap
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import platformdirs
from napari.utils.notifications import notification_manager
from qtpy.QtCore import QObject, QTimer
from qtpy.QtNetwork import QHostAddress, QTcpServer, QTcpSocket
from qtpy.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QLabel,
    QLineEdit,
    QSpinBox,
    QWidget,
)

from effusive import client, txrx_timing
from effusive.napari import commands, controls, runtime
from effusive.napari import stack as stack_helpers
from effusive.napari import worker as worker_runtime

if TYPE_CHECKING:
    from effusive.napari.widget import EffusiveWidget

# How often a command that waits looks at the state again [ms].
POLL_MS = 50

# Parameter name -> (panel of the widget, control of the panel). Names carry the
# unit of the value; the control is the one that shows it in that unit.
PARAMETERS: dict[str, tuple[str, str]] = {
    "probe": ("_sequence_panel", "_probe_combo"),
    "transmit_frequency_mhz": ("_sequence_panel", "_freq_spinbox"),
    "frame_rate_hz": ("_sequence_panel", "_fps_spinbox"),
    "pulse_half_cycles": ("_sequence_panel", "_pulse_spinbox"),
    "transmissions": ("_sequence_panel", "_tx_count_spinbox"),
    "ensemble_size": ("_sequence_panel", "_ensemble_spinbox"),
    "opening_angle_deg": ("_sequence_panel", "_angle_spinbox"),
    "imaging_depth_mm": ("_sequence_panel", "_depth_spinbox"),
    "sound_speed_m_s": ("_sequence_panel", "_sound_speed_spinbox"),
    "voltage_v": ("_processing_panel", "_voltage_spinbox"),
    "tx_aperture_percent": ("_processing_panel", "_tx_aperture_spinbox"),
    "rx_aperture_percent": ("_processing_panel", "_rx_aperture_spinbox"),
    "svd_first_percent": ("_processing_panel", "_svd_first"),
    "svd_last_percent": ("_processing_panel", "_svd_last"),
    "tgc_all": ("_processing_panel", "_tgc_all_spinbox"),
    "rf_clipping_level": ("_processing_panel", "_clipping_level_spinbox"),
    "storage_path": ("_metadata_panel", "_storage_edit"),
    "subject": ("_metadata_panel", "_subject_edit"),
    "session": ("_metadata_panel", "_session_edit"),
    "task": ("_metadata_panel", "_task_edit"),
    "acq": ("_metadata_panel", "_acq_edit"),
    "proc": ("_metadata_panel", "_proc_edit"),
    "run": ("_metadata_panel", "_run_spinbox"),
    "save_rf": ("_data_panel", "_save_rf_checkbox"),
    "save_rf_time_tag": ("_data_panel", "_save_rf_time_tag_checkbox"),
    "save_beamformed": ("_data_panel", "_save_bf_checkbox"),
    "save_power_doppler": ("_data_panel", "_save_pdi_checkbox"),
    "simulate": ("_system_panel", "_simulate_checkbox"),
    "stack_start_mm": ("_stack_panel", "_stack_start_mm_spinbox"),
    "stack_step_mm": ("_stack_panel", "_stack_step_mm_spinbox"),
    "stack_slices": ("_stack_panel", "_stack_n_slices_spinbox"),
    "stack_frames_per_slice": ("_stack_panel", "_stack_npdi_per_slice_spinbox"),
    "stack_settle_ms": ("_stack_panel", "_stack_settle_ms_spinbox"),
}


class RemoteError(Exception):
    """A command was refused; the message goes back to the caller."""


@dataclass
class Pending:
    """A reply that is not ready yet.

    Attributes
    ----------
    poll : Callable
        Returns the result once it is ready and `None` before. Raises
        `RemoteError` when the command can no longer succeed.
    deadline : float
        `time.monotonic()` after which the command fails.
    timeout_error : str
        Error returned at the deadline.
    warnings : list of str
        Warnings the window showed when the command started.
    """

    poll: Callable[[], Any]
    deadline: float
    timeout_error: str
    warnings: list[str] = field(default_factory=list)


def _control(widget: "EffusiveWidget", name: str) -> tuple[QWidget, QWidget]:
    """Find the panel and the control behind a parameter.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the panels.
    name : str
        Name of the parameter.

    Returns
    -------
    panel : QWidget
        Panel the control belongs to.
    control : QWidget
        Control that holds the value.

    Raises
    ------
    RemoteError
        If no parameter has this name.
    """
    if name.startswith("tgc_point_"):
        spinboxes = widget._processing_panel._tgc_spinboxes
        index = name.removeprefix("tgc_point_")
        if index.isdigit() and 1 <= int(index) <= len(spinboxes):
            return widget._processing_panel, spinboxes[int(index) - 1]
    if name not in PARAMETERS:
        raise RemoteError(
            f"Unknown parameter '{name}'. The `help` command lists the parameters."
        )
    panel_name, control_name = PARAMETERS[name]
    panel = getattr(widget, panel_name)
    return panel, getattr(panel, control_name)


def _parameter_names(widget: "EffusiveWidget") -> list[str]:
    """List every parameter name, TGC points included.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the panels.

    Returns
    -------
    list of str
        Names accepted by `get` and `set`.
    """
    points = len(widget._processing_panel._tgc_spinboxes)
    return [*PARAMETERS, *(f"tgc_point_{index}" for index in range(1, points + 1))]


def _read(control: QWidget) -> Any:
    """Read the value a control shows.

    Parameters
    ----------
    control : QWidget
        Check box, list, text field or number field.

    Returns
    -------
    Any
        The value in the unit the control shows.
    """
    if isinstance(control, QCheckBox):
        return control.isChecked()
    if isinstance(control, QComboBox):
        return control.currentText()
    if isinstance(control, QLineEdit):
        return control.text()
    assert isinstance(control, (QSpinBox, QDoubleSpinBox))
    return control.value()


def _lock_reason(panel: QWidget) -> str:
    """Say why the controls of a panel are locked, as the panel does.

    Parameters
    ----------
    panel : QWidget
        Panel whose hint is looked up.

    Returns
    -------
    str
        The hint the panel shows, or a general sentence when it shows none.
    """
    for name, hint in vars(panel).items():
        if name.endswith("_lock_hint") and isinstance(hint, QLabel):
            if hint.text() and not hint.isHidden():
                return hint.text()
    return "It is locked in the current state."


def _check_number(name: str, control: QAbstractSpinBox, value: Any) -> None:
    """Refuse a value that a number field would not take as it is.

    Parameters
    ----------
    name : str
        Name of the parameter, for the error.
    control : QAbstractSpinBox
        Number field that would receive the value.
    value : Any
        Value asked for.

    Raises
    ------
    RemoteError
        If the value is not a number of the right kind, or is out of range. A
        field would clamp it silently; the caller must know instead.
    """
    assert isinstance(control, (QSpinBox, QDoubleSpinBox))
    whole = isinstance(control, QSpinBox)
    kinds = (int,) if whole else (int, float)
    if isinstance(value, bool) or not isinstance(value, kinds):
        kind = "a whole number" if whole else "a number"
        raise RemoteError(f"{name} must be {kind}, got {value!r}.")
    if not control.minimum() <= value <= control.maximum():
        raise RemoteError(
            f"{name} must be between {control.minimum():g} and "
            f"{control.maximum():g}, got {value:g}."
        )


def _set_parameter(widget: "EffusiveWidget", name: str, value: Any) -> None:
    """Change one parameter as its control would.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the panels.
    name : str
        Name of the parameter.
    value : Any
        New value, in the unit of the name.

    Raises
    ------
    RemoteError
        If the parameter is unknown or locked, or the value is not one its
        control takes.
    """
    panel, control = _control(widget, name)
    if not control.isEnabled():
        raise RemoteError(f"{name} cannot be changed now. {_lock_reason(panel)}")

    if isinstance(control, QCheckBox):
        if not isinstance(value, bool):
            raise RemoteError(f"{name} must be true or false, got {value!r}.")
        control.setChecked(value)
    elif isinstance(control, QComboBox):
        choices = [control.itemText(index) for index in range(control.count())]
        if value not in choices:
            raise RemoteError(f"{name} must be one of {choices}, got {value!r}.")
        control.setCurrentText(value)
    elif isinstance(control, QLineEdit):
        if not isinstance(value, str):
            raise RemoteError(f"{name} must be text, got {value!r}.")
        control.setText(value)
    else:
        assert isinstance(control, (QSpinBox, QDoubleSpinBox))
        _check_number(name, control, value)
        if name == "voltage_v":
            # The slider, not the field: the field asks before a large rise.
            widget._processing_panel._voltage_slider.setValue(round(value * 10))
        elif name == "frame_rate_hz":
            # The field only reacts to typing; this is what typing ends up calling.
            period_us = txrx_timing.quantize_txrx_rate(float(value)).period_us
            commands.handle_txrx_period(widget, period_us)
        else:
            control.setValue(value)


def _state(widget: "EffusiveWidget") -> str:
    """Name the state of the acquisition in one word.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the run state.

    Returns
    -------
    str
        `idle`, `starting`, `stopping`, `stack`, `paused`, `recording` or
        `running`.
    """
    if widget._run_button_state == "ready":
        return "idle"
    if widget._run_button_state == "stopping":
        return "stopping"
    if not controls.acquisition_live(widget):
        return "starting"
    if widget._stack_panel._stack_active:
        return "stack"
    if widget._pause_button.isChecked():
        return "paused"
    if widget._save_active:
        return "recording"
    return "running"


def _status(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Describe what Effusive is doing.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the run state.
    params : dict
        Unused; `status` takes no parameter.

    Returns
    -------
    dict
        State, frame shown, the line under the image (frame, time and any
        integrity problem), motor position and the reason of the last error.
    """
    position_um = widget._stack_panel._manual_motor_position_um
    return {
        "state": _state(widget),
        "frame": max(widget._last_frame - widget._frame_display_offset, 0),
        "info": str(widget._viewer_info_overlay.text),
        "motor_homed": bool(widget._stack_panel._stack_motor_homed),
        "motor_position_mm": None if position_um is None else position_um / 1000.0,
        "error": widget._error_reason,
    }


def _get(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Read parameters.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the panels.
    params : dict
        `names`: list of parameter names. All parameters when left out.

    Returns
    -------
    dict
        Value of each parameter asked for.
    """
    names = params.get("names", _parameter_names(widget))
    if isinstance(names, str):
        names = [names]
    return {name: _read(_control(widget, name)[1]) for name in names}


def _set(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Change parameters, one after the other.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the panels.
    params : dict
        Parameter names and their new values.

    Returns
    -------
    dict
        Value each parameter has afterwards, which can differ from the one asked
        for when the control rounds it.

    Raises
    ------
    RemoteError
        At the first parameter that is refused; the ones before it stay changed.
    """
    if not params:
        raise RemoteError("`set` needs at least one parameter, such as voltage_v=3.")
    for name, value in params.items():
        _set_parameter(widget, name, value)
    return {name: _read(_control(widget, name)[1]) for name in params}


def _run(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Start the acquisition, as the play button does.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the run state.
    params : dict
        Unused; `run` takes no parameter.

    Returns
    -------
    dict
        The status right after the start. Use `wait` to know when frames come.

    Raises
    ------
    RemoteError
        If Effusive is not idle or is not ready to start.
    """
    if widget._run_button_state != "ready":
        raise RemoteError(f"Effusive is already {_state(widget)}.")
    ready, reason = controls.startup_ready(widget, fresh=True)
    if not ready:
        raise RemoteError(f"Effusive cannot start: {reason}")
    widget._on_run_clicked()
    return _status(widget, {})


def _measure_dma(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Measure the DMA link, as the Measure button of the System panel does.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the run state.
    params : dict
        Unused; `measure_dma` takes no parameter.

    Returns
    -------
    dict
        The status right after the start. The measurement stops by itself after
        about 20 s: `wait state=idle`, then `log` gives the rate.

    Raises
    ------
    RemoteError
        If Effusive is not idle, simulates, or refuses the measurement; the error
        gives the console's reason.
    """
    if widget._run_button_state != "ready":
        raise RemoteError(f"Effusive is already {_state(widget)}.")
    if widget._config.system.simulate_mode:
        raise RemoteError("Turn simulation off to measure the DMA link.")
    widget.measure_dma_link()
    if widget._run_button_state == "ready":
        raise RemoteError(_last_console_line(widget))
    return _status(widget, {})


def _quit(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Close Effusive, as the close button of the window does.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget whose viewer closes.
    params : dict
        `confirm`: must be true to quit while recording, which ends the
        recording.

    Returns
    -------
    dict
        `closing`. A running acquisition stops first, as on a close.

    Raises
    ------
    RemoteError
        If Effusive records and `confirm` is not true.
    """
    recording = widget._save_active or widget._record_button.isChecked()
    if recording and params.get("confirm") is not True:
        raise RemoteError(
            "Quitting now ends the current recording. Send confirm=true to quit anyway."
        )
    # Once the reply is sent: closing ends the event loop that sends it.
    QTimer.singleShot(0, widget.viewer.close)
    return {"state": "closing"}


def _stop(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Stop the acquisition, as the stop button does.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the run state.
    params : dict
        `confirm`: must be true to stop while recording, which ends the
        recording.

    Returns
    -------
    dict
        The status right after the request. Use `wait` to know when it is idle.

    Raises
    ------
    RemoteError
        If Effusive is not running, or records and `confirm` is not true.
    """
    if widget._run_button_state != "running":
        raise RemoteError(f"Effusive is {_state(widget)}, there is nothing to stop.")
    recording = widget._save_active or widget._record_button.isChecked()
    if recording and params.get("confirm") is not True:
        raise RemoteError(
            "Stopping now ends the current recording. Send confirm=true to stop anyway."
        )
    worker_runtime.stop_acquisition(widget)
    return _status(widget, {})


def _pause(widget: "EffusiveWidget", paused: bool) -> dict[str, Any]:
    """Pause or resume the acquisition, as the pause button does.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the pause button.
    paused : bool
        Whether to pause; resume otherwise.

    Returns
    -------
    dict
        The status after the change.

    Raises
    ------
    RemoteError
        If the pause button is not available in the current state.
    """
    if not widget._pause_button.isEnabled():
        raise RemoteError(
            f"Effusive is {_state(widget)}: it can be paused and resumed only "
            "while frames come and no z-stack runs."
        )
    widget._pause_button.setChecked(paused)
    return _status(widget, {})


def _wait(widget: "EffusiveWidget", params: dict[str, Any]) -> Pending:
    """Answer once Effusive reaches a state.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the run state.
    params : dict
        `state`: the state to wait for, one that `status` reports.
        `timeout_s`: longest wait [s], 60 by default.

    Returns
    -------
    Pending
        Resolves to the status once the state is reached.

    Raises
    ------
    RemoteError
        If `state` or `timeout_s` is missing or malformed.
    """
    target = params.get("state")
    states = ("idle", "starting", "stopping", "stack", "paused", "recording", "running")
    if target not in states:
        raise RemoteError(f"`wait` needs state= one of {list(states)}.")
    timeout_s = params.get("timeout_s", 60)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
        raise RemoteError(f"timeout_s must be a number of seconds, got {timeout_s!r}.")
    left_idle = _state(widget) != "idle"

    def poll() -> dict[str, Any] | None:
        nonlocal left_idle
        state = _state(widget)
        left_idle = left_idle or state != "idle"
        if state == target:
            return _status(widget, {})
        # An acquisition that fell back to idle will not reach another state.
        if state == "idle" and left_idle:
            reason = widget._error_reason or "the acquisition stopped"
            raise RemoteError(f"Effusive went back to idle: {reason}")
        return None

    return Pending(
        poll,
        time.monotonic() + float(timeout_s),
        f"Effusive did not reach '{target}' within {timeout_s:g} s.",
    )


# Names `record_start` takes to say what is recorded.
RECORDING_LABELS = ("subject", "session", "task", "acq", "proc", "run")


def _record_start(widget: "EffusiveWidget", params: dict[str, Any]) -> Pending:
    """Start recording, as the record button does.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the record button.
    params : dict
        Optional `subject`, `session`, `task`, `acq`, `proc` and `run`, set
        before the recording starts.

    Returns
    -------
    Pending
        Resolves to the status once MATLAB records.

    Raises
    ------
    RemoteError
        If a label is refused, a recording is already on, or the record button
        is not available; the error gives the reason the button shows.
    """
    unknown = sorted(set(params) - set(RECORDING_LABELS))
    if unknown:
        raise RemoteError(
            f"`record_start` takes {list(RECORDING_LABELS)}, not {unknown}."
        )
    button = widget._record_button
    if widget._save_active or button.isChecked():
        raise RemoteError("Effusive is already recording.")
    for name, value in params.items():
        _set_parameter(widget, name, value)
    if not button.isEnabled():
        raise RemoteError(f"Effusive cannot record now. {button.toolTip()}")
    button.setChecked(True)
    if not button.isChecked():
        raise RemoteError("Effusive refused to record; see the console.")

    def poll() -> dict[str, Any] | None:
        if widget._save_active:
            return _status(widget, {})
        if not button.isChecked():
            raise RemoteError("MATLAB did not start the recording; see the console.")
        return None

    return Pending(
        poll, time.monotonic() + 10.0, "MATLAB did not start recording within 10 s."
    )


def _record_stop(widget: "EffusiveWidget", params: dict[str, Any]) -> Pending:
    """Stop recording, as the record button does.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the record button.
    params : dict
        Unused; `record_stop` takes no parameter.

    Returns
    -------
    Pending
        Resolves to the status once MATLAB has stopped recording.

    Raises
    ------
    RemoteError
        If Effusive is not recording.
    """
    button = widget._record_button
    if not (widget._save_active or button.isChecked()):
        raise RemoteError("Effusive is not recording.")
    button.setChecked(False)

    def poll() -> dict[str, Any] | None:
        return None if widget._save_active else _status(widget, {})

    return Pending(
        poll, time.monotonic() + 10.0, "MATLAB did not stop recording within 10 s."
    )


def _last_console_line(widget: "EffusiveWidget") -> str:
    """Return the last line of the console, where the window explains a refusal.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the console.

    Returns
    -------
    str
        The line, without its time stamp and source.
    """
    runtime.drain_log(widget)
    lines = widget._log_text.toPlainText().splitlines()
    return lines[-1].split("] ", 2)[-1] if lines else "See the console."


def _motor_move(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Move the motor, within the travel limits set in the window.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the motor.
    params : dict
        Either `by_mm`, a step from where the motor is, or `to_mm`, a
        position.

    Returns
    -------
    dict
        The status after the move was sent; the motor may still be on its way.

    Raises
    ------
    RemoteError
        If the motor is locked or not homed, the move leaves the travel limits,
        or the motor was moved by hand since its position was last read. In that
        last case nothing moves and the status gives the new position.
    """
    numbers = {
        name: value
        for name, value in params.items()
        if name in ("by_mm", "to_mm")
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
    }
    if len(numbers) != 1 or len(params) != 1:
        raise RemoteError("`motor_move` needs one number: by_mm= or to_mm=.")
    reason = stack_helpers.get_jog_lock_reason(widget)
    if reason:
        raise RemoteError(reason)
    panel = widget._stack_panel
    controller = stack_helpers.open_motor_controller(widget)
    try:
        if "by_mm" in numbers:
            controller.jog_relative(float(numbers["by_mm"]))
        else:
            controller.move_to(float(numbers["to_mm"]))
    except RuntimeError as exc:
        raise RemoteError(f"{exc}.") from exc
    finally:
        panel._manual_motor_position_um = stack_helpers.convert_mm_to_um(
            controller.current_position_mm
        )
        panel.show_motor_position()
    return _status(widget, {})


def _motor_home(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Home the motor, as the Home button does once confirmed.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the motor.
    params : dict
        `confirm`: must be true. Homing drives the motor to 0 mm whatever the
        travel limits are.

    Returns
    -------
    dict
        The status once the motor is homed.

    Raises
    ------
    RemoteError
        If `confirm` is not true, the motor is locked, or homing failed.
    """
    if params.get("confirm") is not True:
        raise RemoteError(
            "Homing drives the motor to 0 mm whatever the travel limits are. Send "
            "confirm=true once the path is clear."
        )
    reason = stack_helpers.get_motion_lock_reason(widget)
    if reason:
        raise RemoteError(reason)
    stack_helpers.home_stack_motor(widget)
    if not widget._stack_panel._stack_motor_homed:
        raise RemoteError(_last_console_line(widget))
    return _status(widget, {})


def _stack_start(widget: "EffusiveWidget", params: dict[str, Any]) -> Pending:
    """Start a z-stack, as the button of the Z-stack panel does.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the Z-stack panel.
    params : dict
        Optional `start_mm`, `step_mm`, `slices`, `frames_per_slice` and
        `settle_ms`, set before the stack starts.

    Returns
    -------
    Pending
        Resolves to the status once the z-stack runs. Follow with `wait` for
        the state it ends in, `paused`, which shows the stack.

    Raises
    ------
    RemoteError
        If a setting is refused, a z-stack already runs, or the window refuses
        to start one.
    """
    names = ("start_mm", "step_mm", "slices", "frames_per_slice", "settle_ms")
    unknown = sorted(set(params) - set(names))
    if unknown:
        raise RemoteError(f"`stack_start` takes {list(names)}, not {unknown}.")
    panel = widget._stack_panel
    if panel._stack_active:
        raise RemoteError("A z-stack is already running.")
    if not panel._stack_action_button.isEnabled():
        # The button says why it is disabled, an existing output file for example.
        reason = panel._stack_action_button.toolTip() or _lock_reason(panel)
        raise RemoteError(f"A z-stack cannot start now. {reason}")
    for name, value in params.items():
        _set_parameter(widget, f"stack_{name}", value)
    requests = widget._command_request_ids["stack"]
    stack_helpers.start_stack(widget)
    if widget._command_request_ids["stack"] == requests:
        raise RemoteError(_last_console_line(widget))

    def poll() -> dict[str, Any] | None:
        return _status(widget, {}) if panel._stack_active else None

    return Pending(
        poll, time.monotonic() + 10.0, "MATLAB did not start the z-stack within 10 s."
    )


def _stack_abort(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Abort the running z-stack, as the button of the Z-stack panel does.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the Z-stack panel.
    params : dict
        Unused; `stack_abort` takes no parameter.

    Returns
    -------
    dict
        The status right after the request.

    Raises
    ------
    RemoteError
        If no z-stack runs.
    """
    if not widget._stack_panel._stack_active:
        raise RemoteError("No z-stack is running.")
    stack_helpers.abort_stack(widget)
    return _status(widget, {})


def _snapshot(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Save what the viewer shows: the images as arrays and the canvas as a PNG.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the image layers.
    params : dict
        `folder`: where to write. A folder of the user cache by default,
        from which snapshots older than a day are removed.

    Returns
    -------
    dict
        Paths of the files: `power_doppler` and `bmode` are `.npy` arrays of the
        frames shown, `screenshot` is the canvas as the user sees it. It is left
        out when the window is not on a screen.

    Raises
    ------
    RemoteError
        If no image has been shown yet.
    """
    if widget._pdi_layer is None or widget._bmode_layer is None:
        raise RemoteError("There is no image yet: start the acquisition first.")
    default = Path(platformdirs.user_cache_dir("effusive")) / "snapshots"
    folder = Path(str(params.get("folder", default)))
    folder.mkdir(parents=True, exist_ok=True)
    if folder == default:
        # Nothing else empties the cache: drop the snapshots of earlier days.
        day_ago = time.time() - 86400.0
        for old in folder.iterdir():
            if old.is_file() and old.stat().st_mtime < day_ago:
                old.unlink(missing_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    paths = {
        "power_doppler": folder / f"{stamp}_power_doppler.npy",
        "bmode": folder / f"{stamp}_bmode.npy",
        "screenshot": folder / f"{stamp}_screenshot.png",
    }
    np.save(paths["power_doppler"], np.asarray(widget._pdi_layer.data))
    np.save(paths["bmode"], np.asarray(widget._bmode_layer.data))
    try:
        widget.viewer.screenshot(
            str(paths["screenshot"]), canvas_only=True, flash=False
        )
    except Exception:  # noqa: BLE001
        # A window that is not on a screen has no canvas to grab; the arrays
        # are what a program needs.
        del paths["screenshot"]
    return {name: str(path) for name, path in paths.items()}


def _log(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Return the last lines of the console.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the console.
    params : dict
        `lines`: how many lines, 50 by default.

    Returns
    -------
    dict
        The lines, oldest first.
    """
    count = params.get("lines", 50)
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise RemoteError(f"lines must be a whole number above 0, got {count!r}.")
    runtime.drain_log(widget)
    return {"lines": widget._log_text.toPlainText().splitlines()[-count:]}


def _help(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """List the commands and the parameters.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the panels.
    params : dict
        `name`: describe that command and its parameters in full instead.

    Returns
    -------
    dict
        One line for each command, and the names `get` and `set` accept. With
        `name`, the command and its description.

    Raises
    ------
    RemoteError
        If `name` is not a command.
    """
    if "name" in params:
        if params["name"] not in COMMANDS:
            raise RemoteError(f"Unknown command '{params['name']}'.")
        handler, summary = COMMANDS[params["name"]]
        return {
            "command": params["name"],
            "description": inspect.getdoc(handler) or summary,
        }
    return {
        "commands": {name: summary for name, (_, summary) in COMMANDS.items()},
        "parameters": _parameter_names(widget),
    }


Handler = Callable[["EffusiveWidget", dict[str, Any]], Any]


def _reset(widget: "EffusiveWidget", params: dict[str, Any]) -> dict[str, Any]:
    """Reset the settings to the shipped defaults, as the buttons of the panels do.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the panels.
    params : dict
        Not used.

    Returns
    -------
    dict
        `reset`: the panels that were reset. `locked`: those whose button is
        disabled in the current state, left as they were. The probe, the motor and
        its limits are kept, as with the buttons.
    """
    done: dict[str, list[str]] = {"reset": [], "locked": []}
    for name in ("sequence", "processing", "stack"):
        panel = getattr(widget, f"_{name}_panel")
        enabled = getattr(panel, f"_{name}_reset_button").isEnabled()
        if enabled:
            panel.reset_to_defaults()
        done["reset" if enabled else "locked"].append(name)
    return done


COMMANDS: dict[str, tuple[Handler, str]] = {
    "help": (_help, "List the commands and the parameters; name=COMMAND for one."),
    "status": (_status, "State, frame, motor position and last error."),
    "get": (_get, "Read parameters: names=[...], or all of them."),
    "set": (_set, "Change parameters: name=value ..., in the unit of the name."),
    "reset": (_reset, "Reset the sequence, processing and z-stack settings."),
    "run": (_run, "Start the acquisition. Follow with wait state=running."),
    "stop": (_stop, "Stop the acquisition. confirm=true while recording."),
    "measure_dma": (
        _measure_dma,
        "Measure the DMA link for 20 s, transmitting nothing.",
    ),
    "pause": (lambda widget, params: _pause(widget, True), "Pause the acquisition."),
    "resume": (lambda widget, params: _pause(widget, False), "Resume it."),
    "wait": (_wait, "Answer once state=... is reached, or after timeout_s."),
    "record_start": (_record_start, "Record. Optional subject=, session=, run= ..."),
    "record_stop": (_record_stop, "Stop recording."),
    "motor_move": (_motor_move, "Move the motor: by_mm= or to_mm=."),
    "motor_home": (_motor_home, "Home the motor to 0 mm. Needs confirm=true."),
    "stack_start": (_stack_start, "Start a z-stack. Optional start_mm=, slices= ..."),
    "stack_abort": (_stack_abort, "Abort the running z-stack."),
    "snapshot": (_snapshot, "Save the images shown (.npy) and the canvas (.png)."),
    "log": (_log, "Last lines of the console: lines=50."),
    "quit": (_quit, "Close Effusive. confirm=true while recording."),
}


def usage() -> str:
    """Describe the command line of the remote control, without a running Effusive.

    Returns
    -------
    str
        The usage, the conventions of the replies, the commands and the parameters.
    """
    commands = "\n".join(
        f"  {name:<13} {summary}" for name, (_, summary) in COMMANDS.items()
    )
    names = [*PARAMETERS, "tgc_point_1 ... tgc_point_8"]
    return (
        "usage: effusive ctl [--port=N] <command> [name=value ...]\n\n"
        "Send one command to the Effusive window running on this computer\n"
        f"(127.0.0.1, port {client.DEFAULT_PORT} unless changed in its configuration).\n"
        "A command does what the matching control of the window does, and is\n"
        "refused with the reason when that control is locked. Values are JSON:\n"
        "voltage_v=3, save_rf=true, subject=01 (text needs no quotes).\n\n"
        "The result is printed as JSON, with exit status 0. Otherwise the reason\n"
        "is printed on the standard error, with exit status:\n"
        f"  {client.EXIT_REFUSED}  Effusive refused the command: change the request.\n"
        f"  {client.EXIT_USAGE}  the command line is wrong: nothing was sent.\n"
        f"  {client.EXIT_UNREACHABLE}  no Effusive answered: none runs, or it did not"
        " reply in time.\n\n"
        f"commands:\n{commands}\n\n"
        "parameters of get and set:\n"
        f"{textwrap.fill(', '.join(names), 78, initial_indent='  ', subsequent_indent='  ')}\n\n"
        "examples:\n"
        "  effusive ctl status\n"
        "  effusive ctl set subject=01 voltage_v=3\n"
        "  effusive ctl run\n"
        "  effusive ctl wait state=running timeout_s=120\n"
        "  effusive ctl help name=record_start   (needs a running Effusive)\n"
    )


_READ_ONLY_COMMANDS = ("help", "status", "get", "wait", "log")


def _log_remote(widget: "EffusiveWidget", text: str) -> None:
    """Write a line about a remote command to the console.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the console.
    text : str
        What was asked, or why it was refused.
    """
    ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
    widget._log_queue.put(f"[{ts}] [remote] {text}\n")


def handle_request(widget: "EffusiveWidget", line: bytes) -> dict[str, Any] | Pending:
    """Run the command of one request line.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget the command acts on.
    line : bytes
        One line of JSON: `{"command": ..., "params": {...}}`.

    Returns
    -------
    dict or Pending
        The reply to send, or a `Pending` for a command that waits.
    """
    # An error the window would show as a notification fails the command too,
    # and a warning comes back with the result.
    errors: list[str] = []
    warnings: list[str] = []

    def collect(notification: Any) -> None:
        """Keep an error or a warning the window shows during the command.

        Parameters
        ----------
        notification : Any
            Notification napari is about to show.
        """
        if str(notification.severity) == "error":
            errors.append(str(notification.message))
        elif str(notification.severity) == "warning":
            warnings.append(str(notification.message))

    notification_manager.notification_ready.connect(collect)
    try:
        request = json.loads(line)
        if not isinstance(request, dict) or not isinstance(request.get("command"), str):
            raise RemoteError('A request is {"command": "...", "params": {...}}.')
        params = request.get("params", {})
        if not isinstance(params, dict):
            raise RemoteError("params must be an object of names and values.")
        if request["command"] not in COMMANDS:
            raise RemoteError(
                f"Unknown command '{request['command']}'. The `help` command "
                "lists the commands."
            )
        # The console tells what a program did apart from what the user clicked.
        # Commands that only read are left out: a program polls them.
        acts = request["command"] not in _READ_ONLY_COMMANDS
        if acts:
            asked = " ".join(
                [
                    request["command"],
                    *(f"{k}={json.dumps(v)}" for k, v in params.items()),
                ]
            )
            _log_remote(widget, asked)
        result = COMMANDS[request["command"]][0](widget, params)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"The request is not valid JSON: {exc}"}
    except RemoteError as exc:
        _log_remote(widget, f"refused: {exc}")
        return {"ok": False, "error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        # The window stays up whatever a command hits; the caller gets the reason.
        _log_remote(widget, f"failed: {type(exc).__name__}: {exc}")
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        notification_manager.notification_ready.disconnect(collect)
    if errors:
        _log_remote(widget, f"refused: {' '.join(errors)}")
        return {"ok": False, "error": " ".join(errors)}
    if isinstance(result, Pending):
        result.warnings = warnings
        return result
    return _success(result, warnings)


def _success(result: Any, warnings: list[str]) -> dict[str, Any]:
    """Build the reply of a command that worked.

    Parameters
    ----------
    result : Any
        What the command returns.
    warnings : list of str
        Warnings the window showed while the command ran.

    Returns
    -------
    dict
        The reply, with the warnings in it when there are some.
    """
    reply = {"ok": True, "result": result}
    if warnings:
        reply["warnings"] = warnings
    return reply


class RemoteControlServer(QObject):
    """TCP server that runs remote commands on the Qt main thread.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget the commands act on. It also parents the server, so both go
        together.
    """

    def __init__(self, widget: "EffusiveWidget") -> None:
        super().__init__(widget)
        self._widget = widget
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._on_connection)
        self._waiting: list[tuple[QTcpSocket, Pending]] = []
        # The server must hold the open connections itself: a socket and the
        # handlers connected to it only refer to each other, so Python's garbage
        # collector may drop them, and the request is then never read.
        self._sockets: set[QTcpSocket] = set()
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll_waiting)

    def listen(self, port: int) -> bool:
        """Start accepting connections from the local machine.

        Parameters
        ----------
        port : int
            Port to listen on; 0 lets the system pick one.

        Returns
        -------
        bool
            False when the port cannot be used, for instance because another
            Effusive holds it.
        """
        local = QHostAddress(QHostAddress.SpecialAddress.LocalHost)
        return self._server.listen(local, port)

    def port(self) -> int:
        """Return the port the server listens on.

        Returns
        -------
        int
            The port, or 0 when the server does not listen.
        """
        return self._server.serverPort()

    def error(self) -> str:
        """Return why the server could not listen.

        Returns
        -------
        str
            Message of the last error of the server.
        """
        return self._server.errorString()

    def _on_connection(self) -> None:
        """Serve each new connection until its peer closes it."""
        while (socket := self._server.nextPendingConnection()) is not None:
            self._sockets.add(socket)
            socket.readyRead.connect(lambda s=socket: self._on_ready_read(s))
            socket.disconnected.connect(lambda s=socket: self._on_disconnected(s))
            # A request sent with the connection may be there already, when the
            # window was busy: its `readyRead` came before anyone listened.
            self._on_ready_read(socket)

    def _on_ready_read(self, socket: QTcpSocket) -> None:
        """Answer every complete request line a connection has sent.

        Parameters
        ----------
        socket : QTcpSocket
            Connection with data to read.
        """
        while socket.canReadLine():
            line = bytes(socket.readLine().data()).strip()
            if not line:
                continue
            reply = handle_request(self._widget, line)
            if isinstance(reply, Pending):
                self._waiting.append((socket, reply))
                self._timer.start()
            else:
                self._send(socket, reply)

    def _on_disconnected(self, socket: QTcpSocket) -> None:
        """Forget a closed connection and what it was waiting for.

        Parameters
        ----------
        socket : QTcpSocket
            Connection its peer closed.
        """
        self._waiting = [entry for entry in self._waiting if entry[0] is not socket]
        self._sockets.discard(socket)
        socket.deleteLater()

    def _poll_waiting(self) -> None:
        """Answer the waiting commands whose result is ready or overdue."""
        still_waiting = []
        for socket, pending in self._waiting:
            try:
                result = pending.poll()
            except RemoteError as exc:
                self._send(socket, {"ok": False, "error": str(exc)})
                continue
            if result is not None:
                self._send(socket, _success(result, pending.warnings))
            elif time.monotonic() > pending.deadline:
                self._send(socket, {"ok": False, "error": pending.timeout_error})
            else:
                still_waiting.append((socket, pending))
        self._waiting = still_waiting
        if not self._waiting:
            self._timer.stop()

    def _send(self, socket: QTcpSocket, reply: dict[str, Any]) -> None:
        """Write one reply line to a connection.

        Parameters
        ----------
        socket : QTcpSocket
            Connection that sent the request.
        reply : dict
            Reply to encode as one line of JSON.
        """
        socket.write(json.dumps(reply).encode() + b"\n")
        socket.flush()
