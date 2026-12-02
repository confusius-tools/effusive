"""Tests for the frame-rate controls, which work on whole-microsecond periods."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from qtpy.QtWidgets import QApplication

from effusive import config
from effusive.napari import controls
from effusive.napari import stack as stack_helpers
from effusive.napari.components import TxrxRateSpinBox
from effusive.napari.panels import SequencePanel


def _type_rate(spinbox: TxrxRateSpinBox, text: str) -> None:
    """Enter `text` the way a user does: type, then finish editing."""
    spinbox.lineEdit().setText(text)
    spinbox.interpretText()
    spinbox.editingFinished.emit()


class TxrxRateSpinBoxTests(unittest.TestCase):
    """The spin box shows the rate of a period and only takes realizable rates."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """Build a spin box at 67 us and record what it announces."""
        self.spinbox = TxrxRateSpinBox(67)
        self.announced: list[int] = []
        self.spinbox.period_changed.connect(self.announced.append)

    def tearDown(self) -> None:
        """Release the spin box."""
        self.spinbox.deleteLater()
        self.app.processEvents()

    def test_it_shows_the_realized_rate(self) -> None:
        """A period of 67 us is 14,925.4 Hz."""
        self.assertAlmostEqual(self.spinbox.value(), 14925.4, places=1)
        self.assertEqual(self.spinbox.period_us(), 67)

    def test_an_arrow_step_moves_the_period_by_one_microsecond(self) -> None:
        """Up is faster, so it shortens the period."""
        self.spinbox.stepBy(1)
        self.assertEqual(self.spinbox.period_us(), 66)
        self.spinbox.stepBy(-2)
        self.assertEqual(self.spinbox.period_us(), 68)
        self.assertEqual(self.announced, [66, 68])

    def test_a_typed_rate_snaps_to_a_longer_period(self) -> None:
        """15,000 Hz is 66.67 us, which rounds up to 67 us."""
        self.spinbox.stepBy(-3)  # 70 us, so typing 15,000 Hz changes the period.
        self.announced.clear()
        _type_rate(self.spinbox, "15000")
        self.assertEqual(self.spinbox.period_us(), 67)
        self.assertAlmostEqual(self.spinbox.value(), 14925.4, places=1)
        self.assertEqual(self.announced, [67])
        self.assertIn(
            "15,000.0 Hz → 14,925.4 Hz (67 µs)", self.spinbox.toolTip()
        )

    def test_the_tooltip_always_explains_the_rounding(self) -> None:
        """The explanation is there before anything was typed."""
        self.assertIn("whole microseconds", self.spinbox.toolTip())
        self.assertNotIn("→", self.spinbox.toolTip())

    def test_typing_the_shown_rate_back_changes_nothing(self) -> None:
        """A rounded rate must not drift the period when typed again."""
        _type_rate(self.spinbox, "14925.4")
        self.assertEqual(self.spinbox.period_us(), 67)
        self.assertEqual(self.announced, [])
        self.assertNotIn("→", self.spinbox.toolTip())

    def test_a_snap_note_is_dropped_when_the_rate_changes_again(self) -> None:
        """The note describes a typed value, so a later step clears it."""
        _type_rate(self.spinbox, "12000")
        self.assertIn("→", self.spinbox.toolTip())
        self.spinbox.stepBy(1)
        self.assertNotIn("→", self.spinbox.toolTip())

    def test_setting_the_period_from_code_does_not_announce(self) -> None:
        """Programmatic changes stay silent, so the slider cannot loop."""
        self.spinbox.set_period_us(100)
        self.assertEqual(self.spinbox.period_us(), 100)
        self.assertAlmostEqual(self.spinbox.value(), 10000.0, places=1)
        self.assertEqual(self.announced, [])

    def test_setting_the_period_it_already_has_keeps_the_note(self) -> None:
        """The slider echoes a snapped period back and must not erase its note."""
        _type_rate(self.spinbox, "12000")
        self.spinbox.set_period_us(self.spinbox.period_us())
        self.assertIn("→", self.spinbox.toolTip())

    def test_periods_are_kept_inside_the_limits(self) -> None:
        """Raising the minimum period slows a rate that became too fast."""
        self.spinbox.set_period_us(20)
        self.assertEqual(self.spinbox.period_us(), 20)
        self.spinbox.set_period_limits(65, 1000)
        self.assertEqual(self.spinbox.period_us(), 65)
        _type_rate(self.spinbox, "50000")
        self.assertEqual(self.spinbox.period_us(), 65)


class SequencePanelFrameRateTests(unittest.TestCase):
    """The slider and the spin box stay in step, and the config keeps the rate."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """Build the real sequence panel on a mock widget."""
        self.owner = MagicMock()
        self.owner._config = config.load_default_config()
        self.owner._worker_cfg = {}
        self.owner._run_button_state = "ready"
        self.owner._is_dark.return_value = False
        with (
            patch.object(config, "save_config"),
            patch.object(controls, "refresh_control_locks"),
            patch.object(stack_helpers, "refresh_stack_controls"),
        ):
            self.panel = SequencePanel(self.owner)
        self.owner._sequence_panel = self.panel

    def tearDown(self) -> None:
        """Release the panel."""
        self.panel.deleteLater()
        self.app.processEvents()

    def test_the_default_rate_is_quantized(self) -> None:
        """The default of 15 kHz starts as the 67 us period that realizes it."""
        self.assertEqual(self.panel._fps_slider.value(), 67)
        self.assertEqual(self.panel._fps_spinbox.period_us(), 67)

    def test_the_slider_is_inverted_so_right_is_faster(self) -> None:
        """The slider runs over periods, with the shortest at the right."""
        self.assertTrue(self.panel._fps_slider.invertedAppearance())
        self.assertTrue(self.panel._fps_slider.invertedControls())

    def test_moving_the_slider_updates_the_spin_box_and_the_probe_default(
        self,
    ) -> None:
        """The probe default holds the realized rate, not the nominal one."""
        self.panel._fps_slider.setValue(84)
        self.assertEqual(self.panel._fps_spinbox.period_us(), 84)
        probe_name = self.panel._probe_combo.currentText()
        probe = self.owner._config.probe_defaults[probe_name]
        self.assertAlmostEqual(probe.txrx_frame_rate_hz, 1e6 / 84)

    def test_a_typed_rate_moves_the_slider(self) -> None:
        """Typing a rate snaps it and the slider follows the period."""
        _type_rate(self.panel._fps_spinbox, "12000")
        self.assertEqual(self.panel._fps_slider.value(), 84)
        self.assertIn("→", self.panel._fps_spinbox.toolTip())

    def test_a_deeper_image_raises_the_shortest_period(self) -> None:
        """An echo from 50 mm needs 65 us to return."""
        self.panel._depth_spinbox.setValue(50.0)
        self.assertEqual(self.panel._fps_slider.minimum(), 65)
        self.assertGreaterEqual(self.panel._fps_spinbox.period_us(), 65)
        self.panel._depth_spinbox.setValue(5.0)
        self.assertEqual(self.panel._fps_slider.minimum(), 20)


if __name__ == "__main__":
    unittest.main()
