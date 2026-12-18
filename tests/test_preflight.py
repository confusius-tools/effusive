"""Tests for the pre-flight readout and the gates that follow from the budget."""

from __future__ import annotations

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from qtpy.QtWidgets import QApplication

from effusive import budget, config
from effusive.napari import controls, preflight
from effusive.napari import stack as stack_helpers
from effusive.napari.panels import DataPanel, SequencePanel, SystemPanel
from effusive.napari.widget import EffusiveWidget

ROOMY = budget.SystemResources(
    host_ram_bytes=64 * 10**9, gpu_free_bytes=24 * 10**9, gpu_total_bytes=24 * 10**9
)


class ReadoutTextTests(unittest.TestCase):
    """The readout shows a coloured headline and a line per finding."""

    def _result(self, **overrides: object) -> budget.AcquisitionBudget:
        inputs = budget.AcquisitionInputs(
            frequency_mhz=15.625,
            sampling_mode="BS100BW",
            n_transmissions=30,
            n_repeats=300,
            txrx_period_us=67,
            depth_mm=12.0,
            sound_speed_m_s=1510.0,
        )
        return budget.compute_acquisition_budget(replace(inputs, **overrides), ROOMY)

    def test_a_healthy_budget_is_green_and_ready(self) -> None:
        # 200 repeats: the full ring fits, so no line says it was shortened.
        text = preflight.format_readout(self._result(n_repeats=200))
        self.assertIn(preflight.STATUS_COLORS["ok"], text)
        self.assertIn("Pre-flight: ready", text)
        self.assertIn("✓", text)
        self.assertNotIn("<br>", text)

    def test_an_error_is_red_and_comes_first(self) -> None:
        text = preflight.format_readout(self._result(n_repeats=600))
        self.assertIn(preflight.STATUS_COLORS["error"], text)
        self.assertIn("Pre-flight: error", text)
        lines = text.split("<br>")
        self.assertIn(f'<span style="color:{preflight.STATUS_COLORS["error"]}"><b>×</b>', lines[1])
        self.assertIn("2.20 GiB exceeds the 2 GiB", lines[1])

    def test_a_warning_is_amber(self) -> None:
        text = preflight.format_readout(self._result(n_repeats=540))
        self.assertIn(preflight.STATUS_COLORS["warning"], text)
        self.assertIn("Pre-flight: warnings", text)
        self.assertIn(f'<span style="color:{preflight.STATUS_COLORS["warning"]}"><b>⚠</b>', text)
        self.assertNotEqual(text, preflight.format_readout(self._result(n_repeats=540), dark=False))

    def test_idle_overlay_follows_the_budget_but_live_status_wins(self) -> None:
        """Settings update the idle label without hiding the live status."""
        widget = SimpleNamespace(
            _run_button_state="ready",
            _run_button=MagicMock(),
            _viewer_status_key="cf_status_ready",
            _viewer_status_overlay=SimpleNamespace(),
            _sequence_panel=SimpleNamespace(endurance=SimpleNamespace(running=False)),
        )
        widget._set_viewer_status_overlay = lambda status: (
            EffusiveWidget._set_viewer_status_overlay(widget, status)
        )
        for repeats, label, severity in (
            (300, "Ready", "ok"),
            (540, "Pre-flight warnings", "warning"),
            (600, "Pre-flight errors", "error"),
        ):
            widget._sequence_panel.budget = self._result(n_repeats=repeats)
            with (
                patch.object(controls, "bids_startup_ready", return_value=(True, "Run")),
                patch.object(controls, "refresh_control_locks") as refresh_locks,
            ):
                EffusiveWidget._refresh_idle_status(widget)
                refresh_locks.assert_called_once_with(widget)
            self.assertEqual(widget._viewer_status_overlay.text, label)
            self.assertEqual(
                widget._viewer_status_overlay.color, preflight.STATUS_COLORS[severity]
            )
        widget._sequence_panel.endurance.running = True
        with (
            patch.object(controls, "bids_startup_ready", return_value=(True, "Run")),
            patch.object(controls, "refresh_control_locks"),
        ):
            EffusiveWidget._refresh_idle_status(widget)
            self.assertFalse(controls.startup_ready(widget)[0])
        self.assertEqual(widget._viewer_status_overlay.text, "System test")
        widget._sequence_panel.endurance.running = False
        widget._run_button_state = "running"
        widget._set_viewer_status_overlay("cf_status_running")
        EffusiveWidget._refresh_idle_status(widget)
        self.assertEqual(widget._viewer_status_overlay.text, "Live view")

    def test_messages_cannot_inject_markup(self) -> None:
        finding = budget.Finding("info", "x", "<b>bold</b> & more")
        result = replace(self._result(), findings=(finding,))
        self.assertIn("&lt;b&gt;bold&lt;/b&gt; &amp; more", preflight.format_readout(result))


class DmaConfigTests(unittest.TestCase):
    """The DMA link is a setting, and the readout shows how much of it is used."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def test_the_shipped_bandwidth_is_six_gibibytes_per_second(self) -> None:
        self.assertEqual(config.load_default_config().system.dma_bandwidth_gib_s, 6.0)

    def test_a_config_written_before_the_setting_still_builds(self) -> None:
        system = config.SystemConfig(default_probe="L22-14v", storage_path="")
        self.assertEqual(system.dma_bandwidth_gib_s, 6.0)

    def _panel(self, resources: budget.SystemResources) -> tuple[MagicMock, SequencePanel]:
        owner = MagicMock()
        owner._config = config.load_default_config()
        owner._worker_cfg = {}
        owner._run_button_state = "ready"
        owner._is_dark.return_value = False
        owner._metadata_panel._storage_edit.text.return_value = ""
        with (
            patch.object(budget, "query_system_resources", return_value=resources) as query,
            patch.object(config, "save_config"),
            patch.object(controls, "refresh_control_locks"),
            patch.object(stack_helpers, "refresh_stack_controls"),
        ):
            panel = SequencePanel(owner)
        owner._sequence_panel = panel
        self.addCleanup(panel.deleteLater)
        return query, panel

    def test_the_panel_passes_the_configured_bandwidth_to_the_query(self) -> None:
        query, _ = self._panel(ROOMY)
        query.assert_called_with(6.0)

    def test_the_readout_shows_how_much_of_the_link_is_used(self) -> None:
        with_dma = replace(ROOMY, dma_bandwidth_bytes_s=6 * 2**30)
        _, panel = self._panel(with_dma)
        group = panel._preflight_groups[0]
        self.assertTrue(group._ensemble.text().endswith(" · DMA 30%"))

    def test_a_link_too_slow_for_the_rate_blocks_the_start(self) -> None:
        slow = replace(ROOMY, dma_bandwidth_bytes_s=1.5 * 2**30)
        _, panel = self._panel(slow)
        self.assertEqual(panel.budget.status, "error")
        self.assertIn("dma", {f.key for f in panel.budget.errors})


class QueueOverrideTests(unittest.TestCase):
    """The RF write queue can be set apart from the ring through the environment."""

    def test_it_reads_the_variable(self) -> None:
        with patch.dict("os.environ", {"EF_RF_STORAGE_BUFFERS": "8"}):
            self.assertEqual(preflight.rf_queue_depth_override(), 8)

    def test_it_is_none_when_unset_or_not_a_number(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            self.assertIsNone(preflight.rf_queue_depth_override())
        with patch.dict("os.environ", {"EF_RF_STORAGE_BUFFERS": "junk"}):
            self.assertIsNone(preflight.rf_queue_depth_override())


class PanelBudgetTests(unittest.TestCase):
    """The Sequence panel keeps the budget in step with its controls."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """Build the real panels with a roomy machine."""
        self.owner = MagicMock()
        self.owner._config = config.load_default_config()
        self.owner._worker_cfg = {}
        self.owner._run_button_state = "ready"
        self.owner._is_dark.return_value = False
        self.owner._metadata_panel._storage_edit.text.return_value = ""
        patcher = patch.object(budget, "query_system_resources", return_value=ROOMY)
        self.query = patcher.start()
        self.addCleanup(patcher.stop)
        with (
            patch.object(config, "save_config"),
            patch.object(controls, "refresh_control_locks"),
            patch.object(stack_helpers, "refresh_stack_controls"),
        ):
            self.panel = SequencePanel(self.owner)
            self.system = SystemPanel(self.owner)
            self.data = DataPanel(self.owner)
        self.group = self.panel._preflight_groups[0]
        self.panel.attach_preflight_group(self.system.preflight_group)
        self.panel.attach_data_panel(self.data)
        self.owner._sequence_panel = self.panel
        self.addCleanup(self._release)

    def _release(self) -> None:
        self.panel.deleteLater()
        self.system.deleteLater()
        self.data.deleteLater()
        self.app.processEvents()

    def test_the_default_controls_are_ready(self) -> None:
        self.assertIsNotNone(self.panel.budget)
        self.assertEqual(self.panel.budget.status, "ok")
        self.assertIn("Pre-flight: ready", self.group._checks.text())
        layout = self.panel.layout()
        self.assertLess(
            layout.indexOf(self.panel._sequence_reset_button),
            layout.indexOf(self.group),
        )
        self.assertEqual(self.group._ensemble.text(), "RF ensemble: 0.603 s · 1.10 GiB · 1.82 GiB/s")
        self.assertEqual(
            self.group._output_rate.text(), "B-mode / Power Doppler: 1.66 Hz nominal"
        )

    def test_the_inputs_follow_the_controls(self) -> None:
        self.panel._ensemble_slider.setValue(123)
        self.panel._depth_spinbox.setValue(20.0)
        self.panel._sound_speed_spinbox.setValue(1540.0)
        inputs = self.panel.acquisition_inputs()
        self.assertEqual(inputs.n_repeats, 123)
        # 20 mm snaps up to seven blocks, which stay seven at 1540 m/s.
        self.assertAlmostEqual(inputs.depth_mm, 7 * self.panel._block_mm)
        self.assertEqual(inputs.depth_mm, self.panel.depth_mm())
        self.assertEqual(inputs.sound_speed_m_s, 1540.0)
        self.assertEqual(inputs.txrx_period_us, self.panel._fps_slider.period_us())

    def test_a_larger_ensemble_updates_the_readout(self) -> None:
        before = self.panel.budget.rf_ensemble_bytes
        summary = self.group._ensemble.text()
        self.panel._ensemble_slider.setRange(1, 1000)
        self.panel._ensemble_slider.setValue(600)
        self.assertGreater(self.panel.budget.rf_ensemble_bytes, before)
        self.assertEqual(self.panel.budget.status, "error")
        self.assertIn("Pre-flight: error", self.group._checks.text())
        self.assertNotEqual(self.group._ensemble.text(), summary)
        self.assertEqual(self.system.preflight_group._checks.text(), self.group._checks.text())
        self.assertEqual(self.system.preflight_group._ensemble.text(), self.group._ensemble.text())
        self.assertEqual(
            self.group._output_rate.text(), "B-mode / Power Doppler: 0.829 Hz nominal"
        )
        self.assertEqual(
            self.system.preflight_group._output_rate.text(), self.group._output_rate.text()
        )

    def test_the_streams_chosen_for_recording_set_the_saved_rate(self) -> None:
        # RF is not recorded by default, so the rate starts without it.
        without_rf = self.panel.budget.saved_rate_bytes_s
        before = self.data._write_rate.text()
        ensemble = self.group._ensemble.text()
        self.data._save_rf_checkbox.setChecked(True)
        with_rf = self.panel.budget.saved_rate_bytes_s
        self.assertGreater(with_rf, 5 * without_rf)
        self.assertEqual(self.data._write_rate.text(), f"Estimated write rate: {budget.format_bytes(with_rf)}/s")
        self.assertEqual(self.group._ensemble.text(), ensemble)
        self.data._save_rf_checkbox.setChecked(False)
        self.assertEqual(self.data._write_rate.text(), before)
        self.data._save_bf_checkbox.setChecked(False)
        self.assertEqual(self.data._write_rate.text(), "Estimated write rate: 541 KiB/s")
        self.data._save_rf_time_tag_checkbox.setChecked(False)
        self.data._save_pdi_checkbox.setChecked(False)
        self.assertEqual(self.data._write_rate.text(), "No streams selected")

    def test_running_updates_write_rate_without_rerunning_preflight(self) -> None:
        """Both groups hide during a run and refresh with free VRAM after stop."""
        before = self.data._write_rate.text()
        self.query.return_value = replace(ROOMY, gpu_free_bytes=1)
        self.panel._resources_read_at = float('-inf')
        self.query.reset_mock()
        with (
            patch.object(controls, "refresh_control_locks"),
            patch.object(controls, "bids_startup_ready", return_value=(True, "Run")),
        ):
            controls.set_run_button_state(self.owner, "running")
            for group in self.panel._preflight_groups:
                self.assertTrue(group.isHidden())
            self.data._save_rf_checkbox.setChecked(True)
            self.assertNotEqual(self.data._write_rate.text(), before)
            self.assertEqual(self.panel.budget.findings, ())
            self.query.assert_not_called()
            controls.set_run_button_state(self.owner, "stopping")
            self.assertTrue(self.group.isHidden())
            controls.set_run_button_state(self.owner, "ready")
        self.query.assert_called_once()
        for group in self.panel._preflight_groups:
            self.assertFalse(group.isHidden())
            self.assertIn("Pre-flight: error", group._checks.text())

    def test_the_machine_is_not_asked_at_every_step(self) -> None:
        calls = self.query.call_count
        for value in (100, 101, 102, 103):
            self.panel._ensemble_slider.setValue(value)
        self.assertEqual(self.query.call_count, calls)

    def test_a_fresh_reading_asks_again(self) -> None:
        calls = self.query.call_count
        self.panel.refresh_budget(fresh_resources=True)
        self.assertEqual(self.query.call_count, calls + 1)


class GateTests(unittest.TestCase):
    """An error in the budget stops Effusive from starting."""

    def _widget(self, errors: tuple[budget.Finding, ...]) -> SimpleNamespace:
        panel = MagicMock()
        panel.budget = SimpleNamespace(errors=errors)
        panel.endurance.running = False
        return SimpleNamespace(_sequence_panel=panel)

    def test_no_error_does_not_block(self) -> None:
        self.assertIsNone(preflight.startup_block_reason(self._widget(())))

    def test_the_first_error_is_the_reason(self) -> None:
        errors = (
            budget.Finding("error", "gpu", "Not enough GPU memory."),
            budget.Finding("error", "period", "Period too short."),
        )
        reason = preflight.startup_block_reason(self._widget(errors))
        self.assertEqual(reason, "Pre-flight check failed: Not enough GPU memory.")

    def test_a_running_system_test_blocks(self) -> None:
        widget = self._widget(())
        widget._sequence_panel.endurance.running = True
        reason = preflight.startup_block_reason(widget) or ""
        self.assertIn("system test is running", reason)

    def test_pressing_run_reads_the_machine_again(self) -> None:
        widget = self._widget(())
        preflight.startup_block_reason(widget, fresh=True)
        widget._sequence_panel.refresh_budget.assert_called_once_with(
            fresh_resources=True
        )

    def test_before_the_panel_exists_nothing_blocks(self) -> None:
        self.assertIsNone(preflight.startup_block_reason(SimpleNamespace()))

    def test_startup_needs_the_metadata_first_and_then_the_budget(self) -> None:
        blocked = self._widget((budget.Finding("error", "gpu", "No GPU memory."),))
        with patch.object(controls, "bids_startup_ready", return_value=(False, "Name it.")):
            self.assertEqual(controls.startup_ready(blocked), (False, "Name it."))
        with patch.object(controls, "bids_startup_ready", return_value=(True, "Start.")):
            ready, reason = controls.startup_ready(blocked)
        self.assertFalse(ready)
        self.assertIn("No GPU memory.", reason)
        with patch.object(controls, "bids_startup_ready", return_value=(True, "Start.")):
            self.assertEqual(controls.startup_ready(self._widget(())), (True, "Start."))


class RecordingGateTests(unittest.TestCase):
    """The drive is checked against the data rate when recording starts."""

    def _widget(self) -> SimpleNamespace:
        inputs = budget.AcquisitionInputs(
            frequency_mhz=15.625,
            sampling_mode="BS100BW",
            n_transmissions=30,
            n_repeats=300,
            txrx_period_us=67,
            depth_mm=12.0,
            sound_speed_m_s=1510.0,
        )
        result = budget.compute_acquisition_budget(inputs, ROOMY)
        return SimpleNamespace(_sequence_panel=SimpleNamespace(budget=result)), result

    def _record(self, free_bytes: int | None) -> tuple[bool, MagicMock, MagicMock]:
        widget, _ = self._widget()
        with (
            patch.object(budget, "free_disk_bytes", return_value=free_bytes),
            patch.object(preflight, "show_error") as show_error,
            patch.object(preflight, "show_warning") as show_warning,
        ):
            allowed = preflight.allow_recording(widget, "/data")
        return allowed, show_error, show_warning

    def test_a_roomy_drive_records_quietly(self) -> None:
        allowed, show_error, show_warning = self._record(10 * 10**12)
        self.assertTrue(allowed)
        show_error.assert_not_called()
        show_warning.assert_not_called()

    def test_a_drive_that_holds_minutes_warns_and_records(self) -> None:
        _, result = self._widget()
        free = int(result.saved_rate_bytes_s * 1.1 * 300)
        allowed, show_error, show_warning = self._record(free)
        self.assertTrue(allowed)
        show_error.assert_not_called()
        show_warning.assert_called_once()

    def test_a_drive_that_holds_seconds_refuses(self) -> None:
        _, result = self._widget()
        free = int(result.saved_rate_bytes_s * 1.1 * 20)
        allowed, show_error, _ = self._record(free)
        self.assertFalse(allowed)
        self.assertIn("Cannot record", show_error.call_args.args[0])

    def test_an_unreadable_drive_does_not_get_in_the_way(self) -> None:
        allowed, show_error, _ = self._record(None)
        self.assertTrue(allowed)
        show_error.assert_not_called()

    def test_nothing_is_checked_before_a_budget_exists(self) -> None:
        widget = SimpleNamespace(_sequence_panel=SimpleNamespace(budget=None))
        self.assertTrue(preflight.allow_recording(widget, "/data"))


class FreeDiskTests(unittest.TestCase):
    """The drive is found from a folder that may not exist yet."""

    def test_an_empty_path_is_unknown(self) -> None:
        self.assertIsNone(budget.free_disk_bytes("  "))

    def test_a_missing_folder_asks_its_nearest_existing_parent(self) -> None:
        free = budget.free_disk_bytes("/tmp/does/not/exist/yet")
        self.assertIsNotNone(free)
        self.assertGreater(free, 0)


if __name__ == "__main__":
    unittest.main()
