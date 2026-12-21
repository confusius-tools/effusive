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
MARGIN_FAST = 1.5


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
    def test_a_fast_writer_never_delays(self) -> None:
        replay = endurance.replay_ring([0.1] * 20, 0.0, PERIOD_S, 0.0, 4)
        assert (replay.delayed, replay.lost_s) == (0, 0.0)
        assert replay.duration_s == pytest.approx(20 * PERIOD_S)

    def test_two_buffers_absorb_an_ensemble_shorter_than_two_periods(self) -> None:
        # Ensemble 5 arrives at 3.6 s and is done at 4.6 s; its buffer is needed again
        # when ensemble 7 is acquired, at 4.8 s.
        service = [0.1] * 20
        service[5] = 1.0
        assert endurance.replay_ring(service, 0.0, PERIOD_S, 0.0, 2).delayed == 0

    def test_an_ensemble_longer_than_two_periods_delays_the_acquisition(self) -> None:
        # Done at 4.9 s, so the transfer of ensemble 7 waits 0.1 s.
        service = [0.1] * 20
        service[5] = 1.3
        replay = endurance.replay_ring(service, 0.0, PERIOD_S, 0.0, 2)
        assert replay.delayed == 1
        assert replay.lost_s == pytest.approx(0.1)

    def test_the_write_queue_bounds_how_long_a_write_holds_its_buffer(self) -> None:
        # Processing ensemble k + 2 waits for write k, so a 1.5 s write cannot hold its
        # buffer past the 2.4 s the 4-buffer ring allows.
        replay = endurance.replay_ring([0.1] * 20, 1.5, PERIOD_S, 0.0, 4)
        assert replay.delayed == 0

    def test_processing_slower_than_acquisition_delays_every_ensemble(self) -> None:
        # The acquisition waits 0.3 s for each 0.9 s of processing: 20 s a minute.
        replay = endurance.replay_ring([0.9] * 200, 0.0, PERIOD_S, 0.0, 2)
        assert replay.delayed > 190
        assert 60 * replay.lost_s / replay.duration_s == pytest.approx(20, abs=0.5)

    def test_nothing_to_replay_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="no service times"):
            endurance.replay_ring([], 0.0, PERIOD_S, 0.0, 4)

    def test_a_ring_of_one_is_an_error(self) -> None:
        with pytest.raises(ValueError, match="at least 2 buffers"):
            endurance.replay_ring([0.1], 0.0, PERIOD_S, 0.0, 1)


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

    def test_a_delay_in_the_settled_part_is_not_sustainable(self) -> None:
        # Fast on average, but one ensemble outlasts the 2-buffer ring.
        service = [0.2] * 40
        service[-5] = 1.5
        result = endurance.judge(_times(service, n_buffers=2))
        assert result.margin > MARGIN_FAST
        assert result.replay.delayed > 0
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
