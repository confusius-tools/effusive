"""Tests for the SVD noise (lower) threshold control and its command."""

from __future__ import annotations

import struct
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from qtpy.QtWidgets import QAbstractSpinBox, QApplication, QSlider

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
        buffer = self._packed(
            stack_req_id=9, svd_lower_threshold=25, svd_lower_req_id=7
        )
        self.assertEqual(struct.unpack_from("<I", buffer, 112)[0], 9)
        self.assertEqual(struct.unpack_from("<h", buffer, 116)[0], 25)
        self.assertEqual(struct.unpack_from("<I", buffer, 120)[0], 7)

    def test_the_tissue_threshold_keeps_its_offset(self) -> None:
        """The tissue cutoff carries an integer count at the same offset."""
        buffer = self._packed(svd_threshold=120, svd_req_id=3)
        self.assertEqual(struct.unpack_from("<h", buffer, 4)[0], 120)
        self.assertEqual(struct.unpack_from("<I", buffer, 88)[0], 3)

    def test_the_acknowledgement_is_the_tenth_field(self) -> None:
        """MATLAB writes the noise threshold acknowledgement at field 10, one-based."""
        self.assertEqual(shared_memory.ACK_FIELDS[9], "svd_lower_ack_id")
        self.assertEqual(shared_memory.ACK_SIZE, 40)


class ConfigTests(unittest.TestCase):
    """Old percentages must not be read as component counts."""

    def test_legacy_preferences_only_reset_svd(self) -> None:
        """Load a percentage config without losing its unrelated settings."""
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "current_config.toml"
            with patch.multiple(
                config, USER_CONFIG_DIR=path.parent, USER_CONFIG_PATH=path
            ):
                config.save_config(config.load_default_config())
                text = path.read_text().replace(
                    "svd_tissue_components = 120", "svd_threshold_percent = 50"
                )
                text = text.replace(
                    "svd_noise_components = 0", "svd_lower_threshold_percent = 10"
                )
                text = text.replace(
                    "tx_aperture_percent = 100", "tx_aperture_percent = 75"
                )
                path.write_text(text)
                loaded = config.load_config()
                self.assertEqual(loaded.acquisition.tx_aperture_percent, 75)
                self.assertEqual(loaded.acquisition.svd_tissue_components, 120)
                self.assertEqual(loaded.acquisition.svd_noise_components, 0)
                config.save_config(loaded)
                self.assertNotIn(
                    "svd_threshold_percent",
                    tomllib.loads(path.read_text())["acquisition"],
                )


class ProcessingPanelTests(unittest.TestCase):
    """The noise threshold control sends its value and stays within the tissue one."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def _panel(
        self, worker_cfg: dict | None = None
    ) -> tuple[MagicMock, ProcessingPanel]:
        owner = MagicMock()
        owner._config = config.load_default_config()
        owner._worker_cfg = worker_cfg or {}
        ensemble = owner._sequence_panel._ensemble_slider = QSlider()
        ensemble.setRange(10, 1000)
        ensemble.setValue(owner._worker_cfg.get("nRepeats", 300))
        owner._run_button_state = "ready"
        owner._is_dark.return_value = False
        owner._metadata_panel._storage_edit.text.return_value = ""
        owner.next_command_request_id.side_effect = lambda group: {
            "svd": 1,
            "svd_lower": 2,
        }[group]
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
        self.assertEqual(panel._svd_range.value(), (120, 300))
        self.assertEqual(panel._svd_first.value(), 121)
        self.assertEqual(panel._svd_last.value(), 300)

    def test_rank_fields_leave_space_for_the_slider(self) -> None:
        """Keep both exact-entry fields compact without step buttons."""
        _, panel = self._panel({"nRepeats": 1000})
        for field in (panel._svd_first, panel._svd_last):
            self.assertEqual(field.buttonSymbols(), QAbstractSpinBox.ButtonSymbols.NoButtons)
            self.assertLessEqual(field.maximumWidth(), 56)
        self.assertEqual(panel._svd_last.value(), 1000)

    def test_moving_it_sends_the_value_and_keeps_the_config(self) -> None:
        """The command carries the count and a new request id."""
        owner, panel = self._panel()
        owner.write_shared_memory_command.reset_mock()
        panel._svd_range.setValue((120, 285))
        owner.write_shared_memory_command.assert_called_once_with(
            svd_lower_threshold=15, svd_lower_req_id=2
        )
        self.assertEqual(panel._svd_last.value(), 285)
        self.assertEqual(owner._config.acquisition.svd_noise_components, 15)

    def test_the_spin_box_drives_the_slider(self) -> None:
        """Typing a value moves the slider and sends it once."""
        owner, panel = self._panel()
        owner.write_shared_memory_command.reset_mock()
        panel._svd_last.setValue(280)
        self.assertEqual(panel._svd_range.value(), (120, 280))
        self.assertEqual(owner.write_shared_memory_command.call_count, 1)

    def test_a_single_retained_rank_keeps_the_handles_ordered(self) -> None:
        """Both handles and typed ranks stop before cutting the last component."""
        _, panel = self._panel()
        panel._svd_range.setSliderPosition(0, index=1)
        self.assertEqual(panel._svd_range.value(), (120, 121))
        panel._svd_first.setValue(300)
        self.assertEqual(panel._svd_first.value(), 121)
        self.assertEqual(panel._svd_last.value(), 121)
        self.assertEqual(panel.svd_cutoffs, (120, 179))

    def test_editing_both_ends_writes_both_cutoffs_together(self) -> None:
        """MATLAB receives a single coherent pair of thresholds."""
        owner, panel = self._panel()
        panel._svd_range.setValue((50, 250))
        owner.write_shared_memory_command.assert_called_once_with(
            svd_threshold=50, svd_req_id=1, svd_lower_threshold=50, svd_lower_req_id=2
        )

    def test_a_saved_pair_that_does_not_fit_is_fixed_quietly_at_startup(self) -> None:
        """The panel is built before the widget can take commands, so it sends none."""
        owner, panel = self._panel(
            {"svdTissueComponents": 280, "svdNoiseComponents": 40}
        )
        self.assertEqual(panel.svd_cutoffs, (280, 19))
        self.assertEqual(panel._svd_last.value(), 281)
        owner.write_shared_memory_command.assert_not_called()

    def test_ensemble_changes_preserve_counts_until_they_no_longer_fit(self) -> None:
        """Increasing the size keeps rejection counts, and shrinking clamps them."""
        owner, panel = self._panel({"svdNoiseComponents": 50})
        ensemble = owner._sequence_panel._ensemble_slider
        ensemble.setValue(500)
        self.assertEqual(panel._svd_first.value(), 121)
        self.assertEqual(panel._svd_last.value(), 450)
        owner.write_shared_memory_command.assert_not_called()
        ensemble.setValue(150)
        self.assertEqual(panel.svd_cutoffs, (120, 29))
        ensemble.setValue(80)
        self.assertEqual(panel.svd_cutoffs, (79, 0))
        self.assertEqual(panel._svd_range.value(), (79, 80))

    def test_it_locks_with_the_other_record_controls(self) -> None:
        """The range and both rank fields lock while recording."""
        _, panel = self._panel()
        self.assertIn(panel._svd_range, panel._record_locked_widgets)
        self.assertIn(panel._svd_first, panel._record_locked_widgets)
        self.assertIn(panel._svd_last, panel._record_locked_widgets)


if __name__ == "__main__":
    unittest.main()
