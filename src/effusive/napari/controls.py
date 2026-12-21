"""UI state management helpers for the Effusive napari widget.

This module owns all control-state transitions: button text, enabled states,
lock hints, and the save/pause/stack control synchronisation that must stay
consistent across runtime transitions.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

from qtpy.QtWidgets import QLabel, QWidget

from effusive import bids, shared_memory
from effusive.napari import crop as crop_helpers
from effusive.napari import preflight
from effusive.napari import stack as stack_helpers
from effusive.napari.theme import ACCENT_DARK, ACCENT_LIGHT, make_lucide_icon

if TYPE_CHECKING:
    from effusive.napari.widget import EffusiveWidget


def _repolish(widget: QWidget) -> None:
    """Refresh a Qt widget's stylesheet state if a style object exists.

    Parameters
    ----------
    widget : QWidget
        Widget whose style should be re-applied.
    """
    style = widget.style()
    if style is None:
        return
    style.unpolish(widget)
    style.polish(widget)


def bids_startup_ready(widget: "EffusiveWidget") -> tuple[bool, str]:
    """Return whether the storage folder and BIDS metadata allow starting Effusive.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the storage root and BIDS identity fields.

    Returns
    -------
    tuple of bool and str
        Pair `(ready, reason)` where `reason` is suitable for a tooltip.
    """
    # The storage root is read once at startup and also holds the runtime logs, so
    # it cannot be chosen after acquisition has started.
    if not widget._metadata_panel._storage_edit.text().strip():
        return False, "Choose a storage folder in the System panel before starting."
    try:
        bids.validate_bids_label(
            widget._metadata_panel._subject_edit.text(), "Subject", required=True
        )
        bids.validate_bids_label(
            widget._metadata_panel._session_edit.text(), "Session", required=True
        )
    except ValueError as error:
        return False, str(error)
    return True, "Start or stop Effusive."


def startup_ready(widget: "EffusiveWidget", fresh: bool = False) -> tuple[bool, str]:
    """Return whether Effusive may start: the metadata is complete and the budget fits.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the storage identity fields and the Sequence panel.
    fresh : bool, default: False
        Read the memory of the machine again before judging the budget, as when Run
        is pressed. The GPU may be busier than when the controls last changed.

    Returns
    -------
    tuple of bool and str
        Pair `(ready, reason)` where `reason` is suitable for a tooltip.
    """
    ready, reason = bids_startup_ready(widget)
    if not ready:
        return ready, reason
    blocked = preflight.startup_block_reason(widget, fresh=fresh)
    if blocked is not None:
        return False, blocked
    return True, reason


def bids_record_ready(widget: "EffusiveWidget") -> tuple[bool, str]:
    """Return whether BIDS mode has enough metadata to start `fusi` recording.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the required system and recording fields.

    Returns
    -------
    tuple of bool and str
        Pair `(ready, reason)` where `reason` is suitable for a tooltip.
    """
    try:
        bids.validate_bids_entities(
            datatype=bids.FUSI_DATATYPE,
            subject=widget._metadata_panel._subject_edit.text(),
            session=widget._metadata_panel._session_edit.text(),
            task=widget._metadata_panel._task_edit.text(),
            acq=widget._metadata_panel._acq_edit.text(),
            proc=widget._metadata_panel._proc_edit.text(),
        )
        collision = bids.check_bids_run_collision(
            Path(widget._metadata_panel._storage_edit.text().strip()),
            datatype=bids.FUSI_DATATYPE,
            subject=widget._metadata_panel._subject_edit.text().strip(),
            session=widget._metadata_panel._session_edit.text().strip(),
            task=widget._metadata_panel._task_edit.text().strip(),
            acq=widget._metadata_panel._acq_edit.text().strip(),
            run=widget._metadata_panel._run_spinbox.value(),
            proc=widget._metadata_panel._proc_edit.text().strip(),
        )
        if collision:
            return (
                False,
                "Path already exists for this entity set. Change the storage metadata.",
            )
    except ValueError as error:
        return False, str(error)
    return True, "Start or stop saving data to disk."


def rf_snapshot_available(widget: "EffusiveWidget") -> tuple[bool, str]:
    """Return whether an RF snapshot can be requested, with a tooltip reason.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the run, recording, and z-stack state.

    Returns
    -------
    tuple of bool and str
        Pair `(available, reason)` where `reason` is suitable for a tooltip.
    """
    if widget._run_button_state != "running":
        return False, "Start Effusive to take an RF snapshot."
    if widget._stack_panel._stack_active:
        return False, "RF snapshots are not available during a z-stack."
    if widget._save_active or widget._record_button.isChecked():
        return False, (
            "RF snapshots are disabled while recording, so they cannot disturb "
            "the acquisition."
        )
    return True, "Capture one RF acquisition and show it in the viewer."


def set_run_button_state(widget: "EffusiveWidget", state: str) -> None:
    """Update the run button label, style, and enabled state.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the run button.
    state : str
        One of `"ready"`, `"running"`, or `"stopping"`.
    """
    states = {
        "ready": ("run_btn_start", True),
        "running": ("run_btn_stop", True),
        "stopping": ("run_btn_busy", False),
    }
    object_name, enabled = states[state]
    was_ready = widget._run_button_state == "ready"
    widget._run_button_state = state
    ready = state == "ready"
    if was_ready != ready and hasattr(widget, "_sequence_panel"):
        widget._sequence_panel.set_preflight_active(ready)
    widget._run_button.setObjectName(object_name)
    if state == "ready":
        enabled = startup_ready(widget)[0]
    widget._run_button.setEnabled(enabled)
    _repolish(widget._run_button)
    refresh_control_locks(widget)


def set_pause_button_state(widget: "EffusiveWidget", paused: bool) -> None:
    """Update the pause button text and style without firing its signal.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the pause button.
    paused : bool
        Whether the acquisition is currently paused.
    """
    btn = widget._pause_button
    btn.blockSignals(True)
    btn.setChecked(paused)
    btn.blockSignals(False)
    is_dark = widget._is_dark()
    accent = ACCENT_DARK if is_dark else ACCENT_LIGHT
    disabled_fg = "#747486" if is_dark else "#8e8e9f"
    if not btn.isEnabled():
        btn.setObjectName("pause_btn_disabled")
        btn.setToolTip("Unavailable while the acquisition starts or a z-stack runs.")
        btn.setIcon(make_lucide_icon("pause", disabled_fg, size=18))
    elif paused:
        btn.setObjectName("pause_btn_paused")
        btn.setToolTip("Resume the acquisition.")
        btn.setIcon(make_lucide_icon("play", "#ffffff", size=18))
    else:
        btn.setObjectName("pause_btn_idle")
        btn.setToolTip("Pause the acquisition.")
        btn.setIcon(make_lucide_icon("pause", accent, size=18))
    _repolish(btn)


def set_crop_button_state(widget: "EffusiveWidget", applied: bool) -> None:
    """Update the crop action button text and style.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the crop action button.
    applied : bool
        Whether a crop ROI is currently applied.
    """
    btn = widget._processing_panel._crop_action_button
    btn.setText("Reset Crop" if applied else "Apply Crop")
    btn.setObjectName("crop_btn_reset" if applied else "crop_btn_apply")
    btn.setToolTip(
        "Reset the active crop and unlock the ROI layer."
        if applied
        else "Apply the current ROI crop and lock the ROI layer."
    )
    _repolish(btn)


def set_save_controls_enabled(widget: "EffusiveWidget", enabled: bool) -> None:
    """Enable or disable the save-options group box.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the save group box.
    enabled : bool
        Whether save-options controls should accept interaction.
    """
    widget._data_panel._save_group.setEnabled(enabled)


def set_save_checkbox_state(widget: "EffusiveWidget", checked: bool) -> None:
    """Set the record checkbox state without emitting its toggled signal.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the record button.
    checked : bool
        Desired checked state.
    """
    btn = widget._record_button
    btn.blockSignals(True)
    btn.setChecked(checked)
    btn.blockSignals(False)


def set_record_button_state(widget: "EffusiveWidget", recording: bool) -> None:
    """Update the record button text and style.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the record button.
    recording : bool
        Whether recording is currently active.
    """
    btn = widget._record_button
    is_dark = widget._is_dark()
    if not btn.isEnabled():
        btn.setObjectName("record_btn_disabled")
        disabled_fg = "#747486" if is_dark else "#8e8e9f"
        btn.setIcon(make_lucide_icon("record", disabled_fg, size=18))
    elif recording:
        # Red is reserved for stopping the recording.
        btn.setObjectName("record_btn_recording")
        btn.setIcon(make_lucide_icon("square", "#ffffff", size=18))
    else:
        btn.setObjectName("record_btn_idle")
        danger = "#f08b72" if is_dark else "#c84c3c"
        btn.setIcon(make_lucide_icon("record", danger, size=18))
    _repolish(btn)


def sync_save_controls(widget: "EffusiveWidget") -> None:
    """Synchronise the save button and group enabled states with runtime flags.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the save controls.
    """
    runtime_available = acquisition_live(widget)
    stack_locked = widget._stack_panel._stack_active
    paused = widget._pause_button.isChecked()
    manual_save_requested = widget._record_button.isChecked()
    record_ready, record_reason = bids_record_ready(widget)
    # The data choice is read at startup and at the start of each recording, so it
    # can be edited before Effusive runs. It is locked only while recording or
    # during a z-stack, and while the worker is stopping.
    set_save_controls_enabled(
        widget,
        widget._run_button_state != "stopping"
        and not manual_save_requested
        and not stack_locked,
    )
    widget._record_button.setEnabled(
        runtime_available
        and not stack_locked
        and not (manual_save_requested and paused)
        and (manual_save_requested or record_ready)
    )
    if widget._run_button_state == "running" and not runtime_available:
        widget._record_button.setToolTip("Unavailable while the acquisition starts.")
    elif not runtime_available:
        widget._record_button.setToolTip(
            "Start Effusive with the play button before recording to disk."
        )
    elif stack_locked:
        widget._record_button.setToolTip("Locked during active z-stack acquisition.")
    elif manual_save_requested and paused:
        widget._record_button.setToolTip(
            "Resume acquisition before stopping recording."
        )
    elif manual_save_requested:
        widget._record_button.setToolTip("Stop saving data to disk.")
    else:
        widget._record_button.setToolTip(record_reason)
    set_record_button_state(widget, manual_save_requested)


def set_lock_hint_state(label: QLabel, text: str, locked: bool) -> None:
    """Update a lock-hint label's text, visibility, and locked property.

    Parameters
    ----------
    label : QLabel
        Lock-hint label to update.
    text : str
        Hint text to set on the label.
    locked : bool
        Whether the hint should be shown (controls section is locked).
    """
    label.setText(text)
    label.setProperty("locked", locked)
    label.setVisible(locked)
    style = label.style()
    if style is not None:
        style.unpolish(label)
        style.polish(label)


def set_control_labels_locked(labels: list[QLabel], locked: bool) -> None:
    """Apply the `control_locked` style property to a list of labels.

    Parameters
    ----------
    labels : list[QLabel]
        Labels whose `control_locked` property should be updated.
    locked : bool
        Value to assign to the `control_locked` property.
    """
    for label in labels:
        label.setProperty("control_locked", locked)
        style = label.style()
        if style is not None:
            style.unpolish(label)
            style.polish(label)


def set_config_controls_locked(widget: "EffusiveWidget", locked: bool) -> None:
    """Lock or unlock startup-only config controls on the sequence panel.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the sequence panel.
    locked : bool
        Whether config controls should be locked (disabled).
    """
    if hasattr(widget, "_sequence_panel"):
        widget._sequence_panel.lock_for_run(locked)


def acquisition_live(widget: "EffusiveWidget") -> bool:
    """Say whether the acquisition runs and has shown its first frame.

    Recording, pausing and the motor wait for it: while VSX starts, MATLAB does not
    yet read their commands.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the run state and the frame counter.

    Returns
    -------
    bool
        True once the running acquisition has shown a frame, unless it measures
        the DMA link: that sequence is not for recording or moving the motor.
    """
    return (
        widget._run_button_state == "running"
        and widget._last_frame >= 1
        and widget._dma_measurement is None
    )


def set_runtime_controls_enabled(widget: "EffusiveWidget", enabled: bool) -> None:
    """Enable or disable runtime-only controls (pause button and stack).

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the runtime controls.
    enabled : bool
        Whether runtime controls should accept interaction.
    """
    if not enabled:
        set_pause_button_state(widget, False)
    widget._pause_button.setVisible(enabled)
    widget._pause_button.setEnabled(enabled and acquisition_live(widget))
    set_pause_button_state(widget, widget._pause_button.isChecked())
    stack_helpers.refresh_stack_controls(widget)


def refresh_runtime_status(widget: "EffusiveWidget") -> None:
    """Recompute and display the header status string from current runtime state.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the status label and runtime state flags.
    """
    if widget._run_button_state != "running":
        return
    if widget._last_frame < 1 and not widget._save_active:
        widget._set_viewer_status_overlay("cf_status_starting")
        return
    sp = widget._stack_panel
    if sp._stack_active:
        stack_status_overlays = {
            shared_memory.STACK_STATUS_INITIALIZING: "cf_status_stack_initializing",
            shared_memory.STACK_STATUS_MOVING_TO_SLICE: "cf_status_stack_moving",
            shared_memory.STACK_STATUS_SETTLING: "cf_status_stack_settling",
            shared_memory.STACK_STATUS_ACCUMULATING: "cf_status_stack_accumulating",
            shared_memory.STACK_STATUS_FINALIZING_SLICE: "cf_status_stack_finalizing",
            shared_memory.STACK_STATUS_COMPLETING: "cf_status_stack_completing",
            shared_memory.STACK_STATUS_ABORTING: "cf_status_stack_aborting",
            shared_memory.STACK_STATUS_ERROR: "cf_status_error",
        }
        widget._set_viewer_status_overlay(
            stack_status_overlays.get(sp._stack_status_code, "cf_status_zstack")
        )
        return
    if sp._stack_error:
        widget._set_viewer_status_overlay("cf_status_error")
        return
    pause_btn = widget._pause_button
    if pause_btn.isChecked():
        if sp._stack_preview_hold_display:
            widget._set_viewer_status_overlay("cf_status_zstack_preview")
        else:
            widget._set_viewer_status_overlay("cf_status_paused")
    elif widget._save_active:
        # The frames stay live until the first saved one is shown.
        first_saved_shown = (
            widget._saving_published and widget._count_restarts_after_frame is None
        )
        widget._set_viewer_status_overlay(
            "cf_status_recording"
            if first_saved_shown
            else "cf_status_recording_starting"
        )
    else:
        widget._set_viewer_status_overlay("cf_status_running")


def refresh_control_locks(widget: "EffusiveWidget") -> None:
    """Recompute all control enabled and locked states from current runtime flags.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns all runtime controls.
    """
    # Guard: called during panel construction before all panels exist.
    if not hasattr(widget, "_sequence_panel"):
        return

    sync_save_controls(widget)

    startup_enabled = widget._run_button_state == "ready"
    record_locked = widget._save_active or (
        widget._run_button_state == "running" and widget._record_button.isChecked()
    )
    record_locked_controls_enabled = (
        widget._run_button_state != "stopping"
        and not record_locked
        and not widget._stack_panel._stack_active
    )

    widget._system_panel.lock_for_run(not startup_enabled)
    widget._system_panel.set_debug_button_enabled(widget._run_button_state == "running")
    widget._metadata_panel.lock_session_fields(not startup_enabled)
    widget._sequence_panel.lock_for_run(not startup_enabled)
    widget._processing_panel.lock_for_recording(not record_locked_controls_enabled)
    widget._metadata_panel.lock_recording_fields(
        record_locked or widget._stack_panel._stack_active
    )

    run_ready, run_reason = startup_ready(widget)
    run_btn = widget._run_button
    is_dark = widget._is_dark()
    disabled_fg = "#747486" if is_dark else "#8e8e9f"
    if widget._run_button_state == "ready":
        widget._system_panel.set_metadata_gate_locked(not run_ready)
        run_btn.setEnabled(run_ready)
        run_btn.setToolTip(run_reason)
        run_btn.setObjectName("run_btn_start" if run_ready else "run_btn_disabled")
        # Icon must contrast against accent background; use accent_fg.
        icon_color = ("#1c1c27" if is_dark else "#ffffff") if run_ready else disabled_fg
        run_btn.setIcon(make_lucide_icon("play", icon_color, size=18))
    elif widget._run_button_state == "running":
        run_btn.setToolTip(
            "Shut down Effusive and the MATLAB worker. Stop the recording first."
            if widget._save_active or widget._record_button.isChecked()
            else "Shut down Effusive and the MATLAB worker."
        )
        run_btn.setObjectName("run_btn_stop")
        accent = ACCENT_DARK if is_dark else ACCENT_LIGHT
        run_btn.setIcon(make_lucide_icon("power", accent, size=18))
    else:
        run_btn.setToolTip("Waiting for MATLAB worker to stop.")
        run_btn.setObjectName("run_btn_busy")
        run_btn.setIcon(make_lucide_icon("power", disabled_fg, size=18))
    _repolish(run_btn)

    set_lock_hint_state(
        widget._sequence_panel._sequence_lock_hint,
        "Sequence parameters are locked while Effusive is running."
        if not startup_enabled
        else "Sequence parameters apply when Effusive starts.",
        not startup_enabled,
    )

    set_lock_hint_state(
        widget._system_panel._system_lock_hint,
        run_reason,
        widget._run_button_state == "ready" and not run_ready,
    )

    live_locked = not record_locked_controls_enabled
    set_lock_hint_state(
        widget._processing_panel._live_lock_hint,
        "Acquisition parameters are locked while z-stack is active."
        if widget._stack_panel._stack_active
        else "Acquisition parameters are locked while recording."
        if record_locked
        else "Acquisition parameters stay live until recording starts.",
        live_locked,
    )

    widget._processing_panel._crop_action_button.setEnabled(
        widget._run_button_state == "running"
        and not record_locked
        and not widget._stack_panel._stack_active
    )

    snapshot_available, snapshot_reason = rf_snapshot_available(widget)
    widget._processing_panel._snapshot_rf_button.setEnabled(snapshot_available)
    widget._processing_panel._snapshot_rf_button.setToolTip(snapshot_reason)

    widget._record_button.setVisible(widget._run_button_state == "running")

    pause_btn = widget._pause_button
    pause_running = widget._run_button_state == "running"
    pause_btn.setVisible(pause_running)
    pause_btn.setEnabled(
        acquisition_live(widget) and not widget._stack_panel._stack_active
    )
    set_pause_button_state(widget, pause_btn.isChecked())

    stack_helpers.refresh_stack_controls(widget)
    crop_helpers.refresh_crop_interaction_lock(widget)


def apply_runtime_flags(widget: "EffusiveWidget", runtime_flags: int) -> None:
    """Decode the runtime-flags bitmask and update the save state.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance that owns the runtime save and freeze state.
    runtime_flags : int
        Bitmask read from the `cf_meta` shared-memory segment.
    """
    save_active_raw = bool(runtime_flags & shared_memory.META_FLAG_SAVE_ACTIVE)
    save_active = save_active_raw
    pending_target = widget._pending_save_target
    if pending_target is not None:
        if save_active_raw == pending_target:
            widget._pending_save_target = None
            widget._pending_save_deadline_s = 0.0
        elif time.monotonic() < widget._pending_save_deadline_s:
            save_active = bool(pending_target)
        else:
            widget._pending_save_target = None
            widget._pending_save_deadline_s = 0.0

    freeze_active = bool(runtime_flags & shared_memory.META_FLAG_FREEZE_ACTIVE)
    save_button_checked = widget._record_button.isChecked()
    if (
        save_active == widget._save_active
        and freeze_active == widget._freeze_active
        and save_button_checked == save_active
    ):
        return

    recording_just_ended = (
        widget._save_active
        and not save_active
        and save_button_checked
        and not widget._stack_panel._stack_active
    )
    widget._save_active = save_active
    widget._freeze_active = freeze_active
    set_pause_button_state(widget, freeze_active)
    if recording_just_ended:
        widget._metadata_panel.advance_run_to_next_free()

    set_save_checkbox_state(widget, save_active)

    sync_save_controls(widget)
    refresh_runtime_status(widget)
    refresh_control_locks(widget)
