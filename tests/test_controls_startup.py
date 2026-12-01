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
