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

# The default acquisition: L22-14v at 15.6 MHz, 30 angles, 300 repeats, 12 mm.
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
    host_ram_bytes=64 * 10**9, gpu_free_bytes=24 * 10**9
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
def test_shared_gpu_buffers_match_echoframe_reference(case: dict) -> None:
    """Match the original estimate for buffers it modeled correctly."""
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
    for key in ("rfPadded", "rfFourier", "bf", "delayIndices", "interpWeights", "pdi"):
        assert breakdown[key] == case["breakdown"][key]


def test_gpu_breakdown_counts_rf_formatter_and_pdi_scratch() -> None:
    """Count the device copies present in the reported L22-14v initialization."""
    buffers = budget.gpu_breakdown(256, 128, 30, 300, 256, 256, 300, 300)
    assert buffers["rfRaw"] == 1_179_648_000
    assert buffers["rfFormatted"] == 2_359_296_000
    assert buffers["pdiReconstructed"] == 157_286_400
    assert buffers["pdiAbsolute"] == 78_643_200
    assert buffers["covariance"] == 2_160_000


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


def test_an_ensemble_above_two_gibibytes_is_an_error() -> None:
    result = budget.compute_acquisition_budget(replace(DEFAULT, n_repeats=600), ROOMY)
    assert "super_frame" in _keys(result, "error")
    assert result.status == "error"


def test_an_ensemble_close_to_the_limit_is_a_warning() -> None:
    # 540 repeats is 1.98 GiB, 99% of 2 GiB.
    result = budget.compute_acquisition_budget(replace(DEFAULT, n_repeats=540), ROOMY)
    warning = next(f for f in result.findings if f.key == "super_frame")
    assert warning.severity == "warning"
    assert "1.98 GiB is near the 2 GiB" in warning.message


def test_a_write_queue_deeper_than_the_ring_is_an_error() -> None:
    deeper = replace(DEFAULT, rf_queue_depth=8)
    assert "queue" in _keys(budget.compute_acquisition_budget(deeper, ROOMY), "error")
    # The default ensemble gets a ring of 2, so a queue of 3 is already too deep.
    assert "queue" in _keys(
        budget.compute_acquisition_budget(replace(DEFAULT, rf_queue_depth=3), ROOMY),
        "error",
    )
    equal = replace(DEFAULT, rf_queue_depth=2)
    assert "queue" not in _keys(budget.compute_acquisition_budget(equal, ROOMY), "error")


def test_a_period_shorter_than_the_round_trip_is_an_error() -> None:
    result = budget.compute_acquisition_budget(replace(DEFAULT, txrx_period_us=10), ROOMY)
    assert "period" in _keys(result, "error")


def test_host_memory_warns_above_half_and_fails_above_four_fifths() -> None:
    # The ring and the BF slots pin 2.67 GB.
    ring = budget.compute_acquisition_budget(DEFAULT, ROOMY).host_ring_bytes
    assert ring == 2 * 1_179_648_000 + 2 * 157_286_400

    def status(host_gb: float) -> tuple[set[str], set[str]]:
        resources = replace(ROOMY, host_ram_bytes=int(host_gb * 1e9))
        result = budget.compute_acquisition_budget(DEFAULT, resources)
        return _keys(result, "warning"), _keys(result, "error")

    assert status(64) == (set(), set())
    assert status(4.5)[0] == {"host_ram"}  # 59%.
    assert status(3)[1] == {"host_ram"}  # 89%.


def test_the_bf_slots_are_pinned_only_when_beamformed_data_is_saved() -> None:
    saved = budget.compute_acquisition_budget(DEFAULT, ROOMY)
    skipped = budget.compute_acquisition_budget(replace(DEFAULT, save_bf=False), ROOMY)
    # Two buffers: four would pass the 4 GiB receive buffer limit, and VSX refuses three.
    assert saved.host_ring_bytes - skipped.host_ring_bytes == 2 * 157_286_400


def test_gpu_memory_fails_when_the_estimate_does_not_fit() -> None:
    # The default needs 8.07 GiB of buffers and 0.95 GiB of context and allowance,
    # 9.0 GiB or 9.68 GB in all.
    def keys(free_gb: float | None) -> tuple[set[str], set[str], set[str]]:
        resources = replace(
            ROOMY, gpu_free_bytes=None if free_gb is None else int(free_gb * 1e9)
        )
        result = budget.compute_acquisition_budget(DEFAULT, resources)
        return _keys(result, "error"), _keys(result, "warning"), _keys(result, "info")

    assert keys(9.3)[0] == {"gpu"}  # The previous estimate cleared this much VRAM.
    assert keys(11.0)[1] == {"gpu"}  # 88% of the free memory.
    assert "gpu" not in keys(16.0)[0] | keys(16.0)[1]
    assert "gpu" in keys(None)[2]  # Not read, so not checked, and said so.


# Memory EchoFrame's MEX held after `init`, read from `nvidia-smi` per process, on an
# RTX 5070 with the effusive default of 256 IQ samples, 128 channels and a 256 x 256
# grid. Measured with `python -m effusive.gpu_probe`'s method; see the roadmap.
MEASURED_GPU_MIB = [
    (1, 16, 436),
    (5, 100, 996),
    (10, 100, 1432),
    (15, 150, 2608),
    (20, 200, 4212),
    (30, 200, 5964),
    (30, 250, 7362),
]


@pytest.mark.parametrize(("angles", "repeats", "measured_mib"), MEASURED_GPU_MIB)
def test_the_gpu_estimate_matches_what_was_measured(
    angles: int, repeats: int, measured_mib: int
) -> None:
    buffers = sum(
        budget.gpu_breakdown(256, 128, angles, repeats, 256, 256, repeats, repeats).values()
    )
    measured = measured_mib * 2**20
    # The buffers and the CUDA context are what the worker holds, to within 64 MiB.
    assert (buffers + budget.GPU_CONTEXT_BYTES) == pytest.approx(
        measured, abs=64 * 2**20
    )
    # The estimate the check uses is never below what was held.
    estimate = buffers + budget.GPU_CONTEXT_BYTES + budget.GPU_TRANSIENT_BYTES
    assert estimate >= measured


def test_the_old_estimate_would_have_missed_the_measured_memory() -> None:
    # EchoFrame's check_gpu_memory_fit counted 3.98 GiB at 30 x 250, and the worker
    # held 7.19 GiB.
    old = budget.gpu_breakdown(256, 128, 30, 250, 256, 256, 250, 250)
    counted = sum(
        old[key]
        for key in ("rfPadded", "rfFourier", "bf", "delayIndices", "interpWeights", "pdi")
    ) + round(old["rfPadded"] * 0.1)
    assert counted < 0.6 * 7362 * 2**20


def test_checks_that_need_the_machine_are_skipped_when_it_is_unknown() -> None:
    result = budget.compute_acquisition_budget(DEFAULT)
    assert _keys(result, "error") == set()
    assert result.status == "ok"


def _with_dma(gib_s: float | None) -> SystemResources:
    return replace(
        ROOMY, dma_bandwidth_bytes_s=None if gib_s is None else gib_s * 2**30
    )


def test_the_dma_utilization_is_the_rf_rate_over_the_link() -> None:
    result = budget.compute_acquisition_budget(DEFAULT, _with_dma(6.0))
    # 1.10 GiB every 0.603 s is 1.82 GiB/s, 30% of 6 GiB/s.
    assert result.dma_utilization == pytest.approx(1_179_648_000 / 0.603 / (6 * 2**30))
    assert result.dma_utilization == pytest.approx(0.3036, abs=1e-3)
    # The DMA of one ensemble runs in the background: it is the time a frame is held.
    assert result.dma_seconds == pytest.approx(1_179_648_000 / (6 * 2**30))
    assert "dma" not in {f.key for f in result.findings}


def test_without_a_dma_bandwidth_nothing_is_said_about_it() -> None:
    result = budget.compute_acquisition_budget(DEFAULT, _with_dma(None))
    assert result.dma_utilization is None
    assert result.dma_seconds is None
    assert "dma" not in {f.key for f in result.findings}


def test_a_dma_link_above_70_percent_warns_and_above_95_fails() -> None:
    # The default needs 1.82 GiB/s.
    warn = budget.compute_acquisition_budget(DEFAULT, _with_dma(2.4))  # 76%
    assert _keys(warn, "warning") == {"dma"}
    message = next(f.message for f in warn.findings if f.key == "dma")
    assert "1.82 GiB/s of the 2.40 GiB/s link (76%)" in message
    fail = budget.compute_acquisition_budget(DEFAULT, _with_dma(1.8))  # 101%
    assert _keys(fail, "error") == {"dma"}
    assert "cannot move it to the host" in next(
        f.message for f in fail.errors if f.key == "dma"
    )
    between = budget.compute_acquisition_budget(DEFAULT, _with_dma(2.0))  # 91%
    assert _keys(between, "error") == set()
    assert _keys(between, "warning") == {"dma"}


def test_halving_the_link_for_a_split_adapter_doubles_the_utilization() -> None:
    # The 260-D adapter splits the lanes for a 128-channel array. At the default
    # sequence that is 61%, which is still below the warning.
    full = budget.compute_acquisition_budget(DEFAULT, _with_dma(6.0))
    split = budget.compute_acquisition_budget(DEFAULT, _with_dma(3.0))
    assert split.dma_utilization == pytest.approx(2 * full.dma_utilization)
    assert "dma" not in {f.key for f in split.findings}


def test_the_dma_figures_are_there_while_running_but_the_startup_checks_are_not() -> None:
    running = budget.compute_acquisition_budget(
        DEFAULT, _with_dma(1.8), check_startup=False
    )
    assert running.dma_utilization is not None
    assert running.findings == ()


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
    ("n_bytes", "text"),
    [
        (1_179_648_000, "1.10 GiB"),
        (157_286_400, "150 MiB"),
        (554_000, "541 KiB"),
        (12, "12 B"),
        (2**30, "1.00 GiB"),
        (3 * 2**40, "3.00 TiB"),
    ],
)
def test_sizes_are_shown_in_binary_units(n_bytes: int, text: str) -> None:
    assert budget.format_bytes(n_bytes) == text


def test_no_decimal_unit_is_ever_shown() -> None:
    # One convention everywhere, so no message mixes GB with GiB.
    for n_bytes in (5, 5e3, 5e6, 5e9, 5e12, 5e15):
        assert not any(
            unit in budget.format_bytes(n_bytes) for unit in (" GB", " MB", " kB", " TB")
        )


@pytest.mark.parametrize("case", FIXTURES["receive"])
def test_acquired_depth_matches_matlab(case: dict) -> None:
    """The deeper window VSX acquires is the one `configureReceiveSpec` reports."""
    reached = budget.acquired_depth_mm(
        case["frequency_mhz"], case["mode"], case["depth_mm"], case["sound_speed_m_s"]
    )
    assert reached == pytest.approx(case["actual_end_depth_mm"], abs=1e-9)
    assert reached >= case["depth_mm"]


@pytest.mark.parametrize("case", FIXTURES["receive"])
def test_a_block_is_the_depth_of_128_samples(case: dict) -> None:
    """Whole blocks are the depths `configureReceiveSpec` acquires."""
    block = budget.depth_block_mm(
        case["frequency_mhz"], case["mode"], case["sound_speed_m_s"]
    )
    n_blocks = case["n_samples"] // 128
    assert n_blocks * block == pytest.approx(case["actual_end_depth_mm"], abs=1e-9)
    assert budget.depth_blocks(case["depth_mm"], block) == n_blocks
    # A depth on a block boundary, as the depth control gives, stays in its block.
    assert budget.depth_blocks(n_blocks * block, block) == n_blocks
    assert (
        budget.rf_samples_per_event(
            case["frequency_mhz"], case["mode"], n_blocks * block, case["sound_speed_m_s"]
        )
        == case["n_samples"]
    )


@pytest.mark.parametrize("mode_and_frequency", [("BS100BW", 15.625), ("BS67BW", 28.0)])
@pytest.mark.parametrize("sound_speed", [1480.0, 1510.0, 1540.0])
def test_the_depth_cap_keeps_the_receive_window_inside_the_period(
    mode_and_frequency: tuple[str, float], sound_speed: float
) -> None:
    mode, frequency = mode_and_frequency
    block = budget.depth_block_mm(frequency, mode, sound_speed)
    delay = budget.echo_delay_us("L22-14v")
    for period_us in range(10, 1001, 3):
        n_blocks = budget.max_depth_blocks(period_us, block, sound_speed, delay, 50.0)
        window_us = 2 * n_blocks * block * 1e-3 / sound_speed * 1e6 + delay
        # Unless even one block does not fit.
        assert n_blocks == 1 or window_us <= period_us + 1e-6, (period_us, n_blocks)
        # One block more does not fit, unless the control's ceiling stops it.
        if (n_blocks + 1) * block <= 50.0:
            deeper = budget.txrx_timing.min_txrx_period_us(
                (n_blocks + 1) * block, sound_speed, delay
            )
            assert deeper > period_us, (period_us, n_blocks)


@pytest.mark.parametrize("period_us", [20, 67, 100, 250])
def test_the_depth_cap_keeps_the_rf_inside_the_dma_link(period_us: int) -> None:
    block = budget.depth_block_mm(15.625, "BS100BW", 1510.0)
    link = 6 * 1024**3
    n_blocks = budget.max_depth_blocks(period_us, block, 1510.0, 0.0, 200.0, link)

    def dma_errors(blocks: int) -> bool:
        inputs = budget.AcquisitionInputs(
            frequency_mhz=15.625,
            sampling_mode="BS100BW",
            n_transmissions=1,
            n_repeats=1,
            txrx_period_us=period_us,
            depth_mm=blocks * block,
            sound_speed_m_s=1510.0,
        )
        resources = budget.SystemResources(dma_bandwidth_bytes_s=link)
        findings = budget.compute_acquisition_budget(inputs, resources).findings
        return any(f.key == "dma" and f.severity == "error" for f in findings)

    assert not dma_errors(n_blocks)
    # With 128 channels at BS100BW, the link binds before the timing at every rate.
    assert dma_errors(n_blocks + 1)


def test_the_echo_delay_lengthens_the_shortest_period() -> None:
    # 12.37 mm at 1510 m/s is 16.4 us of flight; the L22-14v lens and pulse add
    # 1.58 us at most.
    assert budget.txrx_timing.min_txrx_period_us(12.36992, 1510.0) == 17
    assert (
        budget.txrx_timing.min_txrx_period_us(
            12.36992, 1510.0, budget.echo_delay_us("L22-14v")
        )
        == 18
    )
    with pytest.raises(ValueError, match="Unknown probe"):
        budget.echo_delay_us("L7-4")


def test_a_period_that_fits_the_requested_depth_but_not_the_window_is_an_error() -> None:
    inputs = replace(DEFAULT, depth_mm=50.0, txrx_period_us=67)
    result = budget.compute_acquisition_budget(inputs, ROOMY)
    assert "period" in _keys(result, "error")
    message = next(f.message for f in result.errors if f.key == "period")
    assert "52.6 mm window" in message
    fits = replace(DEFAULT, depth_mm=49.4, txrx_period_us=67)
    assert "period" not in _keys(budget.compute_acquisition_budget(fits, ROOMY), "error")
    # The lens and pulse delay the echo from the end of that window past 67 us.
    delayed = replace(fits, echo_delay_us=budget.echo_delay_us("L22-14v"))
    assert "period" in _keys(budget.compute_acquisition_budget(delayed, ROOMY), "error")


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
    assert resources.gpu_free_bytes is None or resources.gpu_free_bytes >= 0


def test_the_ring_is_shortened_to_stay_within_four_gibibytes() -> None:
    # The default ensemble is 1.18 GB: four stalled the Vantage, and VSX refuses three.
    assert budget.ring_depth(1_179_648_000) == 2
    assert budget.ring_depth(786_432_000) == 4
    assert budget.ring_depth(2**31) == 2
    result = budget.compute_acquisition_budget(DEFAULT, ROOMY)
    assert result.host_ring_bytes <= budget.RECEIVE_BUFFER_LIMIT_BYTES + 2 * 157_286_400


def test_the_budget_carries_the_ring_depth() -> None:
    assert budget.compute_acquisition_budget(DEFAULT, ROOMY).n_buffers == 2
    full = budget.compute_acquisition_budget(replace(DEFAULT, n_repeats=200), ROOMY)
    assert full.n_buffers == 4
