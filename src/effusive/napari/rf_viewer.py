"""Dedicated napari viewer for the RF snapshot.

The snapshot is the peak RF sample per depth and channel, so it is not on the same
axes or scale as the B-mode and power Doppler images. It lives in its own
`ViewerModel` + `QtViewer`, shown beside the main canvas, which keeps it apart from
the main viewer's dims, scale and grid.

The embedding follows ConfUSIus's video viewer, which solves the same problem: see
`VideoViewer` in
https://github.com/confusius-tools/confusius/blob/main/src/confusius/_napari/_video/_video_viewer.py
and napari's `multiple_viewer_widget` gallery example. Only what a single static
image needs is kept.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, cast

from napari.components import ViewerModel
from napari.layers import Image
from napari.qt import QtViewer
from napari.utils.theme import get_theme, template
from numpy.typing import NDArray
from qtpy.QtCore import Qt, QTimer
from qtpy.QtWidgets import QSplitter, QSplitterHandle

from effusive.napari import rf_clipping

if TYPE_CHECKING:
    import napari
    import numpy as np
    from qtpy.QtGui import QMouseEvent

_HANDLE_STYLE = """
_CanvasSplitter::handle {
  padding: 2px;
  border: none;
  background-color: {{ background }};
  image: url("theme_{{ id }}:/vertical_separator.svg");
}
_CanvasSplitter::handle:hover {
  background: {{ foreground }};
}
"""
"""napari's `QMainWindow::separator` style, for the handle between the two canvases.

The selector names the splitter's own class: a `QSplitter` one would also match each
`QtViewer`, which is a `QSplitter` too.
"""

_CLIPPED_TEXT_COLOR = "#ff5555"
_NORMAL_TEXT_COLOR = "white"

_INITIAL_WIDTH_FRACTION = 1 / 3
"""Share of the central area given to the RF canvas the first time it is shown."""

_MIN_INITIAL_WIDTH = 300
"""Narrowest the RF canvas starts at, in pixels."""


class _CanvasSplitterHandle(QSplitterHandle):
    """Splitter handle that resizes the canvases at most once per event-loop pass.

    A stock handle resizes on every mouse move. Resizing a GL canvas rebuilds its
    framebuffer and repaints it at once, which takes longer than the next mouse move
    takes to arrive, so a drag would work through a backlog of positions the pointer
    has already left. This handle keeps only the latest move and applies it once the
    pending events are handled.

    Parameters
    ----------
    orientation : qtpy.QtCore.Qt.Orientation
        Orientation of the splitter.
    splitter : qtpy.QtWidgets.QSplitter
        The splitter owning the handle.
    """

    def __init__(self, orientation: Qt.Orientation, splitter: QSplitter) -> None:
        super().__init__(orientation, splitter)
        self._pending_move: QMouseEvent | None = None

    def mouseMoveEvent(self, a0) -> None:
        """Keep the move for the next event-loop pass instead of resizing now.

        Parameters
        ----------
        a0 : qtpy.QtGui.QMouseEvent
            The Qt mouse move event.
        """
        if self._pending_move is None:
            QTimer.singleShot(0, self._apply_pending_move)
        # Qt deletes the event once this handler returns.
        self._pending_move = a0.clone()

    def mouseReleaseEvent(self, a0) -> None:
        """Apply the last move at once, so the handle ends where it was released.

        Parameters
        ----------
        a0 : qtpy.QtGui.QMouseEvent
            The Qt mouse release event.
        """
        self._apply_pending_move()
        super().mouseReleaseEvent(a0)

    def _apply_pending_move(self) -> None:
        """Resize the canvases to the latest kept move, if any."""
        event, self._pending_move = self._pending_move, None
        if event is not None:
            super().mouseMoveEvent(event)


class _CanvasSplitter(QSplitter):
    """Splitter between the two canvases, with a `_CanvasSplitterHandle`."""

    def createHandle(self) -> QSplitterHandle:
        """Create the handle between the canvases.

        Returns
        -------
        qtpy.QtWidgets.QSplitterHandle
            A handle that resizes at most once per event-loop pass.
        """
        return _CanvasSplitterHandle(self.orientation(), self)


class RfViewer:
    """A second napari viewer, beside the main canvas, that shows the RF snapshot.

    It starts hidden. Hiding keeps the canvas alive rather than closing it: building
    another GL canvas in a window after one existed crashes the process on some GL
    stacks (Mesa software rendering under WSLg, for one), so one viewer is reused for
    the whole session.

    Parameters
    ----------
    viewer : napari.Viewer
        The main napari viewer, whose central area the RF canvas shares.
    """

    def __init__(self, viewer: napari.Viewer) -> None:
        # napari hands plugin widgets a `PublicOnlyProxy` of the viewer, which also
        # wraps what its methods return and which Qt's layout calls reject.
        viewer = getattr(viewer, "__wrapped__", viewer)
        self._main = viewer
        self.model = ViewerModel(title="RF snapshot")
        self.model.theme = viewer.theme
        self.qt_viewer = QtViewer(self.model)
        # `QtViewer._qt_open` routes dropped files through `viewer.window`, which a
        # bare `ViewerModel` does not have.
        self.qt_viewer.setAcceptDrops(False)

        main_qt_viewer = viewer.window._qt_viewer
        center = main_qt_viewer.parentWidget()
        # Parented before it takes the main canvas: a GL canvas moved to another
        # window loses its context.
        self._splitter = _CanvasSplitter(Qt.Orientation.Horizontal, center)
        self._splitter.setChildrenCollapsible(False)
        # With the 2 px padding of `_HANDLE_STYLE`, as wide as napari's dock
        # separators.
        self._splitter.setHandleWidth(5)
        self._splitter.setGeometry(main_qt_viewer.geometry())
        self._center_layout = center.layout()
        self._center_layout.replaceWidget(main_qt_viewer, self._splitter)
        self._splitter.addWidget(main_qt_viewer)
        self._splitter.addWidget(self.qt_viewer)
        # Window and dock resizes go to the main canvas: the RF canvas keeps the width
        # the handle gave it.
        self._splitter.setStretchFactor(0, 1)
        self._splitter.show()
        self.qt_viewer.hide()
        self._sized = False

        self.model.canvas.overlays.scale_bar.visible = True
        overlay = self.model.canvas.overlays.text
        overlay.visible = True
        overlay.position = "top_left"
        overlay.font_size = 14
        overlay.color = _NORMAL_TEXT_COLOR
        overlay.opacity = 0.8

        self._layer: Image | None = None
        self._sync_theme()
        viewer.events.theme.connect(self._sync_theme)

    @property
    def visible(self) -> bool:
        """Whether the RF canvas is shown.

        Returns
        -------
        bool
            `True` when the canvas is not hidden.
        """
        return not self.qt_viewer.isHidden()

    def show_viewer(self) -> None:
        """Show the RF canvas, at its last width."""
        self.qt_viewer.show()
        if not self._sized:
            width = max(
                round(self._splitter.width() * _INITIAL_WIDTH_FRACTION),
                _MIN_INITIAL_WIDTH,
            )
            self._splitter.setSizes([max(self._splitter.width() - width, 1), width])
            self._sized = True

    def hide_viewer(self) -> None:
        """Hide the RF canvas, widening the main canvas."""
        self.qt_viewer.hide()

    def set_snapshot(
        self,
        fraction: NDArray[np.floating],
        *,
        depth_step_mm: float,
        lateral_step_mm: float,
        summary: rf_clipping.ClippingSummary,
    ) -> None:
        """Show a snapshot, and its clipping summary, in the RF canvas.

        Parameters
        ----------
        fraction : numpy.ndarray
            Snapshot as a fraction of the clipping level, `[depth, channel]`.
        depth_step_mm : float
            Depth spacing of the rows, in millimetres.
        lateral_step_mm : float
            Lateral spacing of the channels, in millimetres.
        summary : ClippingSummary
            Clipping statistics of the snapshot, shown over the canvas.
        """
        scale = [depth_step_mm, lateral_step_mm]
        if self._layer is None:
            # Without a `channel_axis`, `add_image` returns a single layer.
            self._layer = cast(
                Image,
                self.model.add_image(
                    fraction,
                    name="RF snapshot",
                    colormap=rf_clipping.clipping_colormap(),
                    contrast_limits=(0.0, 1.0),
                    gamma=rf_clipping.RF_SNAPSHOT_GAMMA,
                    scale=scale,
                    units=("mm", "mm"),
                ),
            )
            self.model.reset_view()
        else:
            shape_changed = self._layer.data.shape != fraction.shape
            # napari's `data` setter takes any array, which ty's descriptor check misses.
            self._layer.data = fraction  # ty: ignore[invalid-assignment]
            self._layer.scale = scale
            # Red marks the clipping level only at these limits, so restore them in
            # case they were changed since the last snapshot.
            self._layer.contrast_limits = (0.0, 1.0)
            if shape_changed:
                self.model.reset_view()

        overlay = self.model.canvas.overlays.text
        overlay.text = rf_clipping.format_clipping_summary(summary)
        overlay.color = _CLIPPED_TEXT_COLOR if summary.clipped else _NORMAL_TEXT_COLOR

    def _sync_theme(self, event=None) -> None:
        """Follow the main viewer's theme."""
        self.model.theme = self._main.theme
        self._splitter.setStyleSheet(
            template(_HANDLE_STYLE, **get_theme(self._main.theme).to_rgb_dict())
        )

    def close(self) -> None:
        """Disconnect from the main viewer and give the central area back to it."""
        with contextlib.suppress(Exception):
            self._main.events.theme.disconnect(self._sync_theme)
        # The window is gone already if it was deleted first.
        with contextlib.suppress(RuntimeError):
            self._center_layout.replaceWidget(
                self._splitter, self._main.window._qt_viewer
            )
            self.qt_viewer.setParent(None)
            self._splitter.deleteLater()
            self.qt_viewer.close()
        # The model's event callbacks hold bound methods of the QtViewer, so dropping
        # both references is what lets the QtViewer be collected.
        del self.qt_viewer, self.model, self._splitter, self._center_layout
        self._layer = None


__all__ = ["RfViewer"]
