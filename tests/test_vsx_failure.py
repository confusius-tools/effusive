"""Tests for the VSX failure message of the worker."""

from __future__ import annotations

from effusive.matlab_worker import vsx_failure_reason


def test_reason_drops_the_trace_and_literal_newline() -> None:
    """Keep only the reason VSX gave."""
    message = (
        "\nFile C:\\Vantage\\VSX.m, line 1117, in VSX\n"
        "VSX: Hardware system frequency range does not match HF range required "
        "by script.\\n\n"
    )
    assert vsx_failure_reason(message) == (
        "VSX: Hardware system frequency range does not match HF range required "
        "by script."
    )


def test_empty_message_has_a_reason() -> None:
    """An empty message still says something."""
    assert vsx_failure_reason("") == "unknown error"
