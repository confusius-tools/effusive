"""Tests for the command-line entry point."""

from __future__ import annotations

import ctypes
from unittest.mock import MagicMock, patch

import pytest

from effusive import cli


def _windll(admin: int) -> MagicMock:
    windll = MagicMock()
    windll.shell32.IsUserAnAdmin.return_value = admin
    return windll


def test_windows_without_administrator_rights_is_refused() -> None:
    with (
        patch.object(cli.sys, "platform", "win32"),
        patch.object(ctypes, "windll", _windll(0), create=True),
        pytest.raises(SystemExit, match="administrator"),
    ):
        cli.require_windows_administrator()


def test_windows_as_administrator_goes_on() -> None:
    with (
        patch.object(cli.sys, "platform", "win32"),
        patch.object(ctypes, "windll", _windll(1), create=True),
    ):
        cli.require_windows_administrator()


def test_other_systems_are_not_asked() -> None:
    with patch.object(cli.sys, "platform", "linux"):
        cli.require_windows_administrator()
