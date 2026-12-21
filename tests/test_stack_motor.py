"""Tests for choosing the stack motor: the dummy motor or a serial port."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from qtpy.QtWidgets import QApplication
from serial.tools.list_ports_common import ListPortInfo

from effusive import config
from effusive.motor_controller import create_motor_controller
from effusive.napari.panels.stack import MotorComboBox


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


if __name__ == "__main__":
    unittest.main()
