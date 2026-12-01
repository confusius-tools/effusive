"""Tests for the read-only MATLAB installation shown in the System panel."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from qtpy.QtWidgets import QApplication, QPushButton

from effusive.config import load_default_config
from effusive.napari.panels.system import SystemPanel


class SystemPanelTests(unittest.TestCase):
    """Display Engine metadata without offering a separate MATLAB selector."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep one application alive for the panel tests."""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """Provide panel state without creating a viewer or starting MATLAB."""
        self.widget = Mock()
        self.widget._config = load_default_config()
        self.widget._is_dark.return_value = False
        self.widget._run_button_state = "ready"

    def test_matlab_path_is_read_only_and_has_no_browse_button(self) -> None:
        """Keep the detected path copyable and explain its installation origin."""
        root = Path("/recorded/MATLAB/R2024a")
        with patch("effusive.napari.panels.system.get_matlab_root", return_value=root):
            panel = SystemPanel(self.widget)
        self.addCleanup(panel.deleteLater)
        display = panel._matlab_root_display
        self.assertEqual(display.text(), str(root))
        self.assertTrue(display.isReadOnly())
        self.assertIn("installed MATLAB Engine", display.toolTip())
        browse_buttons = [
            button
            for button in panel.findChildren(QPushButton)
            if button.text() == "Browse"
        ]
        self.assertEqual(len(browse_buttons), 2)
        for locked in (True, False):
            panel.lock_for_run(locked)
            panel.set_metadata_gate_locked(locked)
            self.assertTrue(display.isEnabled())
            self.assertTrue(display.isReadOnly())
        panel.refresh_on_theme_change()

    def test_invalid_matlab_location_explains_how_to_repair_engine(self) -> None:
        """Recommend reinstalling Engine for missing roots and MATLAB binaries."""
        with tempfile.TemporaryDirectory() as directory:
            for root in (Path(directory) / "missing", Path(directory)):
                with (
                    self.subTest(root=root),
                    patch(
                        "effusive.napari.panels.system.get_matlab_root",
                        return_value=root,
                    ),
                ):
                    panel = SystemPanel(self.widget)
                    self.addCleanup(panel.deleteLater)
                    self.assertIn(
                        "Reinstall MATLAB Engine for Python from the current MATLAB installation.",
                        panel._matlab_root_status_icon.toolTip(),
                    )

    def test_missing_engine_does_not_prevent_panel_creation(self) -> None:
        """Show discovery errors in the tooltip instead of crashing the viewer."""
        with patch(
            "effusive.napari.panels.system.get_matlab_root",
            side_effect=RuntimeError("MATLAB Engine for Python is not installed."),
        ):
            panel = SystemPanel(self.widget)
        self.addCleanup(panel.deleteLater)
        self.assertEqual(panel._matlab_root_display.text(), "")
        self.assertTrue(panel._matlab_root_display.isReadOnly())
        self.assertIn("not installed", panel._matlab_root_display.toolTip())


if __name__ == "__main__":
    unittest.main()
