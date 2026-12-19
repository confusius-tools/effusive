"""Tests for reading the reason of a worker failure from its output."""

from __future__ import annotations

from effusive.napari.worker import (
    STACK_FAILURE_MARKERS,
    WORKER_FAILURE_MARKERS,
    failure_reason,
)


def test_setup_failure_gives_its_reason() -> None:
    """The reason follows the setup failure marker."""
    line = (
        "[worker] effusive.napari.setup failed: The connected probe has no ID, "
        "but the L22-14v reports 02AB18.\n"
    )
    assert failure_reason(line, WORKER_FAILURE_MARKERS) == (
        "The connected probe has no ID, but the L22-14v reports 02AB18."
    )


def test_vsx_failure_gives_its_reason() -> None:
    """The reason follows the VSX failure marker."""
    assert failure_reason("[worker] VSX failed: VSX: no probe.", WORKER_FAILURE_MARKERS) == (
        "VSX: no probe."
    )


def test_other_lines_give_none() -> None:
    """Ordinary lines and an empty reason are not failures."""
    assert failure_reason("[worker] Starting VSX...", WORKER_FAILURE_MARKERS) is None
    assert failure_reason("[worker] VSX failed: ", WORKER_FAILURE_MARKERS) is None


def test_motor_failure_gives_its_reason() -> None:
    """The reason follows the MATLAB Z-stack error line."""
    line = "[matlab] Z-stack error: Motor did not respond."
    assert failure_reason(line, STACK_FAILURE_MARKERS) == "Motor did not respond."
