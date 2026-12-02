"""Tests for the SVD noise (lower) threshold control and its command."""

from __future__ import annotations

import struct
import unittest
from unittest.mock import MagicMock, patch

from qtpy.QtWidgets import QApplication

from effusive import config, shared_memory
from effusive.napari import controls
from effusive.napari import stack as stack_helpers
from effusive.napari.panels import ProcessingPanel


class CommandLayoutTests(unittest.TestCase):
    """MATLAB reads the new fields at fixed byte offsets."""

    def _packed(self, **values: int) -> bytearray:
        buffer = bytearray(shared_memory.CMD_SIZE)
        current = list(struct.unpack_from(shared_memory.CMD_FORMAT, buffer, 0))
        for name, value in values.items():
            current[shared_memory.CMD_FIELD_INDEX[name]] = value
        struct.pack_into(shared_memory.CMD_FORMAT, buffer, 0, *current)
        return buffer

    def test_the_new_fields_follow_the_old_layout(self) -> None:
        """The first 116 bytes keep their offsets, so MATLAB's indexing still holds."""
        self.assertEqual(shared_memory.CMD_SIZE, 124)
        buffer = self._packed(stack_req_id=9, svd_lower_threshold=25, svd_lower_req_id=7)
        self.assertEqual(struct.unpack_from("<I", buffer, 112)[0], 9)
        self.assertEqual(struct.unpack_from("<h", buffer, 116)[0], 25)
        self.assertEqual(struct.unpack_from("<I", buffer, 120)[0], 7)

    def test_the_tissue_threshold_keeps_its_offset(self) -> None:
        """The tissue threshold is still the int16 at byte 4, in percent."""
        buffer = self._packed(svd_threshold=40, svd_req_id=3)
        self.assertEqual(struct.unpack_from("<h", buffer, 4)[0], 40)
        self.assertEqual(struct.unpack_from("<I", buffer, 88)[0], 3)

    def test_the_acknowledgement_is_the_tenth_field(self) -> None:
        """MATLAB writes the noise threshold acknowledgement at field 10, one-based."""
        self.assertEqual(shared_memory.ACK_FIELDS[9], "svd_lower_ack_id")
        self.assertEqual(shared_memory.ACK_SIZE, 40)


class ConfigTests(unittest.TestCase):
    """The noise threshold is a saved setting that old configs do without."""

    def test_it_defaults_to_no_noise_rejection(self) -> None:
        """Zero rejects nothing, which is how the filter behaved before."""
        acquisition = config.load_default_config().acquisition
        self.assertEqual(acquisition.svd_lower_threshold_percent, 0)

    def test_a_config_written_before_the_setting_still_builds(self) -> None:
        """The field has a default, so a missing key is not an error."""
        acquisition = config.AcquisitionConfig(
            voltage_v=1.6,
            tx_aperture_percent=100,
            rx_aperture_percent=100,
            svd_threshold_percent=40,
        )
        self.assertEqual(acquisition.svd_lower_threshold_percent, 0)


class ProcessingPanelTests(unittest.TestCase):
    """The noise threshold control sends its value and stays within the tissue one."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def _panel(self, worker_cfg: dict | None = None) -> tuple[MagicMock, ProcessingPanel]:
        owner = MagicMock()
        owner._config = config.load_default_config()
        owner._worker_cfg = worker_cfg or {}
        owner._run_button_state = "ready"
        owner._is_dark.return_value = False
        owner.next_command_request_id.side_effect = lambda group: {"svd": 1, "svd_lower": 2}[
            group
        ]
        with (
            patch.object(config, "save_config"),
            patch.object(controls, "refresh_control_locks"),
            patch.object(stack_helpers, "refresh_stack_controls"),
        ):
            panel = ProcessingPanel(owner)
        owner._processing_panel = panel
        self.addCleanup(self._release, panel)
        return owner, panel

    def _release(self, panel: ProcessingPanel) -> None:
        panel.deleteLater()
        self.app.processEvents()

    def test_it_starts_at_the_configured_value(self) -> None:
        """The default is no noise rejection."""
        _, panel = self._panel()
        self.assertEqual(panel._svd_lower_slider.value(), 0)
        self.assertEqual(panel._svd_lower_spinbox.value(), 0)

    def test_moving_it_sends_the_value_and_keeps_the_config(self) -> None:
        """The command carries the percent and a new request id."""
        owner, panel = self._panel()
        owner.write_shared_memory_command.reset_mock()
        panel._svd_lower_slider.setValue(15)
        owner.write_shared_memory_command.assert_called_once_with(
            svd_lower_threshold=15, svd_lower_req_id=2
        )
        self.assertEqual(panel._svd_lower_spinbox.value(), 15)
        self.assertEqual(owner._config.acquisition.svd_lower_threshold_percent, 15)

    def test_the_spin_box_drives_the_slider(self) -> None:
        """Typing a value moves the slider and sends it once."""
        owner, panel = self._panel()
        owner.write_shared_memory_command.reset_mock()
        panel._svd_lower_spinbox.setValue(20)
        self.assertEqual(panel._svd_lower_slider.value(), 20)
        self.assertEqual(owner.write_shared_memory_command.call_count, 1)

    def test_it_cannot_exceed_what_the_tissue_threshold_leaves(self) -> None:
        """At a tissue threshold of 40%, the noise threshold stops at 60%."""
        _, panel = self._panel()
        self.assertEqual(panel._svd_lower_slider.maximum(), 60)
        self.assertEqual(panel._svd_lower_spinbox.maximum(), 60)

    def test_raising_the_tissue_threshold_lowers_the_noise_threshold_with_it(self) -> None:
        """The clamped value is sent like any other change."""
        owner, panel = self._panel()
        panel._svd_lower_slider.setValue(50)
        owner.write_shared_memory_command.reset_mock()
        panel._svd_slider.setValue(70)
        self.assertEqual(panel._svd_lower_slider.maximum(), 30)
        self.assertEqual(panel._svd_lower_slider.value(), 30)
        sent = [
            call.kwargs["svd_lower_threshold"]
            for call in owner.write_shared_memory_command.call_args_list
            if "svd_lower_threshold" in call.kwargs
        ]
        self.assertEqual(sent, [30])

    def test_lowering_the_tissue_threshold_gives_room_back_without_a_command(self) -> None:
        """A larger limit changes nothing that was set."""
        owner, panel = self._panel()
        panel._svd_lower_slider.setValue(30)
        owner.write_shared_memory_command.reset_mock()
        panel._svd_slider.setValue(10)
        self.assertEqual(panel._svd_lower_slider.maximum(), 90)
        self.assertEqual(panel._svd_lower_slider.value(), 30)
        sent = [
            call
            for call in owner.write_shared_memory_command.call_args_list
            if "svd_lower_threshold" in call.kwargs
        ]
        self.assertEqual(sent, [])

    def test_a_saved_pair_that_does_not_fit_is_fixed_quietly_at_startup(self) -> None:
        """The panel is built before the widget can take commands, so it sends none."""
        owner, panel = self._panel({"svdThreshold": 80, "svdLowerThreshold": 40})
        self.assertEqual(panel._svd_lower_slider.value(), 20)
        self.assertEqual(panel._svd_lower_spinbox.value(), 20)
        owner.write_shared_memory_command.assert_not_called()

    def test_it_locks_with_the_other_record_controls(self) -> None:
        """Both controls are among the widgets locked while recording."""
        _, panel = self._panel()
        self.assertIn(panel._svd_lower_slider, panel._record_locked_widgets)
        self.assertIn(panel._svd_lower_spinbox, panel._record_locked_widgets)


if __name__ == "__main__":
    unittest.main()
