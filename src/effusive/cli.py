"""Effusive command-line entry point.

Opens a napari viewer with live B-mode and PDI layers and a control dock widget. The
MATLAB worker subprocess is not started automatically: click the play button in the
sidebar after configuring acquisition parameters.

Usage:

```bash
effusive
```
"""

from __future__ import annotations

import napari
from qtpy.QtWidgets import QApplication

from effusive import config as cf_config
from effusive.napari import worker as worker_module
from effusive.napari.plugin import make_main_widget


def main() -> None:
    """Run the Effusive napari viewer.

    Raises
    ------
    SystemExit
        If the saved configuration contains unsupported settings.
    """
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
