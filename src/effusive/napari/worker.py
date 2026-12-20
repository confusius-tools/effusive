"""MATLAB worker lifecycle helpers for the Effusive napari widget."""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING


from qtpy.QtCore import QTimer

from effusive import shared_memory, worker_process
from effusive.napari import controls, udp_control
from effusive.napari import crop as crop_helpers
from effusive.napari import runtime as runtime_polling
from effusive.napari import stack as stack_helpers

if TYPE_CHECKING:
    from effusive.napari.widget import EffusiveWidget

STOP_TIMEOUT_S = 30
FORCE_STOP_TIMEOUT_S = 5


def system_root(value: str, env_key: str) -> str:
    """Return a system folder from the configuration, or its environment fallback.

    Parameters
    ----------
    value : str
        Folder saved in the configuration; empty when unset.
    env_key : str
        Environment variable used when `value` is empty.

    Returns
    -------
    str
        The folder, or an empty string when neither is set.
    """
    return value.strip() or os.environ.get(env_key, "").strip()


def build_worker_config(widget: "EffusiveWidget") -> dict:
    """Build the effective MATLAB worker configuration from widget state.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance providing the current UI state.

    Returns
    -------
    dict
        Configuration dictionary passed to the MATLAB worker subprocess.
    """
    tgc_points = widget._processing_panel.get_current_tgc_points()
    sp = widget._sequence_panel
    pp = widget._processing_panel
    config = dict(widget._worker_cfg)
    config["probeName"] = widget._sequence_panel._probe_combo.currentText()
    config["transmitFrequency"] = sp._freq_slider.value() / 1000.0
    config["voltage"] = pp._voltage_slider.value() / 10.0
    config["transmitAperturePercentage"] = pp._tx_aperture_slider.value()
    config["receiveAperturePercentage"] = pp._rx_aperture_slider.value()
    config["txrxPeriodUs"] = sp._fps_slider.period_us()
    config["transmitPulseLength"] = sp._pulse_slider.value()
    config["nTransmissions"] = sp._tx_count_slider.value()
    config["nRepeats"] = sp._ensemble_slider.value()
    config["planewaveOpeningAngle"] = sp._angle_slider.value()
    config["desiredEndDepthMm"] = sp.depth_mm()
    config["soundSpeed"] = sp._sound_speed_spinbox.value()
    config["tgcGain"] = tgc_points[0]
    config["tgcControlPoints"] = tgc_points
    config["storagePath"] = widget._metadata_panel._storage_edit.text()
    mp = widget._metadata_panel
    config["bidsSubject"] = mp._subject_edit.text().strip()
    config["bidsSession"] = mp._session_edit.text().strip()
    config["bidsTask"] = mp._task_edit.text().strip()
    config["bidsAcq"] = mp._acq_edit.text().strip()
    config["bidsProc"] = mp._proc_edit.text().strip()
    config["bidsRun"] = int(mp._run_spinbox.value())
    vantage_root = system_root(
        widget._config.system.vantage_root, "VERASONICS_VPF_ROOT"
    )
    if vantage_root:
        config["vantageRoot"] = vantage_root

    echoframe_mex_root = system_root(
        widget._config.system.echoframe_mex_root, "ECHOFRAME_MEX_ROOT"
    )
    if echoframe_mex_root:
        config["echoFrameMexRoot"] = echoframe_mex_root
    config["stackMotorPort"] = widget._worker_cfg.get(
        "stackMotorPort"
    ) or os.environ.get("EFFUSIVE_STACK_MOTOR_PORT", "")
    config["stackMotorMinMm"] = float(widget._config.stack.motor_min_mm)
    config["stackMotorMaxMm"] = float(widget._config.stack.motor_max_mm)
    if "simulateMode" not in config:
        config["simulateMode"] = 1 if widget._config.system.simulate_mode else 0
    return config


def start_acquisition(
    widget: "EffusiveWidget", worker_script: str, timer_ms: int
) -> None:
    """Start the MATLAB worker, shared memory, and polling timer.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance whose runtime state should be initialized.
    worker_script : str
        Absolute path to the MATLAB worker entry-point script.
    timer_ms : int
        Polling interval for the frame-refresh timer in milliseconds.

    Returns
    -------
    None
        This helper mutates widget state in place.
    """
    run_ready, run_reason = controls.startup_ready(widget, fresh=True)
    if not run_ready:
        ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
        widget._log_queue.put(f"[{ts}] [viewer] Start rejected: {run_reason}\n")
        widget._set_viewer_status_overlay("cf_status_ready")
        controls.refresh_control_locks(widget)
        return

    stack_helpers.reset_stack_preview(widget)
    controls.set_config_controls_locked(widget, True)
    controls.set_runtime_controls_enabled(widget, True)
    controls.set_run_button_state(widget, "running")
    widget._set_viewer_status_overlay("cf_status_starting")
    widget._frame_display_offset = 0
    widget._saving_published = False
    widget._count_restarts_after_frame = None
    widget._pending_display_frame_reset = False
    widget._pending_stack_resume_frame_reset = False
    widget._stack_completion_freeze_seen = False

    config = build_worker_config(widget)
    session_id = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    run_token = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    config["sessionId"] = session_id
    shm_names = {
        "meta": f"cf_meta_{run_token}",
        "bmode": f"cf_bmode_{run_token}",
        "pdi": f"cf_pdi_{run_token}",
        "cmd": f"cf_cmd_{run_token}",
        "rf": f"cf_rf_{run_token}",
        "stack": f"cf_stack_{run_token}",
        "ack": f"cf_ack_{run_token}",
    }
    config["sharedMemoryNameMeta"] = shm_names["meta"]
    config["sharedMemoryNameBmode"] = shm_names["bmode"]
    config["sharedMemoryNamePdi"] = shm_names["pdi"]
    config["sharedMemoryNameCmd"] = shm_names["cmd"]
    config["sharedMemoryNameRf"] = shm_names["rf"]
    config["sharedMemoryNameStack"] = shm_names["stack"]
    config["sharedMemoryNameAck"] = shm_names["ack"]

    session_path = Path(config["storagePath"]) / "effusive_runtime" / session_id

    log_path = session_path / f"effusive_{session_id}.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        widget._log_file = open(log_path, "w")
        ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
        widget._log_text.appendPlainText(f"[{ts}] [viewer] Log: {log_path}")
    except Exception as error:
        ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
        widget._log_text.appendPlainText(
            f"[{ts}] [viewer] Could not open log file: {error}"
        )
        widget._log_file = None

    widget._shared_memory_segments = shared_memory.create_segments(shm_names)
    widget._shared_memory_reader = shared_memory.ShmReader(shm_names)
    dp = widget._data_panel
    tissue, noise = widget._processing_panel.svd_cutoffs
    widget.write_shared_memory_command(
        freeze=1 if widget._pause_button.isChecked() else 0,
        save_to_disk=1 if widget._record_button.isChecked() else 0,
        save_rf=1 if dp._save_rf_checkbox.isChecked() else 0,
        save_rf_time_tag=1 if dp._save_rf_time_tag_checkbox.isChecked() else 0,
        save_bf=1 if dp._save_bf_checkbox.isChecked() else 0,
        save_pdi=1 if dp._save_pdi_checkbox.isChecked() else 0,
        svd_threshold=tissue,
        svd_lower_threshold=noise,
        freeze_req_id=widget.next_command_request_id("freeze"),
        save_req_id=widget.next_command_request_id("save"),
        svd_req_id=widget.next_command_request_id("svd"),
        svd_lower_req_id=widget.next_command_request_id("svd_lower"),
    )

    try:
        udp_control.start_udp_control_server(widget)
    except Exception as error:  # noqa: BLE001
        ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
        widget._log_queue.put(f"[{ts}] [viewer] UDP server start failed: {error}\n")
        widget._error_reason = f"the UDP control server could not start: {error}"
        if widget._shared_memory_reader is not None:
            widget._shared_memory_reader.close()
            widget._shared_memory_reader = None
        if widget._shared_memory_segments:
            shared_memory.close_segments(*widget._shared_memory_segments, unlink=True)
            widget._shared_memory_segments = ()
        if widget._log_file is not None:
            widget._log_file.close()
            widget._log_file = None
        widget._set_viewer_status_overlay("cf_status_error")
        controls.set_config_controls_locked(widget, False)
        controls.set_runtime_controls_enabled(widget, False)
        controls.set_run_button_state(widget, "ready")
        return

    start_worker_process(widget, worker_script, config)

    widget._timer = QTimer()
    widget._timer.setInterval(timer_ms)
    widget._timer.timeout.connect(lambda: runtime_polling.handle_timer_tick(widget))
    widget._timer.start()


def stop_acquisition(widget: "EffusiveWidget", from_close: bool = False) -> None:
    """Stop the MATLAB worker and clean up shared runtime resources.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance whose runtime state should be torn down.
    from_close : bool, default: False
        Whether cleanup is happening during widget close, which requires the
        cleanup path to run synchronously.

    Returns
    -------
    None
        This helper mutates widget state in place.
    """
    worker = widget._worker
    if worker is not None and widget._stop_deadline is None:
        widget._stop_deadline = time.monotonic() + STOP_TIMEOUT_S
        _log_stop(widget, "Sending vsExit to MATLAB...")
        widget.write_shared_memory_command(vsExit=1)

    udp_control.stop_udp_control_server(widget)
    if not from_close:
        if worker is not None:
            controls.set_runtime_controls_enabled(widget, False)
            controls.set_run_button_state(widget, "stopping")
            widget._set_viewer_status_overlay("cf_status_stopping")
        return

    deadline = widget._stop_deadline
    if worker is not None and deadline is not None:
        try:
            worker.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _force_stop(widget, worker)
            try:
                worker.wait(timeout=FORCE_STOP_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                _log_stop(widget, "Worker did not exit after forced shutdown.")
    release_acquisition(widget, unlink=True)


def poll_stop(widget: EffusiveWidget) -> bool:
    """Advance a requested stop on the Qt timer and report whether it owns the tick.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget whose worker is stopping.

    Returns
    -------
    bool
        True if this tick should skip normal acquisition polling.
    """
    worker = widget._worker
    deadline = widget._stop_deadline
    if worker is None or deadline is None:
        return False
    if worker.poll() is not None:
        release_acquisition(widget, unlink=False)
        finish_stop(widget)
    elif time.monotonic() >= deadline:
        _force_stop(widget, worker)
    return True


def _force_stop(widget: EffusiveWidget, worker: subprocess.Popen[str]) -> None:
    """Escalate an unresponsive worker exactly once."""
    if not widget._stop_forced:
        worker_process.force_stop_worker(worker)
        widget._stop_forced = True
        _log_stop(widget, "Stop timed out; forcing worker shutdown.")


def _log_stop(widget: EffusiveWidget, message: str) -> None:
    """Preserve shutdown diagnostics in the live queue and the session log."""
    ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
    line = f"[{ts}] [viewer] {message}\n"
    widget._log_queue.put(line)
    if widget._log_file is not None:
        try:
            widget._log_file.write(line)
            widget._log_file.flush()
        except OSError:
            pass


def release_acquisition(widget: EffusiveWidget, *, unlink: bool) -> None:
    """Release viewer runtime resources after worker shutdown.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget owning the worker and acquisition resources.
    unlink : bool
        Whether to unlink the shared-memory names immediately.
    """
    udp_control.stop_udp_control_server(widget)
    if widget._timer is not None:
        try:
            widget._timer.stop()
        except RuntimeError:
            pass
        widget._timer = None
    if widget._worker is not None and widget._worker.stdin is not None:
        widget._worker.stdin.close()
    widget._worker = None
    widget._stop_deadline = None
    widget._stop_forced = False
    if widget._shared_memory_reader is not None:
        widget._shared_memory_reader.close()
        widget._shared_memory_reader = None
    if widget._shared_memory_segments:
        shared_memory.close_segments(*widget._shared_memory_segments, unlink=unlink)
        widget._shared_memory_segments = ()
    if widget._log_file is not None:
        widget._log_file.close()
        widget._log_file = None


def finish_stop(widget: "EffusiveWidget") -> None:
    """Reset widget runtime state after the worker has fully stopped.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance whose runtime state should be reset.

    Returns
    -------
    None
        This helper mutates widget state in place.
    """
    sp = widget._stack_panel
    runtime_polling.drain_log(widget)
    widget._save_active = False
    widget._pending_save_target = None
    widget._pending_save_deadline_s = 0.0
    widget._freeze_active = False
    sp._stack_active = False
    sp._stack_error = False
    sp._stack_status_code = shared_memory.STACK_STATUS_IDLE
    sp._stack_current_slice = -1
    sp._stack_total_slices = 0
    sp._stack_target_position_um = 0
    sp._manual_motor_position_um = None
    sp._stack_motor_homed = False
    sp._last_stack_status = None
    stack_helpers.close_motor_controller(widget)
    widget._set_viewer_status_overlay("cf_status_ready")
    controls.set_config_controls_locked(widget, False)
    controls.set_runtime_controls_enabled(widget, False)
    controls.set_save_checkbox_state(widget, False)
    controls.sync_save_controls(widget)
    controls.set_run_button_state(widget, "ready")
    widget._image_depth_pixels = 0
    widget._image_width_pixels = 0
    widget._scale_set = False
    widget._last_frame = -1
    widget._frame_display_offset = 0
    widget._saving_published = False
    widget._count_restarts_after_frame = None
    widget._pending_display_frame_reset = False
    widget._pending_stack_resume_frame_reset = False
    widget._stack_completion_freeze_seen = False
    widget._set_viewer_info_overlay("")
    widget._crop_roi = None
    widget._last_rf_counter = 0
    widget._waiting_for_snapshot = False
    widget._last_timing_warning_monotonic = None
    widget._pending_resets.clear()
    stack_helpers.reset_stack_preview(widget)
    sp._stack_target_label.setText("Motor position: -")
    crop_helpers.set_crop_layer_editable(widget, True)
    controls.set_crop_button_state(widget, False)
    stack_helpers.refresh_stack_controls(widget)


def start_worker_process(
    widget: "EffusiveWidget", worker_script: str, config: dict
) -> None:
    """Launch the MATLAB worker subprocess and start stdout forwarding.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that will own the subprocess handle.
    worker_script : str
        Absolute path to the MATLAB worker entry-point script.
    config : dict
        Worker configuration dictionary serialized onto the command line.

    Returns
    -------
    None
        This helper mutates widget state in place.
    """
    widget._worker_failure = None
    widget._stack_failure = None
    widget._error_reason = None
    worker = worker_process.start_worker(
        [sys.executable, worker_script, json.dumps(config)]
    )
    widget._worker = worker
    threading.Thread(target=forward_output, args=(widget, worker), daemon=True).start()


def classify_worker_line(line: str) -> str:
    """Normalize worker stdout lines into viewer log source tags.

    Parameters
    ----------
    line : str
        One raw line emitted by the MATLAB worker or its child processes.

    Returns
    -------
    str
        Tagged log line body such as `[viewer] ...`, `[worker] ...`, or `[matlab] ...`.
    """
    stripped = line.lstrip()
    if stripped.startswith(("[worker]", "[viewer]", "[matlab]")):
        return line

    return f"[worker] {stripped}"


WORKER_FAILURE_MARKERS = (
    "VSX failed: ",
    "effusive.napari.setup failed: ",
    "Worker failed: ",
)
"""Prefixes of the worker lines that give the reason it failed."""

STACK_FAILURE_MARKERS = ("Z-stack error: ", "Stack jog error: ")
"""Prefixes of the MATLAB lines that give the reason the motor failed."""


def failure_reason(line: str, markers: tuple[str, ...]) -> str | None:
    """Return the reason a worker line gives for a failure, if it gives one.

    Parameters
    ----------
    line : str
        One line of worker output.
    markers : tuple of str
        Prefixes that introduce a reason.

    Returns
    -------
    str or None
        The text after the failure marker, or None for any other line.
    """
    for marker in markers:
        _, found, reason = line.partition(marker)
        if found and reason.strip():
            return reason.strip()
    return None


def forward_output(widget: EffusiveWidget, worker: subprocess.Popen[str]) -> None:
    """Forward worker stdout into the in-widget console and log file.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the worker subprocess and log sinks.
    worker : subprocess.Popen[str]
        Worker whose output is being forwarded.

    Returns
    -------
    None
        This helper streams output until the worker pipe closes.
    """
    if worker.stdout is None:
        return
    for line in worker.stdout:
        ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
        tagged_line = classify_worker_line(line.rstrip("\n"))
        tagged = f"[{ts}] {tagged_line}\n"
        widget._log_queue.put(tagged)
        reason = failure_reason(line, WORKER_FAILURE_MARKERS)
        if reason is not None:
            widget._worker_failure = reason
        reason = failure_reason(line, STACK_FAILURE_MARKERS)
        if reason is not None:
            widget._stack_failure = reason
        if "timetonextacq" in line.lower():
            widget._last_timing_warning_monotonic = time.monotonic()
        if widget._log_file is not None:
            try:
                widget._log_file.write(tagged)
                widget._log_file.flush()
            except Exception:
                pass
