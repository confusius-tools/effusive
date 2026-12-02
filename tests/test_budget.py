"""Tests for the pre-flight budget of an acquisition."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from effusive import budget
from effusive.budget import AcquisitionInputs, SystemResources

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures" / "budget_from_matlab.json").read_text()
)

# The default acquisition: L22-14v at 15.6 MHz, 30 angles, 300 repeats, 12 mm, 12 GB GPU.
DEFAULT = AcquisitionInputs(
    frequency_mhz=15.625,
    sampling_mode="BS100BW",
    n_transmissions=30,
    n_repeats=300,
    txrx_period_us=67,
    depth_mm=12.0,
    sound_speed_m_s=1510.0,
)
ROOMY = SystemResources(
    host_ram_bytes=64 * 10**9, gpu_free_bytes=10 * 10**9, gpu_total_bytes=12 * 10**9
)


def _keys(result: budget.AcquisitionBudget, severity: str) -> set[str]:
    return {f.key for f in result.findings if f.severity == severity}


@pytest.mark.parametrize("case", FIXTURES["receive"])
def test_samples_per_event_match_matlab(case: dict) -> None:
    """`configureReceiveSpec` and the Python arithmetic agree on every case."""
    n_samples = budget.rf_samples_per_event(
        case["frequency_mhz"],
        case["mode"],
        case["depth_mm"],
        case["sound_speed_m_s"],
    )
    assert n_samples == case["n_samples"]
    assert n_samples // 2 == case["n_samples_iq"]


@pytest.mark.parametrize("case", FIXTURES["gpu"])
def test_gpu_breakdown_matches_echoframe(case: dict) -> None:
    """The port gives the buffers that `check_gpu_memory_fit` gives."""
    breakdown = budget.gpu_breakdown(
        case["n_samples_iq"],
        budget.N_CHANNELS,
        case["n_transmissions"],
        case["n_repeats"],
        case["nz"],
        case["nx"],
        case["n_repeats"],
        case["n_repeats"],
    )
    assert breakdown == pytest.approx(case["breakdown"])
    assert sum(breakdown.values()) * budget.GPU_SAFETY_FACTOR == pytest.approx(
        case["estimated_bytes"]
    )


def test_the_default_acquisition_is_the_one_in_the_notes() -> None:
    result = budget.compute_acquisition_budget(DEFAULT, ROOMY)
    assert result.n_samples == 512
    assert (result.nz, result.nx) == (256, 256)
    assert result.rf_ensemble_bytes == 1_179_648_000
    assert result.bf_ensemble_bytes == 157_286_400
    assert result.pdi_ensemble_bytes == 262_144
    assert result.time_tag_ensemble_bytes == 72_000
    assert result.ensemble_period_s == pytest.approx(0.603)
    assert result.rf_rate_bytes_s == pytest.approx(1.956e9, rel=1e-3)
    assert result.status == "ok"


def test_the_grid_padding_sets_the_beamformed_size() -> None:
    padded = budget.compute_acquisition_budget(DEFAULT, ROOMY)
    unpadded = budget.compute_acquisition_budget(
        replace(DEFAULT, extra_voxels_x=0), ROOMY
    )
    assert unpadded.nx == 128
    assert unpadded.bf_ensemble_bytes * 2 == padded.bf_ensemble_bytes


def test_recorded_streams_set_the_saved_rate() -> None:
    everything = budget.compute_acquisition_budget(DEFAULT, ROOMY)
    no_rf = budget.compute_acquisition_budget(replace(DEFAULT, save_rf=False), ROOMY)
    nothing = budget.compute_acquisition_budget(
        replace(
            DEFAULT,
            save_rf=False,
            save_bf=False,
            save_pdi=False,
            save_time_tags=False,
        ),
        ROOMY,
    )
    assert everything.saved_rate_bytes_s > no_rf.saved_rate_bytes_s > 0
    assert nothing.saved_rate_bytes_s == 0
    # The hardware makes the same RF whatever is recorded.
    assert everything.rf_rate_bytes_s == nothing.rf_rate_bytes_s


def test_the_rate_line_names_the_recorded_streams() -> None:
    def rate_line(**flags: bool) -> str:
        result = budget.compute_acquisition_budget(replace(DEFAULT, **flags), ROOMY)
        return next(f.message for f in result.findings if f.key == "rate")

    assert "Recording RF, beamformed IQ, power Doppler, timestamps writes" in rate_line()
    assert "Recording beamformed IQ, power Doppler, timestamps writes" in rate_line(
        save_rf=False
    )
    nothing = rate_line(
        save_rf=False, save_bf=False, save_pdi=False, save_time_tags=False
    )
    assert "No stream is selected for recording." in nothing


def test_an_ensemble_above_two_gibibytes_is_an_error() -> None:
    result = budget.compute_acquisition_budget(replace(DEFAULT, n_repeats=600), ROOMY)
    assert "super_frame" in _keys(result, "error")
    assert result.status == "error"


def test_an_ensemble_close_to_the_limit_is_a_warning() -> None:
    # 540 repeats is 2.12 GB, 99% of 2 GiB.
    result = budget.compute_acquisition_budget(replace(DEFAULT, n_repeats=540), ROOMY)
    assert "super_frame" in _keys(result, "warning")
    assert "super_frame" not in _keys(result, "error")


def test_a_write_queue_deeper_than_the_ring_is_an_error() -> None:
    deeper = replace(DEFAULT, rf_queue_depth=8)
    assert "queue" in _keys(budget.compute_acquisition_budget(deeper, ROOMY), "error")
    equal = replace(DEFAULT, rf_queue_depth=4)
    assert "queue" not in _keys(budget.compute_acquisition_budget(equal, ROOMY), "error")


def test_a_period_shorter_than_the_round_trip_is_an_error() -> None:
    result = budget.compute_acquisition_budget(replace(DEFAULT, txrx_period_us=10), ROOMY)
    assert "period" in _keys(result, "error")


def test_host_memory_warns_above_half_and_fails_above_four_fifths() -> None:
    # The ring and the BF slots pin 5.35 GB.
    ring = budget.compute_acquisition_budget(DEFAULT, ROOMY).host_ring_bytes
    assert ring == 4 * 1_179_648_000 + 4 * 157_286_400

    def status(host_gb: float) -> tuple[set[str], set[str]]:
        resources = replace(ROOMY, host_ram_bytes=int(host_gb * 1e9))
        result = budget.compute_acquisition_budget(DEFAULT, resources)
        return _keys(result, "warning"), _keys(result, "error")

    assert status(64) == (set(), set())
    assert status(9)[0] == {"host_ram"}  # 59%.
    assert status(6)[1] == {"host_ram"}  # 89%.


def test_the_bf_slots_are_pinned_only_when_beamformed_data_is_saved() -> None:
    saved = budget.compute_acquisition_budget(DEFAULT, ROOMY)
    skipped = budget.compute_acquisition_budget(replace(DEFAULT, save_bf=False), ROOMY)
    assert saved.host_ring_bytes - skipped.host_ring_bytes == 4 * 157_286_400


def test_gpu_memory_fails_when_the_estimate_does_not_fit() -> None:
    # The default needs 6.66 GB, headroom included.
    def keys(free_gb: float | None) -> tuple[set[str], set[str], set[str]]:
        resources = replace(
            ROOMY, gpu_free_bytes=None if free_gb is None else int(free_gb * 1e9)
        )
        result = budget.compute_acquisition_budget(DEFAULT, resources)
        return _keys(result, "error"), _keys(result, "warning"), _keys(result, "info")

    assert keys(5.0)[0] == {"gpu"}
    assert keys(7.5)[1] == {"gpu"}  # 89% of the free memory.
    assert "gpu" not in keys(10.0)[0] | keys(10.0)[1]
    assert "gpu" in keys(None)[2]  # Not read, so not checked, and said so.


def test_checks_that_need_the_machine_are_skipped_when_it_is_unknown() -> None:
    result = budget.compute_acquisition_budget(DEFAULT)
    assert _keys(result, "error") == set()
    assert result.status == "ok"


def test_the_findings_come_with_errors_first() -> None:
    result = budget.compute_acquisition_budget(
        replace(DEFAULT, n_repeats=600, txrx_period_us=10), ROOMY
    )
    severities = [f.severity for f in result.findings]
    assert severities == sorted(
        severities, key=("error", "warning", "info").index
    )
    assert severities[0] == "error"


def test_the_default_sampling_mode_follows_the_probe() -> None:
    assert budget.default_sampling_mode("L35-16vX") == "BS67BW"
    assert budget.default_sampling_mode("L22-14v") == "BS100BW"
    assert budget.default_sampling_mode("MiniProbe") == "BS100BW"


def test_an_unknown_sampling_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="sampling mode"):
        budget.rf_samples_per_event(15.0, "BS999BW", 12.0, 1510.0)


@pytest.mark.parametrize(
    ("n_bytes", "text"), [(1_179_648_000, "1.18 GB"), (157_286_400, "157 MB")]
)
def test_sizes_are_shown_in_gigabytes_or_megabytes(n_bytes: int, text: str) -> None:
    assert budget.format_bytes(n_bytes) == text


class TestRecordingCheck:
    """The drive is checked against the data rate when recording starts."""

    @pytest.fixture
    def result(self) -> budget.AcquisitionBudget:
        return budget.compute_acquisition_budget(DEFAULT, ROOMY)

    def test_a_roomy_drive_is_only_informed(self, result: budget.AcquisitionBudget) -> None:
        findings = budget.check_recording(result, 10 * 10**12)
        assert [f.severity for f in findings] == ["info"]
        assert "min" in findings[0].message or " h " in findings[0].message

    def test_less_than_ten_minutes_is_a_warning(self, result: budget.AcquisitionBudget) -> None:
        rate = result.saved_rate_bytes_s
        findings = budget.check_recording(result, int(rate * 1.1 * 300))
        assert [f.severity for f in findings] == ["warning"]

    def test_less_than_a_minute_is_an_error(self, result: budget.AcquisitionBudget) -> None:
        rate = result.saved_rate_bytes_s
        findings = budget.check_recording(result, int(rate * 1.1 * 30))
        assert [f.severity for f in findings] == ["error"]

    def test_the_margin_counts(self, result: budget.AcquisitionBudget) -> None:
        # Exactly one minute of data without the margin is not a minute with it.
        rate = result.saved_rate_bytes_s
        findings = budget.check_recording(result, int(rate * 60))
        assert [f.severity for f in findings] == ["error"]

    def test_nothing_to_say_without_a_drive_reading_or_a_recorded_stream(
        self, result: budget.AcquisitionBudget
    ) -> None:
        assert budget.check_recording(result, None) == ()
        nothing = budget.compute_acquisition_budget(
            replace(
                DEFAULT,
                save_rf=False,
                save_bf=False,
                save_pdi=False,
                save_time_tags=False,
            ),
            ROOMY,
        )
        assert budget.check_recording(nothing, 1) == ()


def test_the_machine_can_be_asked() -> None:
    """Reading the machine returns numbers or None, and never raises."""
    resources = budget.query_system_resources()
    assert resources.host_ram_bytes is None or resources.host_ram_bytes > 10**8
    assert (resources.gpu_free_bytes is None) == (resources.gpu_total_bytes is None)
