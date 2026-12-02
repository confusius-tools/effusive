"""Tests for the GPU memory probe that checks the pre-flight estimate."""

from __future__ import annotations

from effusive import budget, gpu_probe

GIB = 2**30
MIB = 2**20


def test_apps_are_parsed_to_bytes_by_process() -> None:
    text = "1234, 305\n5678, 8000\n"
    assert gpu_probe.parse_compute_apps(text) == {1234: 305 * MIB, 5678: 8000 * MIB}


def test_unreadable_lines_are_skipped() -> None:
    assert gpu_probe.parse_compute_apps("\nnot, a line\n42, 10\n[N/A], 5\n") == {
        42: 10 * MIB
    }


def test_only_new_processes_count_as_the_worker() -> None:
    samples = [
        (5 * GIB, {1: 1 * GIB}),
        (9 * GIB, {1: 1 * GIB, 7: 4 * GIB}),
        (11 * GIB, {1: 1 * GIB, 7: 6 * GIB}),
        (10 * GIB, {1: 1 * GIB, 7: 5 * GIB}),
    ]
    result = gpu_probe.summarize({1}, 5 * GIB, samples)
    assert result.worker_peak_bytes == 6 * GIB
    assert result.worker_final_bytes == 5 * GIB
    assert result.peak_gpu_bytes == 11 * GIB
    assert result.baseline_gpu_bytes == 5 * GIB


def test_an_empty_probe_is_summarized_without_error() -> None:
    result = gpu_probe.summarize(set(), 3 * GIB, [])
    assert result.worker_peak_bytes == 0
    assert result.peak_gpu_bytes == 3 * GIB


def _inputs() -> budget.AcquisitionInputs:
    return budget.AcquisitionInputs(
        frequency_mhz=15.625,
        sampling_mode="BS100BW",
        n_transmissions=30,
        n_repeats=300,
        txrx_period_us=67,
        depth_mm=12.0,
        sound_speed_m_s=1510.0,
    )


def test_the_estimate_is_the_buffers_and_the_same_with_the_overhead() -> None:
    buffers, with_overhead = gpu_probe.estimate_for(_inputs())
    assert with_overhead == buffers + budget.GPU_CONTEXT_BYTES + budget.GPU_TRANSIENT_BYTES
    assert abs(buffers / GIB - 8.07) < 0.01


def _result(worker_peak: float) -> gpu_probe.ProbeResult:
    return gpu_probe.ProbeResult(
        baseline_gpu_bytes=4 * GIB,
        peak_gpu_bytes=int(4 * GIB + worker_peak),
        worker_peak_bytes=int(worker_peak),
        worker_final_bytes=int(worker_peak),
    )


def test_the_report_says_when_the_estimate_is_too_low() -> None:
    text = gpu_probe.format_report(_result(11 * GIB), 8 * GIB, 10.4 * GIB, 7 * GIB)
    assert "TOO LOW" in text
    assert "11.00 GiB" in text


def test_the_report_says_when_the_estimate_holds() -> None:
    text = gpu_probe.format_report(_result(8.6 * GIB), 8 * GIB, 10.4 * GIB, None)
    assert "estimate is right" in text
    assert "Free before" not in text


def test_the_report_says_when_the_model_counts_too_much() -> None:
    text = gpu_probe.format_report(_result(5 * GIB), 8 * GIB, 10.4 * GIB, None)
    assert "safe side" in text


def test_the_report_notices_when_no_worker_started() -> None:
    text = gpu_probe.format_report(_result(0), 8 * GIB, 10.4 * GIB, None)
    assert "was Run pressed" in text
