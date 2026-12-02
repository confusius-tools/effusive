"""Tests for the TX/RX period helpers."""

import math

import pytest

from effusive import txrx_timing


@pytest.mark.parametrize(
    ("rate_hz", "period_us"),
    [
        (15_000, 67),  # 66.67 us rounds up.
        (12_000, 84),  # 83.33 us rounds up, not down to 83.
        (10_000, 100),  # Exact.
        (12_500, 80),  # Exact, and 1e6 / 12500 is not off by a float error.
        (50_000, 20),
        (1_000, 1_000),
    ],
)
def test_period_is_rounded_up(rate_hz: float, period_us: int) -> None:
    timing = txrx_timing.quantize_txrx_rate(rate_hz)
    assert timing.period_us == period_us
    assert timing.rate_hz == pytest.approx(1e6 / period_us)


@pytest.mark.parametrize("rate_hz", [1_000, 5_000.5, 12_000, 14_925.4, 37_777.7])
def test_realized_rate_never_exceeds_the_request(rate_hz: float) -> None:
    timing = txrx_timing.quantize_txrx_rate(rate_hz)
    # Only the snap to a rate shown rounded to 0.1 Hz can exceed the request.
    assert timing.rate_hz <= rate_hz + txrx_timing.RATE_SNAP_HZ


@pytest.mark.parametrize("period_us", [20, 67, 71, 84, 333, 997, 1_000])
def test_a_realized_rate_shown_to_one_decimal_snaps_back(period_us: int) -> None:
    # The spin box shows the realized rate rounded to 0.1 Hz. Typing that back must
    # give the same period, or every edit would drift the rate down.
    shown = round(txrx_timing.period_to_rate(period_us), 1)
    assert txrx_timing.quantize_txrx_rate(shown).period_us == period_us


def test_period_is_clamped_to_what_the_sequencer_accepts() -> None:
    assert txrx_timing.quantize_txrx_rate(1e9).period_us == 10
    assert txrx_timing.quantize_txrx_rate(1e-3).period_us == 4_190_000


@pytest.mark.parametrize("rate_hz", [0, -5, math.inf, math.nan])
def test_a_rate_that_is_not_positive_and_finite_is_rejected(rate_hz: float) -> None:
    with pytest.raises(ValueError, match="positive"):
        txrx_timing.quantize_txrx_rate(rate_hz)


def test_min_period_is_the_round_trip() -> None:
    # 12 mm at the sequence's 1510 m/s: 15.89 us.
    assert txrx_timing.min_txrx_period_us(12.0) == 16
    # 50 mm: 66.23 us.
    assert txrx_timing.min_txrx_period_us(50.0) == 67
    # Another speed of sound changes it.
    assert txrx_timing.min_txrx_period_us(50.0, sound_speed_m_s=1540.0) == 65
    assert txrx_timing.min_txrx_period_us(1.0) == 10
    assert txrx_timing.min_txrx_period_us(16.1, sound_speed_m_s=1610.0) == 20


def test_min_period_rejects_non_positive_input() -> None:
    with pytest.raises(ValueError, match="positive"):
        txrx_timing.min_txrx_period_us(0.0)
    with pytest.raises(ValueError, match="positive"):
        txrx_timing.min_txrx_period_us(10.0, sound_speed_m_s=0.0)
