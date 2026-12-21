"""Python-side motor controller for manual stack jogging."""

from __future__ import annotations

import struct
import threading
import time

import serial


class MotorMovedError(RuntimeError):
    """The motor is not where it was left, so it was moved by other means."""


class MotorController:
    """Manual motor controller used by the napari widget.

    Parameters
    ----------
    kind : str
        Backend kind identifier. Supported values are `"dummy"` and
        `"real"`.
    port_name : str | None, optional
        Serial port backing the real controller. Dummy controllers leave this
        as `None`.
    min_position_mm : float, optional
        Minimum allowed motor position in millimeters.
    max_position_mm : float, optional
        Maximum allowed motor position in millimeters.
    """

    MM_PER_STEP = 0.047625e-3
    BAUD_RATE = 9600

    def __init__(
        self,
        kind: str,
        port_name: str | None = None,
        min_position_mm: float = float("-inf"),
        max_position_mm: float = float("inf"),
    ) -> None:
        self.kind = kind
        self.port_name = port_name
        self.min_position_mm = min_position_mm
        self.max_position_mm = max_position_mm
        self.current_position_mm = 0.0
        self._lock = threading.Lock()
        self._transport = None

        if self.kind != "real":
            return

        if not self.port_name:
            raise RuntimeError("Motor port name cannot be empty.")

        self._transport = serial.Serial(
            self.port_name,
            baudrate=self.BAUD_RATE,
            timeout=15,
            write_timeout=15,
        )
        self.current_position_mm = self._read_current_position_mm()

    def move_to(self, target_position_mm: float) -> None:
        """Move to an absolute target position in millimeters.

        Parameters
        ----------
        target_position_mm : float
            Absolute target motor position in millimeters.
        """

        # A motor left outside limits that were narrowed since may still move
        # back towards them, but no further out.
        if target_position_mm < min(
            self.min_position_mm, self.current_position_mm
        ) or target_position_mm > max(self.max_position_mm, self.current_position_mm):
            raise RuntimeError(
                "Requested motor position "
                f"{target_position_mm:.6f} mm outside configured limits "
                f"[{self.min_position_mm:.6f}, {self.max_position_mm:.6f}] mm."
            )

        with self._lock:
            if self.kind == "real":
                self._write_command(1, 20, self._mm_to_steps(target_position_mm))
            self.current_position_mm = target_position_mm

    def jog_relative(self, delta_mm: float) -> float:
        """Move by a relative offset and return the new position.

        Parameters
        ----------
        delta_mm : float
            Relative move size in millimeters.

        Returns
        -------
        float
            New absolute motor position in millimeters.

        Raises
        ------
        MotorMovedError
            If the motor is not where it was left. Nothing moves; the position
            of the controller is updated.
        RuntimeError
            If the motor is at a travel limit and may not move further.
        """

        # The knob on the stage moves the motor without telling anyone. A jog from
        # a position the user has not seen could go the wrong way, so show them
        # the real position first and let them jog again.
        if self.kind == "real":
            with self._lock:
                position_mm = self._read_current_position_mm()
                if abs(position_mm - self.current_position_mm) > self.MM_PER_STEP:
                    # The previous jog may still be on its way: moves are not
                    # waited for.
                    self._wait_for_motion_settle()
                    position_mm = self._read_current_position_mm()
            if abs(position_mm - self.current_position_mm) > self.MM_PER_STEP:
                previous_mm, self.current_position_mm = (
                    self.current_position_mm,
                    position_mm,
                )
                raise MotorMovedError(
                    f"The motor is at {position_mm:.3f} mm, not {previous_mm:.3f} mm: "
                    "it was moved by hand. Check the new position, then jog again"
                )

        # Stop at a limit instead of refusing the step: steps of the motor do not
        # add up to round millimeters, so the last one often overshoots by a hair.
        low = min(self.min_position_mm, self.current_position_mm)
        high = max(self.max_position_mm, self.current_position_mm)
        target_position_mm = min(max(self.current_position_mm + delta_mm, low), high)
        if abs(target_position_mm - self.current_position_mm) < self.MM_PER_STEP / 2:
            raise RuntimeError(
                f"The motor is at {self.current_position_mm:.3f} mm and may not move "
                "further this way: travel limits "
                f"[{self.min_position_mm:.3f}, {self.max_position_mm:.3f}] mm"
            )
        self.move_to(target_position_mm)
        return self.current_position_mm

    def home(self) -> float:
        """Home the motor and return the post-home position.

        Returns
        -------
        float
            Absolute motor position in millimeters after homing.

        Raises
        ------
        RuntimeError
            If homing fails or reports an invalid response.
        """

        with self._lock:
            if self.kind == "real":
                self._write_command(1, 1, 0)
                self._wait_for_motion_settle()
                self._write_command(1, 45, 0)
                self.current_position_mm = self._read_current_position_mm()
            else:
                self.current_position_mm = 0.0
        return self.current_position_mm

    def close(self) -> None:
        """Release the underlying transport if present."""

        with self._lock:
            if self._transport is None:
                return
            try:
                self._transport.close()
            finally:
                self._transport = None

    def _write_command(self, device_id: int, command_id: int, payload: int) -> None:
        if self._transport is None:
            return
        command = struct.pack("<BBi", device_id, command_id, int(payload))
        self._transport.write(command)
        self._transport.flush()

    def _flush_input(self) -> None:
        """Discard any stale bytes waiting in the serial input buffer.

        Returns
        -------
        None
            This helper clears unread serial input data in place.
        """

        if self._transport is None:
            return
        self._transport.reset_input_buffer()

    def _mm_to_steps(self, position_mm: float) -> int:
        return int(round(position_mm / self.MM_PER_STEP))

    def _read_current_position_mm(self) -> float:
        """Read and return the current motor position in millimeters.

        Returns
        -------
        float
            Current motor position in millimeters.

        Raises
        ------
        RuntimeError
            If the motor response is malformed.
        """

        if self._transport is None:
            return 0.0
        self._flush_input()
        self._write_command(1, 60, 0)

        deadline = time.monotonic() + 5.0
        last_command_id = None
        while time.monotonic() < deadline:
            reply = self._transport.read(6)
            if len(reply) != 6:
                continue
            device_id, command_id, steps = struct.unpack("<BBi", reply)
            if device_id != 1:
                continue
            if command_id == 255:
                raise RuntimeError(
                    "Motor reported out-of-range command while reading position."
                )
            last_command_id = command_id
            if command_id == 60:
                return float(steps) * self.MM_PER_STEP

        if last_command_id is None:
            raise RuntimeError(
                "Timed out while reading motor position: no valid 6-byte reply received."
            )
        raise RuntimeError(
            "Timed out while reading motor position: "
            f"last command id was {last_command_id}."
        )

    def _wait_for_motion_settle(self) -> None:
        """Wait until successive position reads indicate settled motion.

        Returns
        -------
        None
            This helper blocks until motion appears settled.

        Raises
        ------
        RuntimeError
            If a stable reading is not observed within the timeout window.
        """

        if self._transport is None:
            return

        deadline = time.monotonic() + 20.0
        stable_count = 0
        last_position_mm = None
        while time.monotonic() < deadline:
            position_mm = self._read_current_position_mm()
            if (
                last_position_mm is not None
                and abs(position_mm - last_position_mm) <= 0.002
            ):
                stable_count += 1
                if stable_count >= 3:
                    return
            else:
                stable_count = 0
            last_position_mm = position_mm
            time.sleep(0.05)

        raise RuntimeError("Timed out waiting for motor motion to settle.")


def read_motor_state(port_name: str) -> tuple[float, bool, float | None]:
    """Ask the motor on a serial port for its travel, home status and position.

    Sends the Zaber binary command "Return Setting" (53) for "Maximum Position"
    (44) and for "Device Mode" (40), then "Return Current Position" (60); none
    moves the motor. Home is position 0, so
    the travel is the range the motor accepts. Bit 7 of the device mode is the
    home status: cleared at power-up, set once the motor has found its home
    sensor. See <https://www.zaber.com/protocol-manual?protocol=Binary>.

    Parameters
    ----------
    port_name : str
        Serial port of the motor, such as `COM1`.

    Returns
    -------
    travel_mm : float
        Travel of the motor [mm].
    homed : bool
        Whether the motor reports a valid home reference. `False` when it does
        not answer that question, so that homing is asked for.
    position_mm : float or None
        Position of the motor [mm], or `None` when it does not report it.

    Raises
    ------
    RuntimeError
        If nothing on the port answers as the motor does.
    serial.SerialException
        If the port cannot be opened.
    """
    # Short timeouts: this runs when a port is chosen, and a port without a motor
    # must not freeze the viewer for long.
    with serial.Serial(
        port_name, baudrate=MotorController.BAUD_RATE, timeout=1, write_timeout=1
    ) as transport:
        transport.reset_input_buffer()
        transport.write(struct.pack("<BBi", 1, 53, 44))
        reply = transport.read(6)
        if len(reply) != 6:
            raise RuntimeError(f"No motor answered on {port_name}.")
        device_id, command_id, steps = struct.unpack("<BBi", reply)
        if device_id != 1 or command_id != 44 or steps <= 0:
            raise RuntimeError(f"No motor answered on {port_name}.")
        transport.write(struct.pack("<BBi", 1, 53, 40))
        mode_reply = transport.read(6)
        transport.write(struct.pack("<BBi", 1, 60, 0))
        position_reply = transport.read(6)
    homed = False
    if len(mode_reply) == 6:
        device_id, command_id, mode = struct.unpack("<BBi", mode_reply)
        homed = device_id == 1 and command_id == 40 and bool(mode & 0x80)
    position_mm = None
    if len(position_reply) == 6:
        device_id, command_id, position = struct.unpack("<BBi", position_reply)
        if device_id == 1 and command_id == 60:
            position_mm = position * MotorController.MM_PER_STEP
    return steps * MotorController.MM_PER_STEP, homed, position_mm


def create_motor_controller(
    *,
    use_dummy_motor: bool,
    motor_port: str,
    min_position_mm: float,
    max_position_mm: float,
) -> MotorController:
    """Create the requested Python motor controller.

    Parameters
    ----------
    use_dummy_motor : bool
        Whether to create the dummy backend instead of the real hardware
        backend.
    motor_port : str
        Serial port of the real backend. Ignored by the dummy backend.
    min_position_mm : float
        Minimum allowed motor position in millimeters.
    max_position_mm : float
        Maximum allowed motor position in millimeters.

    Returns
    -------
    MotorController
        Newly created controller instance.

    Raises
    ------
    RuntimeError
        If the limits are inverted or the serial port cannot be opened.
    ValueError
        If the real backend is requested without a serial port.
    """

    if min_position_mm > max_position_mm:
        raise RuntimeError(
            "Invalid stack motor limits: "
            f"min {min_position_mm:.6f} mm is greater than max {max_position_mm:.6f} mm."
        )

    if use_dummy_motor:
        return MotorController(
            "dummy",
            min_position_mm=min_position_mm,
            max_position_mm=max_position_mm,
        )

    if not motor_port.strip():
        raise ValueError("The real motor needs a serial port.")
    return MotorController(
        "real",
        port_name=motor_port.strip(),
        min_position_mm=min_position_mm,
        max_position_mm=max_position_mm,
    )
