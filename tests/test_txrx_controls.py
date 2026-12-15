"""Tests for the frame-rate controls, which work on whole-microsecond periods."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from qtpy.QtWidgets import QApplication

from effusive import config
from effusive.napari import controls
from effusive.napari import stack as stack_helpers
from effusive.napari.components import LogPeriodSlider, TxrxRateSpinBox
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


class LogPeriodSliderTests(unittest.TestCase):
    """The slider is logarithmic in the period and cannot drift it."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """Build a slider at 67 us and record what it announces."""
        self.slider = LogPeriodSlider(10, 1000, 67)
        self.announced: list[int] = []
        self.slider.period_changed.connect(self.announced.append)

    def tearDown(self) -> None:
        """Release the slider."""
        self.slider.deleteLater()
        self.app.processEvents()

    def test_the_fast_end_is_the_right_end(self) -> None:
        """Position 0 is the shortest period and is drawn at the right."""
        self.assertTrue(self.slider.invertedAppearance())
        self.assertTrue(self.slider.invertedControls())
        self.assertEqual(self.slider.period_at(0), 10)
        self.assertEqual(self.slider.period_at(self.slider.maximum()), 1000)

    def test_the_scale_is_logarithmic(self) -> None:
        """Halfway along the track is the geometric mean, 100 us for 10 to 1000."""
        self.assertEqual(self.slider.period_at(self.slider.maximum() // 2), 100)
        # 5 to 15 kHz, the range in use, takes 24% of the track here. A linear scale
        # over the same 10 to 1000 us would give it 14%.
        span = self.slider.position_of(200) - self.slider.position_of(67)
        self.assertAlmostEqual(span / self.slider.maximum(), 0.238, places=2)

    def test_periods_do_not_drift_through_the_slider(self) -> None:
        """Setting a period from code never changes it, nor announces it."""
        for period_us in range(10, 1001):
            self.slider.set_period_us(period_us)
            self.assertEqual(self.slider.period_us(), period_us)
        self.assertEqual(self.announced, [])

    def test_positions_never_decrease_the_period_as_they_grow(self) -> None:
        """A longer position is never a shorter period."""
        periods = [self.slider.period_at(p) for p in range(self.slider.maximum() + 1)]
        self.assertEqual(periods, sorted(periods))

    def test_a_move_by_the_user_announces_the_new_period(self) -> None:
        """Dragging the handle changes the period and says so once."""
        position = self.slider.position_of(200)
        self.slider.setValue(position)
        self.assertEqual(self.announced, [self.slider.period_at(position)])
        self.assertEqual(self.slider.period_us(), self.slider.period_at(position))

    def test_the_minimum_stops_the_handle(self) -> None:
        """A depth limit keeps the handle off the fastest rates."""
        self.slider.set_min_period_us(65)
        self.assertEqual(self.slider.period_us(), 67)
        self.slider.setValue(0)  # as far to the fast end as it goes.
        self.assertGreaterEqual(self.slider.period_us(), 65)
        self.slider.set_period_us(10)
        self.assertEqual(self.slider.period_us(), 65)

    def test_raising_the_minimum_slows_a_rate_that_became_too_fast(self) -> None:
        """The period moves up to the new limit."""
        self.slider.set_period_us(20)
        self.slider.set_min_period_us(65)
        self.assertEqual(self.slider.period_us(), 65)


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
        self.owner._metadata_panel._storage_edit.text.return_value = ""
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

    def test_frame_rate_field_stays_aligned_after_repolish(self) -> None:
        """Reapplying napari-like spinbox rules cannot undo the shared width."""
        style = "QAbstractSpinBox { min-width: 70px; padding: 4px 6px; }"
        self.panel.setStyleSheet(style)
        self.panel.align_spinbox_widths()
        self.panel.resize(460, 550)
        self.panel.show()
        self.panel.setStyleSheet(style + " /* repolish */")
        self.app.processEvents()
        fps = self.panel._fps_spinbox
        self.assertEqual(fps.width(), self.panel._freq_spinbox.width())
        self.assertEqual(fps.width(), self.panel._pulse_spinbox.width())
        self.assertEqual(fps.width(), self.panel._depth_spinbox.width())
        self.assertGreaterEqual(fps.width(), fps.sizeHint().width())

    def test_the_default_rate_is_quantized(self) -> None:
        """The default of 15 kHz starts as the 67 us period that realizes it."""
        self.assertEqual(self.panel._fps_slider.period_us(), 67)
        self.assertEqual(self.panel._fps_spinbox.period_us(), 67)

    def test_moving_the_slider_updates_the_spin_box_and_the_probe_default(
        self,
    ) -> None:
        """The probe default holds the realized rate, not the nominal one."""
        slider = self.panel._fps_slider
        slider.setValue(slider.position_of(84))
        period_us = slider.period_us()
        self.assertEqual(self.panel._fps_spinbox.period_us(), period_us)
        probe_name = self.panel._probe_combo.currentText()
        probe = self.owner._config.probe_defaults[probe_name]
        self.assertAlmostEqual(probe.txrx_frame_rate_hz, 1e6 / period_us)

    def test_a_typed_rate_moves_the_slider(self) -> None:
        """Typing a rate snaps it and the slider follows the period."""
        _type_rate(self.panel._fps_spinbox, "12000")
        self.assertEqual(self.panel._fps_slider.period_us(), 84)
        self.assertIn("→", self.panel._fps_spinbox.toolTip())

    def test_a_faster_rate_clamps_depth_and_updates_preflight(self) -> None:
        """Rate wins, and the worker-facing depth and displayed depth agree."""
        block = self.panel._block_mm
        self.panel._depth_spinbox.setValue(50.0)
        self.owner._log_queue.reset_mock()
        _type_rate(self.panel._fps_spinbox, "50000")
        self.assertEqual(self.panel._fps_slider.period_us(), 20)
        # At 20 us, four blocks (12.37 mm) fit and five do not.
        self.assertEqual(self.panel._depth_slider.value(), 4)
        self.assertAlmostEqual(self.panel.depth_mm(), 4 * block)
        self.assertEqual(self.panel._depth_spinbox.value(), 12.37)
        self.assertAlmostEqual(self.owner._config.sequence.imaging_depth_mm, 4 * block)
        self.assertIn(
            "Imaging depth reduced", self.owner._log_queue.put.call_args_list[0].args[0]
        )

        self.panel._depth_spinbox.setValue(50.0)
        self.assertEqual(self.panel._depth_spinbox.value(), 12.37)
        self.panel._depth_slider.setValue(2)
        self.assertAlmostEqual(self.panel.acquisition_inputs().depth_mm, 2 * block)
        self.assertEqual(self.panel.budget.n_samples, 256)
        self.assertNotIn("period", {f.key for f in self.panel.budget.errors})

        _type_rate(self.panel._fps_spinbox, "15000")
        self.assertEqual(self.panel._depth_slider.maximum(), 15)
        self.assertEqual(self.panel._depth_spinbox.maximum(), 46.39)
        self.assertEqual(self.panel._depth_spinbox.value(), 6.18)

    def test_a_typed_depth_snaps_up_to_a_whole_block(self) -> None:
        """10 mm is between three and four blocks, so it takes four."""
        self.panel._depth_spinbox.setValue(10.0)
        self.assertEqual(self.panel._depth_slider.value(), 4)
        self.assertEqual(self.panel._depth_spinbox.value(), 12.37)
        # The arrows move by one block, and the rounded value stays in its block.
        self.panel._depth_spinbox.stepBy(1)
        self.assertEqual(self.panel._depth_slider.value(), 5)
        self.panel._depth_spinbox.stepBy(-1)
        self.assertEqual(self.panel._depth_slider.value(), 4)
        self.assertIn("steps of 3.09 mm", self.panel._depth_spinbox.toolTip())

    def test_a_new_block_size_keeps_the_requested_depth(self) -> None:
        """Changing the frequency and back gives the same depth, without creeping up."""
        self.panel._depth_slider.setValue(5)
        depth = self.panel.depth_mm()
        self.panel._freq_slider.setValue(20000)
        # The blocks are shorter, so the depth is rounded up to the new blocks.
        self.assertGreaterEqual(self.panel.depth_mm(), depth)
        self.assertLess(self.panel.depth_mm(), depth + self.panel._block_mm)
        self.panel._freq_slider.setValue(15625)
        self.assertAlmostEqual(self.panel.depth_mm(), depth)

    def test_startup_clamps_a_depth_from_worker_settings(self) -> None:
        """Clamp both controls before the owner has assigned its Sequence panel."""
        self.owner._worker_cfg = {"desiredEndDepthMm": 50.0, "txrxPeriodUs": 20}
        panel = SequencePanel(self.owner)
        self.addCleanup(panel.deleteLater)
        self.assertEqual(panel._depth_spinbox.value(), 12.37)
        self.assertEqual(panel._depth_slider.value(), 4)
        self.assertNotIn("period", {f.key for f in panel.budget.errors})


class SoundSpeedControlTests(unittest.TestCase):
    """The speed of sound is a startup control that moves the depth limit."""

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
        self.owner._metadata_panel._storage_edit.text.return_value = ""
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

    def test_it_starts_at_the_configured_speed(self) -> None:
        """The default config gives 1510 m/s."""
        self.assertEqual(self.panel._sound_speed_spinbox.value(), 1510.0)

    def test_a_worker_value_overrides_the_config(self) -> None:
        """A speed passed to the worker takes precedence, as for the other controls."""
        self.owner._worker_cfg = {"soundSpeed": 1480.0}
        with (
            patch.object(config, "save_config"),
            patch.object(controls, "refresh_control_locks"),
            patch.object(stack_helpers, "refresh_stack_controls"),
        ):
            panel = SequencePanel(self.owner)
        self.addCleanup(panel.deleteLater)
        self.assertEqual(panel._sound_speed_spinbox.value(), 1480.0)

    def test_it_is_a_startup_only_control(self) -> None:
        """It locks while running, like the other sequence controls."""
        self.assertIn(self.panel._sound_speed_spinbox, self.panel._startup_only_widgets)

    def test_changing_it_updates_the_config_and_the_log(self) -> None:
        """The in-memory config follows, and the change is logged."""
        self.panel._sound_speed_spinbox.setValue(1480.0)
        self.assertEqual(self.owner._config.sequence.sound_speed_m_s, 1480.0)
        # The shorter blocks can move the depth too, which is logged after it.
        logged = next(
            call.args[0]
            for call in self.owner._log_queue.put.call_args_list
            if "Speed of sound" in call.args[0]
        )
        self.assertIn("1480 m/s", logged)

    def test_changing_it_moves_the_depth_limit(self) -> None:
        """A slower sound speed shortens the blocks and the depth that fits."""
        self.panel._depth_spinbox.setValue(50.0)
        self.assertEqual(self.panel._depth_spinbox.value(), 46.39)
        self.panel._sound_speed_spinbox.setValue(1480.0)
        self.assertEqual(self.panel._depth_slider.value(), 15)
        self.assertEqual(self.panel._depth_spinbox.value(), 45.47)
        self.assertEqual(self.panel._fps_spinbox.period_us(), 67)
        self.panel._sound_speed_spinbox.setValue(1540.0)
        self.assertEqual(self.panel._depth_spinbox.maximum(), 47.31)
        self.assertIn("1540 m/s", self.panel._depth_spinbox.toolTip())

    def test_the_reset_restores_the_shipped_speed(self) -> None:
        """Reset to defaults puts 1510 m/s back."""
        self.panel._sound_speed_spinbox.setValue(1600.0)
        with patch.object(config, "save_config"):
            self.panel.reset_to_defaults()
        self.assertEqual(self.panel._sound_speed_spinbox.value(), 1510.0)


class SoundSpeedConfigTests(unittest.TestCase):
    """The sound speed is one setting for the sequence and for the depth limit."""

    def test_it_defaults_to_the_value_matlab_used_before(self) -> None:
        """Config files written before the setting existed still load."""
        sequence = config.SequenceConfig(transmit_pulse_length=3, imaging_depth_mm=12.0)
        self.assertEqual(sequence.sound_speed_m_s, 1510.0)
        self.assertEqual(config.load_default_config().sequence.sound_speed_m_s, 1510.0)


if __name__ == "__main__":
    unittest.main()
