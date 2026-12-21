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
import sys

import napari
from qtpy.QtWidgets import QApplication

from effusive import client
from effusive import config as cf_config
from effusive.napari import worker as worker_module
from effusive.napari.plugin import make_main_widget


def require_windows_administrator() -> None:
    """Refuse to go on in a Windows session without administrator rights.

    EchoFrame's storage needs `SeManageVolumePrivilege` to preallocate files, which
    only an elevated session holds. Without it, the first write throws inside the MEX
    and MATLAB dies with `std::terminate()` instead of a readable error.

    Raises
    ------
    SystemExit
        On Windows, when the process is not elevated.
    """
    if sys.platform != "win32":
        return
    # shortcut: tests elevation, not the privilege itself; a non-administrator granted
    # SeManageVolumePrivilege by policy is refused too. Query the token if that happens.
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise SystemExit(
            "Effusive could not start: run it from a terminal opened as administrator. "
            "Storage needs administrator rights on Windows, and without them MATLAB "
            "crashes at the first write."
        )


def main() -> None:
    """Run the Effusive napari viewer.

    Raises
    ------
    SystemExit
        If the session lacks administrator rights on Windows, or the saved
        configuration contains unsupported settings. With `ctl`, always, with
        the status of the command.
    """
    if sys.argv[1:2] == ["ctl"]:
        raise SystemExit(client.main(sys.argv[2:]))
    require_windows_administrator()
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
