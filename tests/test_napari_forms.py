"""Regression tests for narrow-dock control forms."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from qtpy.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QFormLayout,
    QLabel,
    QMessageBox,
)

from effusive import budget, config
from effusive.napari import controls
from effusive.napari import stack as stack_helpers
from effusive.napari.panels import (
    MetadataPanel,
    ProcessingPanel,
    SequencePanel,
    StackPanel,
    SystemPanel,
)


class PanelFormTests(unittest.TestCase):
    """Keep the real control forms usable at narrow widths."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all form tests."""
        cls.app = QApplication.instance() or QApplication([])

    def test_all_control_forms_support_wrapping(self) -> None:
        """Cover every form, including those containing nested slider layouts."""
        for panel_type, expected_forms in (
            (SystemPanel, 2),
            (MetadataPanel, 2),
            (SequencePanel, 1),
            (ProcessingPanel, 3),
            (StackPanel, 1),
        ):
            with self.subTest(panel=panel_type.__name__):
                owner = MagicMock()
                owner._config = config.load_default_config()
                owner._worker_cfg = {}
                owner._sequence_panel._ensemble_slider.value.return_value = 300
                owner._run_button_state = "ready"
                owner._is_dark.return_value = False
                owner._metadata_panel._storage_edit.text.return_value = ""
                with (
                    patch.object(config, "save_config"),
                    patch.object(controls, "refresh_control_locks"),
                    patch.object(stack_helpers, "refresh_stack_controls"),
                ):
                    panel = panel_type(owner)
                try:
                    forms = panel.findChildren(QFormLayout)
                    self.assertEqual(len(forms), expected_forms)
                    for form in forms:
                        self.assertEqual(
                            form.rowWrapPolicy(), QFormLayout.RowWrapPolicy.WrapLongRows
                        )
                        self.assertEqual(
                            form.fieldGrowthPolicy(),
                            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow,
                        )
                finally:
                    panel.deleteLater()
                    self.app.processEvents()

    def test_voltage_stops_at_the_probe_limit(self) -> None:
        """The voltage controls stop at the selected probe's limit."""
        owner = MagicMock()
        owner._config = config.load_default_config()
        owner._worker_cfg = {"voltage": 20.0}
        owner._sequence_panel._probe_combo.currentText.return_value = "MiniProbe"
        owner._sequence_panel._ensemble_slider.value.return_value = 300
        with patch.object(config, "save_config"):
            panel = ProcessingPanel(owner)
        try:
            self.assertEqual(panel._voltage_spinbox.maximum(), 15.0)
            self.assertEqual(panel._voltage_spinbox.value(), 15.0)
            self.assertEqual(panel._voltage_slider.value(), 150)
            panel._on_probe_changed("L35-16vX")
            self.assertEqual(panel._voltage_slider.maximum(), 400)
            self.assertEqual(panel._voltage_slider.value(), 16)
            spins = panel.findChildren(QAbstractSpinBox)
            self.assertIn(panel._voltage_spinbox, spins)
            self.assertFalse(any(spin.keyboardTracking() for spin in spins))
        finally:
            panel.deleteLater()
            self.app.processEvents()

    def test_large_typed_voltage_rise_asks_first(self) -> None:
        """A typed rise of more than 2 V is applied only once confirmed."""
        owner = MagicMock()
        owner._config = config.load_default_config()
        owner._worker_cfg = {"voltage": 1.6}
        owner._sequence_panel._probe_combo.currentText.return_value = "L22-14v"
        owner._sequence_panel._ensemble_slider.value.return_value = 300
        with patch.object(config, "save_config"):
            panel = ProcessingPanel(owner)
        try:
            box = QMessageBox.StandardButton
            with patch.object(QMessageBox, "warning", return_value=box.Cancel) as ask:
                panel._voltage_spinbox.setValue(16.0)
            ask.assert_called_once()
            self.assertEqual(panel._voltage_slider.value(), 16)
            self.assertEqual(panel._voltage_spinbox.value(), 1.6)
            with patch.object(QMessageBox, "warning", return_value=box.Ok):
                panel._voltage_spinbox.setValue(16.0)
            self.assertEqual(panel._voltage_slider.value(), 160)
            with patch.object(QMessageBox, "warning") as ask:
                panel._voltage_spinbox.setValue(17.5)
            ask.assert_not_called()
        finally:
            panel.deleteLater()
            self.app.processEvents()

    def test_every_probe_has_a_voltage_limit(self) -> None:
        """Adding a probe without its voltage limit fails here."""
        for name in config.load_default_config().probe_names:
            self.assertIn(name, budget.MAX_HIGH_VOLTAGE_V)

    def test_storage_folder_refreshes_run_gate(self) -> None:
        """Editing the storage folder re-evaluates whether Run can be enabled."""
        owner = MagicMock()
        owner._config = config.load_default_config()
        owner._worker_cfg = {}
        owner._run_button_state = "ready"
        owner._is_dark.return_value = False
        owner._metadata_panel._storage_edit.text.return_value = ""
        with (
            patch.object(config, "save_config"),
            patch.object(controls, "refresh_control_locks") as refresh,
            patch.object(stack_helpers, "refresh_stack_controls"),
        ):
            panel = MetadataPanel(owner)
            refresh.reset_mock()
            try:
                panel._storage_edit.setText("/data/effusive")
                refresh.assert_called_with(owner)
            finally:
                panel.deleteLater()
                self.app.processEvents()

    def test_row_wraps_only_when_narrow(self) -> None:
        """Move a label above its field, then restore the wide arrangement."""
        owner = MagicMock()
        owner._config = config.load_default_config()
        owner._worker_cfg = {}
        owner._is_dark.return_value = False
        owner._metadata_panel._storage_edit.text.return_value = ""
        with patch.object(config, "save_config"):
            panel = SystemPanel(owner)
        try:
            label = next(
                label
                for label in panel.findChildren(QLabel)
                if label.text() == "Acquisition:"
            )
            field = panel._simulate_checkbox
            panel.resize(190, 400)
            panel.show()
            self.app.processEvents()
            self.assertGreater(field.geometry().top(), label.geometry().bottom())
            panel.resize(600, 400)
            self.app.processEvents()
            self.assertGreater(field.geometry().left(), label.geometry().right())
            self.assertLess(field.geometry().top(), label.geometry().bottom())
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
