"""Tests for the startup gate in `effusive.napari.controls`."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from effusive.napari import controls


class _Text:
    """Minimal stand-in for a `QLineEdit` exposing `text()`."""

    def __init__(self, value: str) -> None:
        self._value = value

    def text(self) -> str:
        """Return the stored text."""
        return self._value


def _widget(storage: str, subject: str = "01", session: str = "01") -> SimpleNamespace:
    """Build a widget stub with only the fields `bids_startup_ready` reads."""
    return SimpleNamespace(
        _metadata_panel=SimpleNamespace(
            _storage_edit=_Text(storage),
            _subject_edit=_Text(subject),
            _session_edit=_Text(session),
        )
    )


@pytest.mark.parametrize("storage", ["", "   "])
def test_startup_blocked_without_storage_folder(storage: str) -> None:
    """An empty or blank storage folder blocks starting and says why."""
    ready, reason = controls.bids_startup_ready(_widget(storage))
    assert not ready
    assert "storage folder" in reason


def test_startup_ready_with_storage_folder() -> None:
    """A chosen storage folder with valid labels allows starting."""
    ready, _ = controls.bids_startup_ready(_widget("/data/effusive"))
    assert ready


def test_startup_still_validates_labels() -> None:
    """A storage folder does not bypass the BIDS label checks."""
    ready, _ = controls.bids_startup_ready(_widget("/data/effusive", subject=""))
    assert not ready


def _snapshot_widget(
    *,
    run_state: str = "running",
    stack_active: bool = False,
    save_active: bool = False,
    record_checked: bool = False,
) -> SimpleNamespace:
    """Build a widget stub with only the fields `rf_snapshot_available` reads."""
    return SimpleNamespace(
        _run_button_state=run_state,
        _save_active=save_active,
        _stack_panel=SimpleNamespace(_stack_active=stack_active),
        _record_button=SimpleNamespace(isChecked=lambda: record_checked),
    )


def test_snapshot_available_while_running() -> None:
    """An idle running acquisition allows an RF snapshot."""
    available, _ = controls.rf_snapshot_available(_snapshot_widget())
    assert available


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"run_state": "ready"}, "Start Effusive"),
        ({"stack_active": True}, "z-stack"),
        ({"save_active": True}, "while recording"),
        ({"record_checked": True}, "while recording"),
    ],
)
def test_snapshot_unavailable_with_reason(kwargs: dict, expected: str) -> None:
    """Each blocking state disables the snapshot and explains why."""
    available, reason = controls.rf_snapshot_available(_snapshot_widget(**kwargs))
    assert not available
    assert expected in reason
