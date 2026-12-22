"""Tests for the DMA link calibration."""

import unittest

from effusive import budget
from effusive.dma_calibration import (
    CALIBRATION_PERIOD_US,
    DmaSample,
    calibration_inputs,
    measure_bandwidth,
    round_down_gib_s,
)

GIB = 2**30


def _samples(
    period_s: float, wait_ms: float, n: int = 40, every: int = 1
) -> list[DmaSample]:
    """Return what the viewer reads of a run with a steady ensemble period."""
    return [
        DmaSample(frame=k, time_s=100.0 + k * period_s, wait_ms=wait_ms)
        for k in range(1, n + 1, every)
    ]


class CalibrationSequenceTests(unittest.TestCase):
    """The calibration asks for more than any Vantage link carries."""

    def test_the_sequence_outruns_the_advertised_link_and_records_nothing(
        self,
    ) -> None:
        for probe, frequency in (("L22-14v", 15.625), ("L35-16vX", 25.0)):
            with self.subTest(probe=probe):
                inputs = calibration_inputs(probe, frequency, 1540.0, 30)
                result = budget.compute_acquisition_budget(inputs)
                # Verasonics advertises 6.6 GB/s, 6.15 GiB/s.
                self.assertGreater(result.rf_rate_bytes_s, 1.15 * 6.15 * GIB)
                self.assertAlmostEqual(result.rf_ensemble_bytes / GIB, 1.0, delta=0.1)
                self.assertEqual(inputs.txrx_period_us, CALIBRATION_PERIOD_US)
                self.assertFalse(result.errors)
                self.assertEqual(result.saved_rate_bytes_s, 0)


class MeasureBandwidthTests(unittest.TestCase):
    """The rate comes from the time tags, and is saved only when the link set it."""

    def test_a_link_bound_run_gives_its_rate(self) -> None:
        # Zettabyte: a 1.65 GiB ensemble every 333 ms, with MATLAB waiting 94 ms.
        result = measure_bandwidth(_samples(0.333, 94.0), int(1.65 * GIB), 0.3015)
        self.assertEqual(result.verdict, "measured")
        assert result.bandwidth_bytes_s is not None
        self.assertAlmostEqual(result.bandwidth_bytes_s / GIB, 4.95, places=2)
        self.assertIn("36 ensembles", result.message)
        self.assertIn("333.0 ms each, 301.5 ms nominal", result.message)
        self.assertIn("waiting 94 ms", result.message)

    def test_missed_frames_do_not_change_the_rate(self) -> None:
        every = measure_bandwidth(_samples(0.333, 94.0), GIB, 0.3)
        some = measure_bandwidth(_samples(0.333, 94.0, every=3), GIB, 0.3)
        assert every.bandwidth_bytes_s and some.bandwidth_bytes_s
        self.assertAlmostEqual(every.bandwidth_bytes_s, some.bandwidth_bytes_s)

    def test_the_ring_filling_up_is_left_out(self) -> None:
        samples = [DmaSample(1, 100.0, 0.0), DmaSample(2, 100.1, 0.0)]
        samples += _samples(0.333, 94.0)[3:]
        result = measure_bandwidth(samples, GIB, 0.3)
        assert result.bandwidth_bytes_s is not None
        self.assertAlmostEqual(result.bandwidth_bytes_s / GIB, 1 / 0.333)

    def test_a_link_faster_than_asked_gives_a_lower_bound(self) -> None:
        result = measure_bandwidth(_samples(0.3, 50.0), GIB, 0.3)
        self.assertEqual(result.verdict, "link_faster")
        self.assertIn("at least", result.message)

    def test_a_gpu_that_never_waits_gives_a_lower_bound(self) -> None:
        result = measure_bandwidth(_samples(0.4, 1.0), GIB, 0.3)
        self.assertEqual(result.verdict, "gpu_bound")
        self.assertIn("Processing", result.message)

    def test_too_few_ensembles_fail(self) -> None:
        result = measure_bandwidth(_samples(0.333, 94.0, n=8), GIB, 0.3)
        self.assertEqual(result.verdict, "failed")
        self.assertIsNone(result.bandwidth_bytes_s)

    def test_time_tags_going_backwards_fail(self) -> None:
        samples = [DmaSample(k, 200.0 - k, 50.0) for k in range(4, 30)]
        self.assertEqual(measure_bandwidth(samples, GIB, 0.3).verdict, "failed")

    def test_the_setting_never_rounds_up(self) -> None:
        self.assertEqual(round_down_gib_s(4.9599 * GIB), 4.95)


if __name__ == "__main__":
    unittest.main()
