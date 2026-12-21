"""Tests for choosing the stack motor: the dummy motor or a serial port."""

from __future__ import annotations

import math
import struct
import unittest
from unittest.mock import MagicMock, patch

from qtpy.QtWidgets import QApplication
from serial.tools.list_ports_common import ListPortInfo

from effusive import config
from effusive import motor_controller
from effusive.motor_controller import create_motor_controller, read_motor_state
from effusive.napari import stack as stack_helpers
from effusive.napari.panels.stack import MotorComboBox, StackPanel


def _port(device: str, description: str) -> ListPortInfo:
    """Build the description of a serial port, as pyserial lists it."""
    info = ListPortInfo(device)
    info.description = description
    return info


PORTS = [_port("COM3", "Intel(R) Active Management Technology - SOL (COM3)"), _port("COM1", "n/a")]


class MotorComboBoxTests(unittest.TestCase):
    """The list offers the dummy motor and the serial ports of the machine."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def _combo(self, port: str) -> MotorComboBox:
        """Build the list on a machine with `PORTS`."""
        with patch("serial.tools.list_ports.comports", return_value=PORTS):
            combo = MotorComboBox(port)
        self.addCleanup(combo.deleteLater)
        return combo

    def test_the_dummy_motor_is_first_and_is_the_default(self) -> None:
        combo = self._combo(config.load_default_config().stack.motor_port)
        self.assertEqual(combo.port(), "")
        self.assertEqual(combo.currentIndex(), 0)
        self.assertEqual([combo.itemData(i) for i in range(combo.count())], ["", "COM1", "COM3"])

    def test_a_port_is_named_once_with_its_description(self) -> None:
        combo = self._combo("COM1")
        self.assertEqual(combo.port(), "COM1")
        self.assertEqual(combo.itemText(1), "COM1 — n/a")
        self.assertEqual(combo.itemText(2).count("COM3"), 1)

    def test_a_saved_port_that_is_gone_stays_selected_and_says_so(self) -> None:
        combo = self._combo("COM7")
        self.assertEqual(combo.port(), "COM7")
        self.assertIn("not found", combo.currentText())

    def test_opening_the_list_finds_a_motor_connected_since(self) -> None:
        combo = self._combo("COM1")
        later = [*PORTS, _port("COM4", "USB Serial Port (COM4)")]
        with patch("serial.tools.list_ports.comports", return_value=later):
            combo.showPopup()
        combo.hidePopup()
        self.assertEqual(combo.port(), "COM1")
        self.assertGreaterEqual(combo.findData("COM4"), 0)


class CreateMotorControllerTests(unittest.TestCase):
    """A real motor is never opened on a guessed port."""

    def test_the_real_motor_needs_a_port(self) -> None:
        with self.assertRaises(ValueError):
            create_motor_controller(
                use_dummy_motor=False, motor_port=" ", min_position_mm=0.0, max_position_mm=50.8
            )

    def test_the_dummy_motor_needs_none(self) -> None:
        controller = create_motor_controller(
            use_dummy_motor=True, motor_port="", min_position_mm=0.0, max_position_mm=50.8
        )
        self.assertEqual(controller.kind, "dummy")


class JogLimitsTests(unittest.TestCase):
    """A jog stops at a limit, and a motor outside the limits may come back."""

    def _motor(self, position_mm: float) -> motor_controller.MotorController:
        """Build a dummy motor at `position_mm` with limits of 0 to 4 mm."""
        motor = create_motor_controller(
            use_dummy_motor=True, motor_port="", min_position_mm=0.0, max_position_mm=4.0
        )
        motor.current_position_mm = position_mm
        return motor

    def test_a_jog_past_a_limit_stops_at_the_limit(self) -> None:
        self.assertEqual(self._motor(0.099974).jog_relative(-0.1), 0.0)
        self.assertEqual(self._motor(3.95).jog_relative(0.1), 4.0)

    def test_a_jog_at_a_limit_is_refused(self) -> None:
        with self.assertRaises(RuntimeError):
            self._motor(4.0).jog_relative(0.1)

    def test_a_motor_outside_the_limits_only_moves_back(self) -> None:
        self.assertAlmostEqual(self._motor(5.0).jog_relative(-0.1), 4.9)
        with self.assertRaises(RuntimeError):
            self._motor(5.0).jog_relative(0.1)


class MovedByHandTests(unittest.TestCase):
    """A jog is refused when the knob of the stage moved the motor."""

    def test_a_jog_after_a_move_by_hand_shows_the_position_instead(self) -> None:
        with patch.object(motor_controller.serial, "Serial"):
            with patch.object(
                motor_controller.MotorController, "_read_current_position_mm", return_value=1.0
            ):
                motor = motor_controller.MotorController("real", port_name="COM1")
            with patch.object(motor, "_read_current_position_mm", return_value=3.0):
                with self.assertRaises(motor_controller.MotorMovedError):
                    motor.jog_relative(0.5)
                self.assertEqual(motor.current_position_mm, 3.0)
                # The position is known now: the same jog goes through.
                self.assertEqual(motor.jog_relative(0.5), 3.5)


class ReadTravelTests(unittest.TestCase):
    """The motor is asked for its travel with a query that moves nothing."""

    def _serial(self, reply: bytes) -> MagicMock:
        """Build a serial port that answers `reply`."""
        transport = MagicMock()
        transport.__enter__.return_value = transport
        transport.read.return_value = reply
        return transport

    def test_the_travel_and_the_home_status_are_read_without_moving(self) -> None:
        # Device mode 2176 has bit 7 set (homed); 2048 has it cleared.
        for mode, homed in ((2176, True), (2048, False)):
            transport = self._serial(b"")
            transport.read.side_effect = [
                struct.pack("<BBi", 1, 44, 1066667),
                struct.pack("<BBi", 1, 40, mode),
                struct.pack("<BBi", 1, 60, 18898),
            ]
            with patch.object(motor_controller.serial, "Serial", return_value=transport):
                travel_mm, is_homed, position_mm = read_motor_state("COM1")
            self.assertAlmostEqual(position_mm, 0.900, places=3)
            self.assertAlmostEqual(travel_mm, 50.8, places=3)
            self.assertEqual(is_homed, homed)
            # Return Setting (53) of Maximum Position (44) and Device Mode (40), then
            # Return Current Position (60).
            self.assertEqual(
                [call.args[0] for call in transport.write.call_args_list],
                [
                    struct.pack("<BBi", 1, 53, 44),
                    struct.pack("<BBi", 1, 53, 40),
                    struct.pack("<BBi", 1, 60, 0),
                ],
            )

    def test_a_port_without_a_motor_is_refused(self) -> None:
        for reply in (b"", struct.pack("<BBi", 1, 255, 64)):
            transport = self._serial(reply)
            with (
                patch.object(motor_controller.serial, "Serial", return_value=transport),
                self.assertRaises(RuntimeError),
            ):
                read_motor_state("COM3")


class TravelLimitsTests(unittest.TestCase):
    """The limits default to the travel of the motor and can only narrow it."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def _panel(self, port: str, travel_mm: float | None, homed: bool = False) -> StackPanel:
        """Build the real stack panel for a motor with `travel_mm` of travel."""
        self.owner = MagicMock()
        self.owner._config = config.load_default_config()
        self.owner._config.stack.motor_port = port
        self.owner._run_button_state = "ready"
        read = MagicMock(return_value=(travel_mm, homed, 0.9))
        if travel_mm is None:
            read.side_effect = RuntimeError("No motor answered.")
        with (
            patch("serial.tools.list_ports.comports", return_value=PORTS),
            patch("effusive.napari.panels.stack.read_motor_state", read),
            patch.object(stack_helpers, "refresh_stack_controls"),
        ):
            panel = StackPanel(self.owner)
        self.addCleanup(panel.deleteLater)
        return panel

    def test_the_default_limits_are_the_travel_of_the_motor(self) -> None:
        panel = self._panel("COM1", 50.8)
        self.assertEqual(panel._stack_limits_slider.value(), (0.0, 50.8))
        self.assertTrue(math.isinf(self.owner._config.stack.motor_max_mm))

    def test_a_motor_that_reports_it_is_homed_needs_no_homing(self) -> None:
        panel = self._panel("COM1", 50.8, homed=True)
        self.assertTrue(panel._stack_motor_homed)
        self.assertEqual(panel._stack_target_label.text(), "Motor position: 0.900 mm")
        panel = self._panel("COM1", 50.8)
        self.assertFalse(panel._stack_motor_homed)
        self.assertEqual(panel._stack_target_label.text(), "Motor position: not homed")
        self.assertFalse(self._panel("COM1", None)._stack_motor_homed)

    def test_a_narrowed_range_is_kept_and_a_full_one_is_no_limit(self) -> None:
        panel = self._panel("COM1", 50.8)
        with patch.object(stack_helpers, "close_motor_controller") as close:
            panel._stack_limits_slider.setValue((5.0, 20.0))
            self.assertEqual(self.owner._config.stack.motor_min_mm, 5.0)
            self.assertEqual(self.owner._config.stack.motor_max_mm, 20.0)
            close.assert_called_with(self.owner)
            # A dragged handle lands between the tenths the label shows.
            panel._stack_limits_slider.setValue((0.04, 3.459))
            self.assertEqual(self.owner._config.stack.motor_min_mm, 0.0)
            self.assertEqual(self.owner._config.stack.motor_max_mm, 3.5)
            panel._stack_limits_slider.setValue((5.0, 50.8))
        self.assertTrue(math.isinf(self.owner._config.stack.motor_max_mm))

    def test_a_motor_that_does_not_answer_is_logged_and_keeps_the_limits(self) -> None:
        panel = self._panel("COM3", None)
        self.assertIsNone(panel._motor_travel_mm)
        self.assertIn("did not report", self.owner._log_queue.put.call_args.args[0])
        self.assertEqual(self.owner._config.stack.motor_min_mm, 0.0)

    def test_resetting_keeps_the_motor_and_its_limits(self) -> None:
        panel = self._panel("COM1", 50.8)
        panel._stack_limits_slider.setValue((5.0, 20.0))
        with patch.object(config, "save_config"):
            panel.reset_to_defaults()
        stack = self.owner._config.stack
        self.assertEqual((stack.motor_port, stack.motor_min_mm, stack.motor_max_mm), ("COM1", 5.0, 20.0))


class MotionLockTests(unittest.TestCase):
    """The motor moves by hand without an acquisition, but never under one's feet."""

    def _widget(self, state: str, **flags: bool) -> MagicMock:
        """Build a widget in run state `state`, with a homed real motor."""
        widget = MagicMock()
        widget._run_button_state = state
        widget._last_frame = flags.get("live", False)
        widget._save_active = flags.get("saving", False)
        widget._record_button.isChecked.return_value = False
        widget._stack_panel._stack_active = flags.get("stack", False)
        widget._stack_panel._stack_motor_homed = flags.get("homed", True)
        widget._stack_panel._stack_motor_combo.port.return_value = "COM1"
        widget._dma_measurement = object() if flags.get("measuring") else None
        return widget

    def test_the_motor_moves_without_an_acquisition(self) -> None:
        self.assertEqual(stack_helpers.get_jog_lock_reason(self._widget("ready")), "")
        live = self._widget("running", live=True)
        self.assertEqual(stack_helpers.get_jog_lock_reason(live), "")

    def test_the_motor_is_locked_when_moving_it_would_do_harm(self) -> None:
        for widget, word in (
            (self._widget("running"), "starts"),
            (self._widget("running", live=True, stack=True), "z-stack"),
            (self._widget("running", live=True, saving=True), "recording"),
            # The DMA measurement is not a live acquisition.
            (self._widget("running", live=True, measuring=True), "starts"),
        ):
            self.assertIn(word, stack_helpers.get_motion_lock_reason(widget))

    def test_an_unhomed_motor_can_be_homed_but_not_jogged(self) -> None:
        widget = self._widget("ready", homed=False)
        self.assertEqual(stack_helpers.get_motion_lock_reason(widget), "")
        self.assertIn("Home", stack_helpers.get_jog_lock_reason(widget))


class StackLimitsTests(unittest.TestCase):
    """A z-stack that would leave the travel limits is not sent to MATLAB."""

    def _start(self, start_mm: float, step_mm: float, n_slices: int) -> MagicMock:
        """Request a z-stack with limits of 2 to 10 mm and return the widget."""
        widget = MagicMock()
        widget._run_button_state = "running"
        widget._config.stack.motor_min_mm = 2.0
        widget._config.stack.motor_max_mm = 10.0
        panel = widget._stack_panel
        panel._stack_active = False
        panel._motor_travel_mm = 50.8
        panel._stack_motor_combo.port.return_value = "COM1"
        panel._stack_start_mm_spinbox.value.return_value = start_mm
        panel._stack_step_mm_spinbox.value.return_value = step_mm
        panel._stack_n_slices_spinbox.value.return_value = n_slices
        with (
            patch.object(stack_helpers, "show_error"),
            patch.object(stack_helpers, "bids") as bids,
            patch.object(stack_helpers, "convert_mm_to_um", return_value=0),
        ):
            bids.check_bids_run_collision.return_value = False
            stack_helpers.start_stack(widget)
        return widget

    def test_a_stack_inside_the_limits_is_sent(self) -> None:
        sent = self._start(9.0, -1.0, 8).write_shared_memory_command.call_args.kwargs
        self.assertEqual((sent["stack_min_um"], sent["stack_max_um"]), (2000, 10000))

    def test_a_stack_leaving_the_limits_is_refused(self) -> None:
        for start_mm, step_mm in ((9.0, 1.0), (3.0, -1.0), (1.0, 1.0)):
            widget = self._start(start_mm, step_mm, 3)
            widget.write_shared_memory_command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
