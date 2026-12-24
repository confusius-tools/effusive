"""Tests for the command-line entry point."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from effusive import cli


def _windll(admin: int, shell_execute: int = 42) -> MagicMock:
    windll = MagicMock()
    windll.shell32.IsUserAnAdmin.return_value = admin
    windll.shell32.ShellExecuteW.return_value = shell_execute
    return windll


def test_windows_without_administrator_rights_restarts_elevated() -> None:
    windll = _windll(0)
    with (
        patch.object(cli.sys, "platform", "win32"),
        patch.object(cli.sys, "argv", ["effusive"]),
        patch.object(ctypes, "windll", windll, create=True),
        pytest.raises(SystemExit) as exit_info,
    ):
        cli.ensure_windows_administrator()
    assert exit_info.value.code == 0
    _, verb, program, arguments, _, _ = windll.shell32.ShellExecuteW.call_args.args
    assert (verb, program) == ("runas", cli.sys.executable)
    module, flag, path = arguments.split()[1:]
    assert (module, flag) == ("effusive.cli", cli.ENVIRONMENT_FLAG)
    assert json.loads(Path(path).read_text()) == dict(os.environ)
    Path(path).unlink()


def test_windows_declined_elevation_is_refused() -> None:
    windll = _windll(0, shell_execute=5)
    with (
        patch.object(cli.sys, "platform", "win32"),
        patch.object(cli.sys, "argv", ["effusive"]),
        patch.object(ctypes, "windll", windll, create=True),
        pytest.raises(SystemExit, match="declined"),
    ):
        cli.ensure_windows_administrator()
    path = windll.shell32.ShellExecuteW.call_args.args[3].split()[-1]
    assert not Path(path).exists()


def test_elevated_copy_takes_on_the_passed_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "environment.json"
    path.write_text(json.dumps({"EFFUSIVE_TEST_VARIABLE": "from the terminal"}))
    monkeypatch.setattr(cli.sys, "argv", ["effusive", cli.ENVIRONMENT_FLAG, str(path)])
    monkeypatch.delenv("EFFUSIVE_TEST_VARIABLE", raising=False)
    cli.restore_environment()
    assert os.environ["EFFUSIVE_TEST_VARIABLE"] == "from the terminal"
    assert cli.sys.argv == ["effusive"]
    assert not path.exists()


def test_windows_as_administrator_goes_on() -> None:
    windll = _windll(1)
    with (
        patch.object(cli.sys, "platform", "win32"),
        patch.object(ctypes, "windll", windll, create=True),
    ):
        cli.ensure_windows_administrator()
    windll.shell32.ShellExecuteW.assert_not_called()


def test_other_systems_are_not_asked() -> None:
    with patch.object(cli.sys, "platform", "linux"):
        cli.ensure_windows_administrator()
