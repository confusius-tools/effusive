"""Effusive command-line entry point.

Opens a napari viewer with live B-mode and PDI layers and a control dock widget. The
MATLAB worker subprocess is not started automatically: click the play button in the
sidebar after configuring acquisition parameters.

Usage:

```bash
effusive
```

`effusive ctl <command>` sends one command to an Effusive that is already running,
see `effusive.client`.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import napari
from qtpy.QtWidgets import QApplication

from effusive import client
from effusive import config as cf_config
from effusive.napari import remote_control
from effusive.napari import worker as worker_module
from effusive.napari.plugin import make_main_widget

ENVIRONMENT_FLAG = "--restore-environment"
USAGE = """usage: effusive [-h]
       effusive ctl [--port=N] <command> [name=value ...]

effusive       Open the Effusive window. Takes no option: settings are made in the
               window and kept between sessions.
effusive ctl   Send one command to an Effusive window that is already running, to
               drive it from a script or an agent. `effusive ctl --help` lists the
               commands."""


def ensure_windows_administrator() -> None:
    """Restart Effusive as administrator on Windows when it is not elevated.

    EchoFrame's storage needs `SeManageVolumePrivilege` to preallocate files, which
    only an elevated session holds. Without it, the first write throws inside the MEX
    and MATLAB dies with `std::terminate()` instead of a readable error. Windows asks
    for consent, then the elevated copy opens in its own console and this one exits.
    Windows gives the elevated copy a fresh environment, so this one's is passed on
    in a file: MATLAB needs the venv on `PATH` to find Python, and EchoFrame the
    CUDA libraries.

    Raises
    ------
    SystemExit
        On Windows, when the process is not elevated: with status 0 once the elevated
        copy has started, or with an error when the user declines.
    """
    if sys.platform != "win32":
        return
    # shortcut: tests elevation, not the privilege itself; a non-administrator granted
    # SeManageVolumePrivilege by policy is refused too. Query the token if that happens.
    if ctypes.windll.shell32.IsUserAnAdmin():
        return
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as file:
        json.dump(dict(os.environ), file)
    arguments = subprocess.list2cmdline(
        ["-m", "effusive.cli", ENVIRONMENT_FLAG, file.name, *sys.argv[1:]]
    )
    # ShellExecuteW returns a value above 32 on success; "runas" shows the UAC prompt.
    # https://learn.microsoft.com/en-us/windows/win32/api/shellapi/nf-shellapi-shellexecutew
    result = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, arguments, str(Path.cwd()), 1
    )
    if result > 32:
        raise SystemExit(0)
    Path(file.name).unlink()
    raise SystemExit(
        "Effusive could not start: it needs administrator rights on Windows, and the "
        "request was declined. Storage needs them, and without them MATLAB crashes at "
        "the first write."
    )


def restore_environment() -> None:
    """Take on the environment the non-elevated copy passed on, if it did.

    See `ensure_windows_administrator`. The file is deleted once read, and the flag
    and its path are removed from `sys.argv`.
    """
    if sys.argv[1:2] != [ENVIRONMENT_FLAG]:
        return
    path = Path(sys.argv[2])
    os.environ.update(json.loads(path.read_text()))
    path.unlink()
    del sys.argv[1:3]


def main() -> None:
    """Run the Effusive napari viewer.

    Raises
    ------
    SystemExit
        If the session lacks administrator rights on Windows (once restarted
        elevated, or when that is declined), or the saved configuration contains
        unsupported settings. With `ctl`, always, with
        the status of the command.
    """
    restore_environment()
    if sys.argv[1:2] in (["--help"], ["-h"]):
        print(USAGE)
        raise SystemExit(0)
    if sys.argv[1:2] == ["ctl"]:
        if sys.argv[2:3] in ([], ["--help"], ["-h"]):
            print(remote_control.usage())
            raise SystemExit(0)
        raise SystemExit(client.main(sys.argv[2:]))
    ensure_windows_administrator()
    viewer = napari.Viewer(title="Effusive")
    try:
        widget = make_main_widget(viewer)
    except cf_config.UnsupportedConfigError as exc:
        viewer.close()
        raise SystemExit(f"Effusive could not start: {exc}") from None
    viewer.window.add_dock_widget(widget, name="Effusive", area="right")

    # widget._config is kept live by command handlers and panel connections;
    # saving it here requires no Qt object access so it works even after teardown.
    app = QApplication.instance()
    assert app is not None
    app.aboutToQuit.connect(lambda: cf_config.save_config(widget._config))

    try:
        napari.run()
    finally:
        widget._sequence_panel.endurance.cancel()
        worker_module.stop_acquisition(widget, from_close=True)


if __name__ == "__main__":
    main()
