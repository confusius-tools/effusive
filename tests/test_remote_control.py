"""Test the remote control against the real widget, without an acquisition."""

from __future__ import annotations

import contextlib
import gc
import io
import json
import os
import socket
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import napari
from qtpy.QtWidgets import QApplication

from effusive import budget, client, config, endurance
from effusive.napari import remote_control
from effusive.napari.plugin import make_main_widget


class RemoteControlTests(unittest.TestCase):
    """Commands act as the controls of the window do, and refuse what it would."""

    @classmethod
    def setUpClass(cls) -> None:
        """Open one widget for all tests, on a port the system picks."""
        cls.stack = contextlib.ExitStack()
        folder = Path(cls.stack.enter_context(TemporaryDirectory()))
        saved = config.load_default_config()
        saved.system.storage_path = str(folder)
        saved.system.remote_control_port = 0
        for patcher in (
            patch.object(config, "USER_CONFIG_DIR", folder),
            patch.object(config, "USER_CONFIG_PATH", folder / "current_config.toml"),
            patch.object(
                budget, "query_system_resources", return_value=budget.SystemResources()
            ),
            patch.object(
                endurance.platformdirs, "user_cache_dir", return_value=str(folder)
            ),
        ):
            cls.stack.enter_context(patcher)
        config.save_config(saved)
        cls.viewer = napari.Viewer(show=False)
        cls.stack.callback(cls.viewer.close)
        cls.widget = make_main_widget(cls.viewer)

    @classmethod
    def tearDownClass(cls) -> None:
        """Close the viewer and undo the patches."""
        cls.stack.close()

    def _request(self, command: str, **params: Any) -> dict[str, Any]:
        """Run one command without a socket and return its reply."""
        line = json.dumps({"command": command, "params": params}).encode()
        reply = remote_control.handle_request(self.widget, line)
        assert isinstance(reply, dict)
        return reply

    def test_every_parameter_can_be_read(self) -> None:
        names = self._request("help")["result"]["parameters"]
        values = self._request("get")["result"]
        self.assertEqual(sorted(values), sorted(names))
        self.assertIn("tgc_point_8", names)
        self.assertEqual(
            self._request("get", names="voltage_v")["result"], {"voltage_v": 1.6}
        )

    def test_the_voltage_stops_at_the_limit_of_the_probe(self) -> None:
        panel = self.widget._processing_panel
        self.addCleanup(panel._voltage_slider.setValue, 16)
        limit_v = panel._voltage_spinbox.maximum()
        reply = self._request("set", voltage_v=limit_v + 1)
        self.assertFalse(reply["ok"])
        self.assertIn("between", reply["error"])
        self.assertEqual(panel._voltage_slider.value(), 16)
        # No dialog asks about the rise: the test would hang if one did.
        self.assertEqual(
            self._request("set", voltage_v=4.5), {"ok": True, "result": {"voltage_v": 4.5}}
        )
        self.assertEqual(panel._voltage_slider.value(), 45)

    def test_a_value_the_control_would_not_take_is_refused(self) -> None:
        for params, message in (
            ({"run": 0}, "between"),
            ({"run": 2.5}, "whole number"),
            ({"save_rf": 1}, "true or false"),
            ({"probe": "no such probe"}, "one of"),
            ({"subject": 3}, "text"),
            ({"no_such_parameter": 1}, "Unknown parameter"),
            ({}, "at least one"),
        ):
            reply = self._request("set", **params)
            self.assertFalse(reply["ok"], params)
            self.assertIn(message, reply["error"])

    def test_a_set_reaches_the_control_and_its_handler(self) -> None:
        self.addCleanup(self._request, "set", subject="", frame_rate_hz=500)
        reply = self._request("set", subject="mouse01", frame_rate_hz=12000)
        self.assertEqual(reply["result"]["subject"], "mouse01")
        # 12 kHz is not a whole number of microseconds: the rate realized comes back.
        self.assertAlmostEqual(reply["result"]["frame_rate_hz"], 1e6 / 84, places=1)
        self.assertEqual(self.widget._config.bids.subject, "mouse01")

    def test_a_locked_control_is_refused_with_the_reason(self) -> None:
        spinbox = self.widget._sequence_panel._pulse_spinbox
        spinbox.setEnabled(False)
        self.addCleanup(spinbox.setEnabled, True)
        reply = self._request("set", pulse_half_cycles=2)
        self.assertFalse(reply["ok"])
        self.assertIn("cannot be changed now", reply["error"])

    def test_commands_are_refused_while_idle(self) -> None:
        self.assertEqual(self._request("status")["result"]["state"], "idle")
        for command in ("stop", "pause", "resume"):
            self.assertFalse(self._request(command)["ok"], command)
        self.assertIn("Unknown command", self._request("fly")["error"])
        reply = remote_control.handle_request(self.widget, b"not json")
        assert isinstance(reply, dict)
        self.assertIn("not valid JSON", reply["error"])

    def test_stopping_a_recording_needs_a_confirmation(self) -> None:
        with (
            patch.object(self.widget, "_run_button_state", "running"),
            patch.object(self.widget, "_save_active", True),
            patch.object(remote_control.worker_runtime, "stop_acquisition") as stop,
        ):
            self.assertIn("confirm=true", self._request("stop")["error"])
            stop.assert_not_called()
            self.assertTrue(self._request("stop", confirm=True)["ok"])
            stop.assert_called_once_with(self.widget)

    def test_wait_answers_when_the_state_is_reached_or_too_late(self) -> None:
        line = json.dumps({"command": "wait", "params": {"state": "running"}})
        pending = remote_control.handle_request(self.widget, line.encode())
        assert isinstance(pending, remote_control.Pending)
        self.assertIsNone(pending.poll())
        with (
            patch.object(self.widget, "_run_button_state", "running"),
            patch.object(self.widget, "_last_frame", 3),
        ):
            self.assertEqual(pending.poll()["state"], "running")
        # Back to idle after having left it: the acquisition failed.
        with self.assertRaises(remote_control.RemoteError):
            pending.poll()
        self.assertFalse(self._request("wait", state="flying")["ok"])

    def test_recording_and_z_stacks_are_refused_while_idle(self) -> None:
        for command, message in (
            ("record_start", "cannot record now"),
            ("record_stop", "not recording"),
            ("stack_start", "cannot start now"),
            ("stack_abort", "No z-stack"),
        ):
            reply = self._request(command)
            self.assertFalse(reply["ok"], command)
            self.assertIn(message, reply["error"])
        self.assertIn("takes", self._request("record_start", voltage_v=3)["error"])

    def test_the_dummy_motor_moves_within_the_travel_limits(self) -> None:
        stack = self.widget._config.stack
        self.addCleanup(setattr, stack, "motor_max_mm", stack.motor_max_mm)
        self.addCleanup(remote_control.stack_helpers.close_motor_controller, self.widget)
        stack.motor_max_mm = 2.0
        remote_control.stack_helpers.close_motor_controller(self.widget)

        self.assertIn("confirm=true", self._request("motor_home")["error"])
        self.assertTrue(self._request("motor_home", confirm=True)["ok"])
        moved = self._request("motor_move", by_mm=1.5)["result"]
        self.assertEqual(moved["motor_position_mm"], 1.5)
        self.assertEqual(
            self._request("motor_move", to_mm=0.5)["result"]["motor_position_mm"], 0.5
        )
        refused = self._request("motor_move", to_mm=3.0)
        self.assertIn("outside configured limits", refused["error"])
        self.assertEqual(self._request("status")["result"]["motor_position_mm"], 0.5)

        # No limit chosen: the travel the motor reported is the limit.
        panel = self.widget._stack_panel
        self.addCleanup(setattr, panel, "_motor_travel_mm", panel._motor_travel_mm)
        stack.motor_max_mm = float("inf")
        panel._motor_travel_mm = 50.8
        remote_control.stack_helpers.close_motor_controller(self.widget)
        refused = self._request("motor_move", to_mm=999)
        self.assertIn("outside configured limits", refused["error"])
        for params in ({}, {"by_mm": 1, "to_mm": 2}, {"by_mm": "far"}):
            self.assertIn("one number", self._request("motor_move", **params)["error"])

    def test_the_position_a_z_stack_left_the_motor_at_is_kept(self) -> None:
        panel = self.widget._stack_panel
        apply_status = remote_control.stack_helpers.apply_stack_status
        self.addCleanup(apply_status, self.widget, (0, 0, 0, -1, 0, 0))
        self.addCleanup(setattr, panel, "_manual_motor_position_um", None)
        panel._manual_motor_position_um = 0
        # Accumulating at 0.2 mm, then idle again with MATLAB's target back at 0.
        apply_status(self.widget, (1, 0, 4, 2, 3, 200))
        apply_status(self.widget, (0, 0, 0, -1, 0, 0))
        self.assertEqual(panel._manual_motor_position_um, 200)
        self.assertIn("0.200 mm", panel._stack_target_label.text())

    def test_the_console_tells_what_a_program_asked(self) -> None:
        self._request("status")
        self._request("set", subject="07")
        self._request("record_start")
        lines = self._request("log", lines=5)["result"]["lines"]
        remote = [line.split("[remote] ")[1] for line in lines if "[remote]" in line]
        # `status` only reads, and is not told.
        self.assertEqual(remote[-3], 'set subject="07"')
        self.assertEqual(remote[-2], "record_start")
        self.assertTrue(remote[-1].startswith("refused: Effusive cannot record now."))

    def test_reset_brings_back_the_shipped_defaults(self) -> None:
        self._request("set", imaging_depth_mm=8, stack_slices=3)
        done = self._request("reset")["result"]
        self.assertEqual(done, {"reset": ["sequence", "processing", "stack"], "locked": []})
        values = self._request("get")["result"]
        defaults = config.load_default_config()
        self.assertEqual(values["stack_slices"], defaults.stack.n_slices)
        self.assertAlmostEqual(
            values["imaging_depth_mm"], defaults.sequence.imaging_depth_mm, delta=1
        )

    def test_help_describes_one_command_and_usage_needs_no_window(self) -> None:
        described = self._request("help", name="record_start")["result"]
        self.assertIn("subject", described["description"])
        self.assertIn("Unknown", self._request("help", name="fly")["error"])
        usage = remote_control.usage()
        for name in ("record_start", "voltage_v", "tgc_point_1", "exit status"):
            self.assertIn(name, usage)

    def test_a_snapshot_writes_the_images_and_the_canvas(self) -> None:
        with TemporaryDirectory() as folder:
            paths = self._request("snapshot", folder=folder)["result"]
            # The canvas of a window that is not shown may not be grabbed.
            self.assertLessEqual({"bmode", "power_doppler"}, set(paths))
            for path in paths.values():
                self.assertGreater(Path(path).stat().st_size, 0)

    def test_a_snapshot_empties_the_cache_of_older_ones(self) -> None:
        with (
            TemporaryDirectory() as cache,
            patch.object(
                remote_control.platformdirs, "user_cache_dir", return_value=cache
            ),
        ):
            old = Path(cache) / "snapshots" / "old_bmode.npy"
            old.parent.mkdir()
            old.touch()
            two_days_ago = time.time() - 2 * 86400
            os.utime(old, (two_days_ago, two_days_ago))
            paths = self._request("snapshot")["result"]
            self.assertFalse(old.exists())
            self.assertTrue(Path(paths["bmode"]).exists())

    def test_a_connection_outlives_a_garbage_collection(self) -> None:
        app = QApplication.instance()
        assert app is not None
        address = ("127.0.0.1", self.widget._remote_control.port())
        with socket.create_connection(address, timeout=5) as connection:
            connection.setblocking(False)
            answer = b""
            deadline = time.monotonic() + 5
            sent = False
            while not answer.endswith(b"\n") and time.monotonic() < deadline:
                app.processEvents()
                if not sent and self.widget._remote_control._sockets:
                    # The window accepted the connection: the request comes later.
                    gc.collect()
                    connection.sendall(b'{"command": "status"}\n')
                    sent = True
                with contextlib.suppress(BlockingIOError):
                    answer += connection.recv(4096)
                time.sleep(0.01)
        self.assertTrue(json.loads(answer)["ok"])

    def test_the_client_and_the_command_line_reach_the_window(self) -> None:
        port = self.widget._remote_control.port()
        self.assertGreater(port, 0)
        results: dict[str, Any] = {}

        def talk() -> None:
            with client.EffusiveClient(port) as effusive:
                results["status"] = effusive.call("status")
                try:
                    effusive.call("wait", state="running", timeout_s=0.2)
                except client.EffusiveError as exc:
                    results["error"] = str(exc)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                results["exit"] = client.main(
                    [f"--port={port}", "get", 'names=["run"]']
                )
            results["printed"] = json.loads(output.getvalue())
            with contextlib.redirect_stderr(io.StringIO()):
                results["refused"] = client.main([f"--port={port}", "fly"])
                results["usage"] = client.main([f"--port={port}", "get", "run"])

        thread = threading.Thread(target=talk)
        thread.start()
        app = QApplication.instance()
        assert app is not None
        deadline = time.monotonic() + 10
        while thread.is_alive() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        thread.join(timeout=1)
        self.assertEqual(results["status"]["state"], "idle")
        self.assertIn("did not reach 'running' within 0.2 s", results["error"])
        self.assertEqual(results["exit"], 0)
        self.assertEqual(results["refused"], client.EXIT_REFUSED)
        self.assertEqual(results["usage"], client.EXIT_USAGE)
        with (
            socket.socket() as unused,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            # A port the system just gave out and nobody listens on.
            unused.bind(("127.0.0.1", 0))
            free_port = unused.getsockname()[1]
            unused.close()
            self.assertEqual(
                client.main([f"--port={free_port}", "status"]), client.EXIT_UNREACHABLE
            )
        self.assertEqual(results["printed"], {"run": 1})
