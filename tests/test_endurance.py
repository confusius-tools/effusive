"""Tests for the endurance verdict, the ring replay and the cache."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from effusive import endurance, endurance_run
from effusive.endurance import EnduranceCache, EnduranceTimes

PERIOD_S = 0.6
BYTES = 1_000_000_000
NEED = BYTES / PERIOD_S


def _times(service: list[float], **overrides: object) -> EnduranceTimes:
    base = EnduranceTimes(
        service_s=tuple(service),
        write_latency_s=0.0,
        bytes_per_ensemble=BYTES,
        period_s=PERIOD_S,
        dma_s=0.0,
        n_buffers=4,
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


class TestRingReplay:
    def test_a_fast_writer_needs_two_slots_and_never_overruns(self) -> None:
        # One slot is being filled while the previous ensemble is still processed.
        replay = endurance.replay_ring([0.1] * 20, 0.0, PERIOD_S, 0.0, 4)
        assert replay.overruns == 0
        assert replay.required_buffers == 2
        assert replay.stable

    def test_the_dma_and_the_write_lengthen_how_long_a_slot_is_held(self) -> None:
        replay = endurance.replay_ring([0.1] * 20, 0.2, PERIOD_S, 0.15, 4)
        # Acquisition, then the DMA, the processing and the write.
        assert replay.lifetime_max_s == pytest.approx(PERIOD_S + 0.15 + 0.1 + 0.2)

    def test_a_long_write_holds_several_slots(self) -> None:
        # Held for 2.2 s, which is 3.7 periods: three older slots and the new one.
        replay = endurance.replay_ring([0.1] * 20, 1.5, PERIOD_S, 0.0, 8)
        assert replay.required_buffers == 4

    def test_a_ring_too_shallow_for_the_write_overruns(self) -> None:
        # Held for 2.4 s, exactly four periods, so a fifth slot is needed.
        replay = endurance.replay_ring([0.3] * 20, 1.5, PERIOD_S, 0.0, 4)
        assert replay.overruns > 0

    def test_a_processing_time_above_the_period_is_not_stable(self) -> None:
        replay = endurance.replay_ring([0.9] * 40, 0.0, PERIOD_S, 0.0, 4)
        assert not replay.stable
        assert replay.lateness_max_s > 5

    def test_a_single_stall_is_absorbed_by_the_ring(self) -> None:
        service = [0.1] * 20
        service[5] = 1.0
        replay = endurance.replay_ring(service, 0.0, PERIOD_S, 0.0, 4)
        assert replay.overruns == 0
        assert replay.stable

    def test_a_stall_longer_than_the_ring_can_hide_overruns(self) -> None:
        service = [0.1] * 20
        service[5] = 4.0
        replay = endurance.replay_ring(service, 0.0, PERIOD_S, 0.0, 4)
        assert replay.overruns > 0

    def test_nothing_to_replay_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="no service times"):
            endurance.replay_ring([], 0.0, PERIOD_S, 0.0, 4)


class TestVerdict:
    def test_well_ahead_of_the_need_is_sustainable(self) -> None:
        result = endurance.judge(_times([0.3] * 40))
        assert result.verdict == "sustainable"
        assert result.margin == pytest.approx(PERIOD_S / 0.3)
        assert result.need_bytes_s == pytest.approx(NEED)

    def test_less_than_a_quarter_to_spare_is_marginal(self) -> None:
        result = endurance.judge(_times([0.52] * 40))
        assert 1 < result.margin < 1.25
        assert result.verdict == "marginal"

    def test_a_full_ring_is_marginal(self) -> None:
        result = endurance.judge(_times([0.3] * 40, write_latency_s=1.2))
        assert result.replay.required_buffers == 4
        assert result.verdict == "marginal"

    def test_below_the_need_after_keeping_up_is_not_sustainable_and_says_when(
        self,
    ) -> None:
        # A drive cache absorbs the start, then the drive settles slower.
        result = endurance.judge(_times([0.2] * 16 + [0.8] * 24))
        assert result.verdict == "not_sustainable"
        assert result.turned_at == 24

    def test_never_keeping_up_does_not_fit(self) -> None:
        result = endurance.judge(_times([0.9] * 40))
        assert result.verdict == "does_not_fit"
        assert result.turned_at is None

    def test_an_overrun_in_the_settled_part_is_not_sustainable(self) -> None:
        result = endurance.judge(_times([0.3] * 40, write_latency_s=1.5))
        assert result.replay.overruns > 0
        assert result.verdict == "not_sustainable"

    def test_the_settled_rate_ignores_the_burst_at_the_start(self) -> None:
        result = endurance.judge(_times([0.05] * 20 + [0.5] * 20))
        assert result.settled_bytes_s == pytest.approx(BYTES / 0.5)

    def test_no_ensembles_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="no measured ensembles"):
            endurance.judge(_times([]))


class TestCache:
    @staticmethod
    def _verdict() -> endurance.EnduranceVerdict:
        return endurance.judge(_times([0.3] * 40))

    def test_a_stored_verdict_comes_back(self, tmp_path: Path) -> None:
        cache = EnduranceCache(tmp_path / "cache.json")
        cache.store("k", self._verdict(), free_bytes=1000, now=100.0)
        found = cache.lookup("k", free_bytes=1000, now=200.0)
        assert found is not None
        assert found.verdict == self._verdict()
        assert found.measured_at == 100.0

    def test_an_unknown_key_is_not_found(self, tmp_path: Path) -> None:
        assert EnduranceCache(tmp_path / "cache.json").lookup("k", 1000) is None

    def test_an_old_verdict_is_not_trusted(self, tmp_path: Path) -> None:
        cache = EnduranceCache(tmp_path / "cache.json")
        cache.store("k", self._verdict(), free_bytes=1000, now=0.0)
        late = endurance.CACHE_MAX_AGE_S + 1
        assert cache.lookup("k", free_bytes=1000, now=late) is None

    def test_a_much_fuller_drive_invalidates_it(self, tmp_path: Path) -> None:
        cache = EnduranceCache(tmp_path / "cache.json")
        cache.store("k", self._verdict(), free_bytes=1000, now=0.0)
        assert cache.lookup("k", free_bytes=600, now=1.0) is None
        assert cache.lookup("k", free_bytes=900, now=1.0) is not None

    def test_a_damaged_file_is_treated_as_empty(self, tmp_path: Path) -> None:
        path = tmp_path / "cache.json"
        path.write_text("{not json")
        assert EnduranceCache(path).lookup("k", 1000) is None

    def test_the_signature_changes_with_the_sequence_and_the_drive(
        self, tmp_path: Path
    ) -> None:
        one = endurance.signature({"nRepeats": 300}, tmp_path)
        assert one == endurance.signature({"nRepeats": 300}, tmp_path)
        assert one != endurance.signature({"nRepeats": 200}, tmp_path)


class TestRun:
    RESULT = {
        "serviceS": [0.3, 0.31, 0.29],
        "writeLatencyS": 0.6,
        "bytesPerEnsemble": 891_599_744,
        "rfBytes": 786_432_000,
        "periodS": 0.402,
        "nBuffers": 4,
    }

    def test_the_dma_time_is_the_rf_over_the_link(self) -> None:
        times = endurance_run.times_from_result(self.RESULT, 6 * 2**30)
        assert times.dma_s == pytest.approx(786_432_000 / (6 * 2**30))
        assert times.service_s == (0.3, 0.31, 0.29)
        assert times.n_buffers == 4

    def test_a_single_ensemble_is_a_number_not_a_list(self) -> None:
        times = endurance_run.times_from_result(
            {**self.RESULT, "serviceS": 0.3}, 6 * 2**30
        )
        assert times.service_s == (0.3,)

    def test_a_missing_field_says_which(self) -> None:
        incomplete = {k: v for k, v in self.RESULT.items() if k != "periodS"}
        with pytest.raises(ValueError, match="periodS"):
            endurance_run.times_from_result(incomplete, 6 * 2**30)

    def test_a_bandwidth_of_zero_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="bandwidth"):
            endurance_run.times_from_result(self.RESULT, 0)

    def test_the_benchmark_folder_is_removed_when_the_worker_dies(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        folder = tmp_path / endurance_run.BENCHMARK_FOLDER
        folder.mkdir()
        (folder / "endurance_iq.dat").write_bytes(b"0" * 1024)
        process = MagicMock(stdout=iter(["crashed\n"]))
        process.__enter__.return_value = process
        process.wait.return_value = 1
        monkeypatch.setattr(endurance_run, "start_worker", lambda command: process)
        with pytest.raises(RuntimeError, match="exit code 1"):
            endurance_run.run_worker({"storagePath": str(tmp_path)})
        assert not folder.exists()
        assert tmp_path.exists()
