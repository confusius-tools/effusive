"""Tests for how the RF time-tag integrity counts reach the viewer."""

from __future__ import annotations

import struct
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from effusive import shared_memory
from effusive.napari import integrity, runtime
from effusive.napari.widget import EffusiveWidget
from effusive.shared_memory import TimeTagIntegrity

HEALTHY = TimeTagIntegrity(0, 0, 0.0, 0)


def test_the_counts_follow_the_first_44_bytes_of_cf_meta() -> None:
    assert shared_memory.META_INTEGRITY_OFFSET == 44
    assert shared_memory.META_SIZE == 60
    assert struct.calcsize(shared_memory.META_FORMAT) == 44


def test_the_counts_unpack_from_the_layout_matlab_writes() -> None:
    # MATLAB writes bytes 45 to 60 as uint32, uint32, float32, uint32.
    meta = bytearray(shared_memory.META_SIZE)
    struct.pack_into("<IIfI", meta, 44, 3, 2, 1.5, 118)
    assert shared_memory.unpack_integrity(meta) == TimeTagIntegrity(3, 2, 1.5, 118)


def test_the_time_tags_checked_flag_is_bit_two() -> None:
    assert shared_memory.META_FLAG_TIME_TAGS_CHECKED == 0b100
    assert shared_memory.META_FLAG_SAVE_ACTIVE == 0b001
    assert shared_memory.META_FLAG_FREEZE_ACTIVE == 0b010


def test_nothing_is_shown_while_everything_is_healthy() -> None:
    assert integrity.format_integrity(HEALTHY) is None


def test_corruption_is_red_and_names_the_last_ensemble() -> None:
    text, color = integrity.format_integrity(TimeTagIntegrity(3, 0, 0.0, 118))
    assert text == "RF corrupted in 3 ensembles (last: #118)"
    assert color == integrity.CORRUPTED_COLOR


def test_a_single_corrupted_ensemble_is_singular() -> None:
    text, _ = integrity.format_integrity(TimeTagIntegrity(1, 0, 0.0, 7))
    assert text == "RF corrupted in 1 ensemble (last: #7)"


def test_delay_is_amber_and_gives_the_time_lost() -> None:
    text, color = integrity.format_integrity(TimeTagIntegrity(0, 2, 1.25, 0))
    assert text == "Acquisition delayed: 2 gaps, 1.2 s lost"
    assert color == integrity.DELAYED_COLOR


@pytest.mark.parametrize(
    ("lost_s", "shown"), [(0.0004, "0 ms"), (0.85, "850 ms"), (1.0, "1.0 s")]
)
def test_time_lost_is_in_milliseconds_below_a_second(lost_s: float, shown: str) -> None:
    text, _ = integrity.format_integrity(TimeTagIntegrity(0, 1, lost_s, 0))
    assert text == f"Acquisition delayed: 1 gap, {shown} lost"


def test_corruption_outranks_delay_and_both_are_shown() -> None:
    text, color = integrity.format_integrity(TimeTagIntegrity(1, 4, 0.5, 9))
    assert text == (
        "RF corrupted in 1 ensemble (last: #9) • "
        "Acquisition delayed: 4 gaps, 500 ms lost"
    )
    assert color == integrity.CORRUPTED_COLOR


class _FakeWidget:
    """The parts of the widget that hold the integrity overlay."""

    _set_viewer_integrity_overlay = EffusiveWidget._set_viewer_integrity_overlay

    def __init__(self) -> None:
        self._integrity_overlay_state: tuple[str, str] | None = None
        self._viewer_integrity_overlay = MagicMock()
        self._run_button_state = "running"
        self._shared_memory_reader = MagicMock()


def test_the_overlay_shows_text_and_colour_then_hides() -> None:
    widget = _FakeWidget()
    widget._set_viewer_integrity_overlay(("RF corrupted", "#ff5a5a"))
    overlay = widget._viewer_integrity_overlay
    assert overlay.text == "RF corrupted"
    assert overlay.color == "#ff5a5a"
    assert overlay.visible is True
    widget._set_viewer_integrity_overlay(None)
    assert overlay.visible is False
    assert overlay.text == ""


def test_the_overlay_is_left_alone_when_nothing_changed() -> None:
    widget = _FakeWidget()
    widget._set_viewer_integrity_overlay(("RF corrupted", "#ff5a5a"))
    widget._viewer_integrity_overlay = MagicMock()
    widget._set_viewer_integrity_overlay(("RF corrupted", "#ff5a5a"))
    assert widget._viewer_integrity_overlay.mock_calls == []


def test_counts_are_shown_only_while_running_with_the_check_on() -> None:
    widget = _FakeWidget()
    widget._shared_memory_reader.read_integrity.return_value = TimeTagIntegrity(
        2, 0, 0.0, 5
    )
    shown: list[object] = []
    fake = SimpleNamespace(
        _run_button_state="running",
        _shared_memory_reader=widget._shared_memory_reader,
        _set_viewer_integrity_overlay=shown.append,
    )
    on = shared_memory.META_FLAG_TIME_TAGS_CHECKED

    runtime.refresh_integrity_overlay(fake, on)  # type: ignore[arg-type]
    assert shown == [("RF corrupted in 2 ensembles (last: #5)", "#ff5a5a")]

    runtime.refresh_integrity_overlay(fake, 0)  # type: ignore[arg-type]
    assert shown[-1] is None  # The check is off, as in simulation.

    fake._run_button_state = "ready"
    runtime.refresh_integrity_overlay(fake, on)  # type: ignore[arg-type]
    assert shown[-1] is None  # Not running.


def test_a_failed_read_leaves_the_overlay_as_it_is() -> None:
    reader = MagicMock()
    reader.read_integrity.side_effect = ValueError("segment closed")
    shown: list[object] = []
    fake = SimpleNamespace(
        _run_button_state="running",
        _shared_memory_reader=reader,
        _set_viewer_integrity_overlay=shown.append,
    )
    runtime.refresh_integrity_overlay(
        fake,  # type: ignore[arg-type]
        shared_memory.META_FLAG_TIME_TAGS_CHECKED,
    )
    assert shown == []
