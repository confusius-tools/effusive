"""Tests for the system test of the pre-flight panel."""

from __future__ import annotations

import queue
import tempfile
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from qtpy.QtWidgets import QApplication, QComboBox, QPlainTextEdit, QWidget

from effusive import budget, endurance, endurance_run
from effusive.endurance import EnduranceTimes
from effusive.napari import endurance_test
from effusive.napari.endurance_test import EnduranceTest
from effusive.napari.preflight import PreflightGroup

INPUTS = budget.AcquisitionInputs(
    frequency_mhz=15.625,
    sampling_mode="BS100BW",
    n_transmissions=30,
    n_repeats=300,
    txrx_period_us=67,
    depth_mm=12.0,
    sound_speed_m_s=1510.0,
)
RESULT = {
    "serviceS": [0.3] * 24,
    "writeLatencyS": 0.6,
    "bytesPerEnsemble": 1_000_000_000,
    "rfBytes": 1_000_000_000,
    "periodS": 0.6,
    "nBuffers": 4,
}


class _SequencePanel(QWidget):
    """Provide the sequence inputs and Qt ownership used by the controller."""

    def __init__(self) -> None:
        """Set up the initial acquisition inputs and selected probe."""
        super().__init__()
        self.acquisition_inputs = MagicMock(return_value=INPUTS)
        self._probe_combo = QComboBox(self)
        self._probe_combo.addItem("L22-14v")


class EnduranceTestPanelTests(unittest.TestCase):
    """The state and the text of the system test."""

    @classmethod
    def setUpClass(cls) -> None:
        """Keep a Qt application alive for all tests."""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """Build a controller on a stub widget with a storage folder."""
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.folder = Path(self._tmp.name)
        self.widget = SimpleNamespace(
            _run_button_state="ready",
            _log_queue=queue.Queue(),
            _log_text=QPlainTextEdit(),
            _config=SimpleNamespace(
                system=SimpleNamespace(
                    echoframe_mex_root="/ef",
                    vantage_root="/vantage",
                    dma_bandwidth_gib_s=6.0,
                    dma_bandwidth_measured_on="2026-12-21",
                )
            ),
            _metadata_panel=SimpleNamespace(
                _storage_edit=MagicMock(text=MagicMock(return_value=str(self.folder)))
            ),
        )
        self.sequence_panel = _SequencePanel()
        with patch.object(
            endurance.platformdirs,
            "user_cache_dir",
            return_value=str(self.folder / "cache"),
        ):
            self.test = EnduranceTest(self.widget, self.sequence_panel)
        self.addCleanup(self.sequence_panel.deleteLater)

    def _store(self, verdict: endurance.EnduranceVerdict) -> None:
        described = self.test._sequence_and_folder()
        assert described is not None
        sequence, folder = described
        free = budget.free_disk_bytes(str(folder)) or 0
        self.test._cache.store(endurance.signature(sequence, folder), verdict, free)

    def test_nothing_measured_says_so(self) -> None:
        self.assertIn("not run for these settings", self.test.status(dark=True)[0])

    def test_a_remembered_verdict_is_shown_for_the_same_settings(self) -> None:
        times = EnduranceTimes((0.3,) * 24, 0.6, 1_000_000_000, 0.6, 0.0, 4)
        self._store(endurance.judge(times))
        text, details = self.test.status(dark=True)
        self.assertIn("can run this sequence", text)
        self.assertNotIn("2.00", text)
        self.assertIn("2.00", details)
        self.assertIn("Measured", details)

    def test_other_settings_do_not_show_it(self) -> None:
        times = EnduranceTimes((0.3,) * 24, 0.6, 1_000_000_000, 0.6, 0.0, 4)
        self._store(endurance.judge(times))
        self.sequence_panel.acquisition_inputs.return_value = INPUTS.__class__(
            **{**INPUTS.__dict__, "n_repeats": 200}
        )
        self.assertIn("not run for these settings", self.test.status(dark=True)[0])

    def test_an_unmeasured_dma_link_is_pointed_out(self) -> None:
        self.widget._config.system.dma_bandwidth_measured_on = ""
        text, details = self.test.status(dark=True)
        self.assertIn("DMA link not measured", text)
        self.assertIn("6.00 GiB/s", details)
        times = EnduranceTimes((0.3,) * 24, 0.6, 1_000_000_000, 0.6, 0.0, 4)
        self._store(endurance.judge(times))
        text, details = self.test.status(dark=True)
        self.assertIn("DMA link not measured", text)
        self.assertIn("measure it in System", details)

    def test_a_measured_dma_link_is_not_mentioned(self) -> None:
        text, details = self.test.status(dark=True)
        self.assertNotIn("DMA", text)
        self.assertEqual(details, "")

    def test_a_new_dma_rate_voids_the_verdict(self) -> None:
        times = EnduranceTimes((0.3,) * 24, 0.6, 1_000_000_000, 0.6, 0.0, 4)
        self._store(endurance.judge(times))
        self.widget._config.system.dma_bandwidth_gib_s = 4.9
        self.assertIn("not run for these settings", self.test.status(dark=True)[0])

    def test_the_text_names_the_failure_to_keep_up(self) -> None:
        times = EnduranceTimes([0.2] * 16 + [0.8] * 24, 0.6, 1_000_000_000, 0.6, 0.0, 4)  # type: ignore[arg-type]
        text = endurance_test.describe(endurance.judge(times))
        self.assertIn("cannot sustain", text)
        self.assertIn("fell behind after 24 ensembles", text)
        # A backlog that grows with the run is no ring depth.
        self.assertNotIn("receive buffers", text)
        self.assertNotIn("overruns", text)

    def test_it_cannot_start_while_acquiring(self) -> None:
        self.widget._run_button_state = "running"
        self.assertEqual(self.test.blocked_reason(), "Stop the acquisition first.")

    def test_it_needs_a_storage_folder(self) -> None:
        self.widget._metadata_panel._storage_edit.text.return_value = ""
        self.assertEqual(self.test.blocked_reason(), "Choose a storage folder first.")

    def test_it_needs_the_echoframe_and_vantage_folders(self) -> None:
        self.widget._config.system.echoframe_mex_root = " "
        self.assertIn("EchoFrame", self.test.blocked_reason() or "")
        self.widget._config.system.echoframe_mex_root = "/ef"
        self.widget._config.system.vantage_root = ""
        self.assertIn("Vantage", self.test.blocked_reason() or "")

    def test_its_lines_reach_the_log_pane_without_an_acquisition(self) -> None:
        self.test._log("measuring.")
        self.app.processEvents()
        self.assertIn("System test: measuring.", self.widget._log_text.toPlainText())

    def test_a_blocked_start_shows_why(self) -> None:
        self.widget._run_button_state = "running"
        self.test.toggle()
        self.assertFalse(self.test.running)
        self.assertIn("Stop the acquisition first.", self.test.status(dark=False)[0])

    def _run(self, side_effect: object) -> None:
        with (
            patch.object(
                endurance_test.worker_helpers,
                "build_worker_config",
                return_value={"probeName": "L22-14v"},
            ),
            patch.object(endurance_run, "run_worker", side_effect=side_effect),
        ):
            self.test.toggle()
            self.assertTrue(self.test.running)
            deadline = time.monotonic() + 10
            while self.test.running and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)

    def test_a_finished_run_is_judged_and_remembered(self) -> None:
        self._run(lambda *args, **kwargs: RESULT)
        self.assertFalse(self.test.running)
        self.assertIn("can run this sequence", self.test.status(dark=True)[0])

    def test_progress_bar_tracks_worker_ensembles(self) -> None:
        """Use a busy bar during startup, then real progress until completion."""
        group = PreflightGroup()
        self.addCleanup(group.deleteLater)
        bar = group._test_progress
        states: list[tuple[bool, int, int]] = []

        def render() -> None:
            """Record the bar state on each GUI update."""
            status, details = self.test.status(dark=False)
            group.set_endurance(
                status,
                self.test.button_text(),
                details=details,
                busy=self.test.running,
                progress=self.test.progress,
            )
            states.append((bar.isHidden(), bar.maximum(), bar.value()))

        def fake(
            _config: object, *, on_line: Callable[[str], None], **_: object
        ) -> dict:
            """Send the same progress lines as the MATLAB benchmark."""
            on_line("[endurance] Progress: 0/24")
            on_line("[endurance] Progress: 12/24")
            on_line("[endurance] Progress: 24/24")
            return RESULT

        self.test.changed.connect(render)
        self._run(fake)
        self.assertEqual(states[0][:2], (False, 0))
        self.assertEqual(states[1:4], [(False, 24, n) for n in (0, 12, 24)])
        self.assertTrue(states[-1][0])

    def test_the_worker_gets_the_streams_and_the_folder(self) -> None:
        seen: dict[str, object] = {}

        def fake(config: dict[str, object], **_: object) -> dict[str, object]:
            seen.update(config)
            return RESULT

        self._run(fake)
        self.assertEqual(seen["samplingMode"], "BS100BW")
        self.assertEqual(seen["storagePath"], str(self.folder))
        self.assertTrue(seen["saveRF"])
        self.assertEqual(seen["enduranceGiB"], endurance_run.DEFAULT_ENDURANCE_GIB)
        self.assertEqual(seen["maxSeconds"], endurance_run.MAX_TEST_S)

    def test_a_failed_run_shows_the_first_line_of_the_error(self) -> None:
        def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError(
                "The benchmark did not finish (exit code 1).\nMATLAB said no"
            )

        self._run(boom)
        text, _ = self.test.status(dark=False)
        self.assertIn("System test failed", text)
        self.assertIn("did not finish", text)
        self.assertNotIn("MATLAB said no", text)

    def test_the_error_is_only_shown_for_the_settings_it_was_for(self) -> None:
        def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("cancelled")

        self._run(boom)
        self.sequence_panel.acquisition_inputs.return_value = INPUTS.__class__(
            **{**INPUTS.__dict__, "n_repeats": 200}
        )
        self.assertIn("not run for these settings", self.test.status(dark=True)[0])
        self.sequence_panel.acquisition_inputs.return_value = INPUTS
        self.assertIn("System test failed", self.test.status(dark=True)[0])


if __name__ == "__main__":
    unittest.main()
