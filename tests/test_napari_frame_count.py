"""Tests for the frame count shown on the image during a recording."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import numpy as np

from effusive import budget, cli, config, endurance, shared_memory
from effusive.napari import runtime

SAVING = shared_memory.META_FLAG_SAVE_ACTIVE


def test_recording_counts_from_its_first_saved_frame() -> None:
    """Frame 1 is the first saved frame, and the last saved one ends the count.

    Until the first saved frame is shown, the status says the recording starts.
    """
    with (
        TemporaryDirectory() as tmp,
        patch.object(config, "USER_CONFIG_DIR", Path(tmp)),
        patch.object(config, "USER_CONFIG_PATH", Path(tmp) / "current_config.toml"),
        patch.object(
            budget, "query_system_resources", return_value=budget.SystemResources()
        ),
        patch.object(endurance.platformdirs, "user_cache_dir", return_value=tmp),
        patch.object(runtime.worker_module, "poll_stop", return_value=False),
        patch.object(runtime, "handle_worker_exit", return_value=False),
        patch.object(runtime, "check_rf_snapshot"),
    ):
        viewer = cli.napari.Viewer(show=False)
        try:
            widget = cli.make_main_widget(viewer)
            widget.deleteLater()
            meta = {"frame": 0, "flags": 0}
            reader = MagicMock()
            reader.read_meta.side_effect = lambda: (
                meta["frame"],
                8,
                8,
                0.0,
                1.0,
                -1.0,
                1.0,
                meta["flags"],
                0.0,
            )
            reader.read_bmode.return_value = np.zeros((8, 8), np.float32)
            reader.read_pdi.return_value = np.zeros((8, 8), np.float32)
            widget._shared_memory_reader = reader
            widget._run_button_state = "running"
            shown: list[str] = []
            widget._set_viewer_info_overlay = lambda text, color=None: shown.append(
                text
            )

            status: list[str] = []
            widget._set_viewer_status_overlay = status.append

            def label(frame: int, flags: int) -> str:
                meta.update(frame=frame, flags=flags)
                runtime.handle_timer_tick(widget)
                return f"{status[-1]}: {shown[-1]}"

            assert label(3, 0) == "cf_status_running: Frame 3"
            # Record pressed: the viewer shows it at once, before MATLAB saves.
            widget._pending_save_target = True
            widget._pending_save_deadline_s = float("inf")
            assert label(4, 0) == "cf_status_recording_starting: Frame 4"
            # MATLAB raises the flag with the last frame processed unsaved.
            assert label(5, SAVING) == "cf_status_recording_starting: Frame 5"
            assert label(6, SAVING) == "cf_status_recording: Frame 1"
            assert label(7, SAVING) == "cf_status_recording: Frame 2"
            # And drops it with the last saved frame.
            widget._pending_save_target = False  # Stop pressed.
            assert label(8, 0) == "cf_status_running: Frame 3"
            assert label(9, 0) == "cf_status_running: Frame 1"
        finally:
            viewer.close()
