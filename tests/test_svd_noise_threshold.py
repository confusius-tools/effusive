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
        self.assertEqual(shared_memory.CMD_SIZE, 128)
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
        """Load a config with component counts without losing its other settings."""
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "current_config.toml"
            with patch.multiple(
                config, USER_CONFIG_DIR=path.parent, USER_CONFIG_PATH=path
            ):
                config.save_config(config.load_default_config())
                text = path.read_text().replace(
                    "svd_tissue_percent = 20.0", "svd_tissue_components = 120"
                )
                text = text.replace(
                    "svd_noise_percent = 0.0", "svd_noise_components = 10"
                )
                text = text.replace(
                    "tx_aperture_percent = 100", "tx_aperture_percent = 75"
                )
                path.write_text(text)
                loaded = config.load_config()
                self.assertEqual(loaded.acquisition.tx_aperture_percent, 75)
                self.assertEqual(loaded.acquisition.svd_tissue_percent, 20.0)
                self.assertEqual(loaded.acquisition.svd_noise_percent, 0.0)
                config.save_config(loaded)
                self.assertNotIn(
                    "svd_tissue_components",
                    tomllib.loads(path.read_text())["acquisition"],
                )


class ProcessingPanelTests(unittest.TestCase):
    """The noise threshold control sends its value and stays within the tissue one."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def _panel(
        self, n_repeats: int = 300, **acquisition: float
    ) -> tuple[MagicMock, ProcessingPanel]:
        owner = MagicMock()
        owner._config = config.load_default_config()
        for name, value in acquisition.items():
            setattr(owner._config.acquisition, name, value)
        owner._worker_cfg = {}
        ensemble = owner._sequence_panel._ensemble_slider = QSlider()
        ensemble.setRange(10, 1000)
        ensemble.setValue(n_repeats)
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

    def test_it_starts_at_the_configured_share(self) -> None:
        """The default drops the strongest 20% and no noise."""
        _, panel = self._panel()
        self.assertEqual(panel._svd_range.value(), (200, 1000))
        self.assertEqual(panel._svd_first.value(), 20.0)
        self.assertEqual(panel._svd_last.value(), 100.0)
        self.assertEqual(panel.svd_cutoffs, (60, 0))

    def test_percent_fields_leave_space_for_the_slider(self) -> None:
        """Keep both exact-entry fields compact without step buttons."""
        _, panel = self._panel(1000)
        for field in (panel._svd_first, panel._svd_last):
            self.assertEqual(field.buttonSymbols(), QAbstractSpinBox.ButtonSymbols.NoButtons)
            self.assertLessEqual(field.maximumWidth(), 56)
        self.assertEqual(panel._svd_last.value(), 100.0)

    def test_moving_it_sends_the_count_and_keeps_the_share(self) -> None:
        """The command carries the count; the config keeps the percentage."""
        owner, panel = self._panel()
        owner.write_shared_memory_command.reset_mock()
        panel._svd_range.setValue((200, 950))
        owner.write_shared_memory_command.assert_called_once_with(
            svd_lower_threshold=15, svd_lower_req_id=2
        )
        self.assertEqual(panel._svd_last.value(), 95.0)
        self.assertEqual(owner._config.acquisition.svd_noise_percent, 5.0)

    def test_the_spin_box_drives_the_slider(self) -> None:
        """Typing a value moves the slider and sends it once."""
        owner, panel = self._panel()
        owner.write_shared_memory_command.reset_mock()
        panel._svd_last.setValue(90.0)
        self.assertEqual(panel._svd_range.value(), (200, 900))
        self.assertEqual(owner.write_shared_memory_command.call_count, 1)

    def test_one_component_is_always_kept(self) -> None:
        """Both handles and typed values stop before cutting the last component."""
        _, panel = self._panel()
        panel._svd_range.setSliderPosition(0, index=1)
        self.assertEqual(sum(panel.svd_cutoffs), 299)
        panel._svd_first.setValue(100.0)
        self.assertEqual(sum(panel.svd_cutoffs), 299)
        self.assertGreaterEqual(panel.svd_percents[1], 0.0)

    def test_editing_both_ends_writes_both_cutoffs_together(self) -> None:
        """MATLAB receives a single coherent pair of thresholds."""
        owner, panel = self._panel()
        panel._svd_range.setValue((100, 900))
        owner.write_shared_memory_command.assert_called_once_with(
            svd_threshold=30, svd_req_id=1, svd_lower_threshold=30, svd_lower_req_id=2
        )

    def test_a_saved_pair_that_does_not_fit_is_fixed_quietly_at_startup(self) -> None:
        """The panel is built before the widget can take commands, so it sends none."""
        owner, panel = self._panel(svd_tissue_percent=90.0, svd_noise_percent=20.0)
        self.assertEqual(panel.svd_percents, (90.0, 9.7))
        self.assertEqual(panel.svd_cutoffs, (270, 29))
        owner.write_shared_memory_command.assert_not_called()

    def test_the_shares_follow_the_ensemble_size(self) -> None:
        """Changing the size keeps the percentages and scales the counts quietly."""
        owner, panel = self._panel(svd_noise_percent=10.0)
        ensemble = owner._sequence_panel._ensemble_slider
        ensemble.setValue(500)
        self.assertEqual(panel.svd_cutoffs, (100, 50))
        self.assertEqual(panel._svd_first.value(), 20.0)
        self.assertEqual(panel._svd_last.value(), 90.0)
        ensemble.setValue(150)
        self.assertEqual(panel.svd_cutoffs, (30, 15))
        owner.write_shared_memory_command.assert_not_called()

    def test_it_locks_with_the_other_record_controls(self) -> None:
        """The range and both rank fields lock while recording."""
        _, panel = self._panel()
        self.assertIn(panel._svd_range, panel._record_locked_widgets)
        self.assertIn(panel._svd_first, panel._record_locked_widgets)
        self.assertIn(panel._svd_last, panel._record_locked_widgets)


if __name__ == "__main__":
    unittest.main()
