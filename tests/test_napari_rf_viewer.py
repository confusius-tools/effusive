"""Tests for the RF snapshot viewer shown beside the main canvas."""

from __future__ import annotations

import numpy as np
import pytest

napari = pytest.importorskip("napari")

from effusive.napari.rf_viewer import RfViewer  # noqa: E402


@pytest.fixture
def main_viewer():
    """Provide a napari viewer without showing its window."""
    viewer = napari.Viewer(show=False)
    yield viewer
    viewer.close()


def _snapshot(peak: float) -> np.ndarray:
    """Return a depth-by-channel snapshot whose largest value is `peak`."""
    return np.tile(np.linspace(0, peak, 64, dtype=np.float32)[:, None], (1, 32))


def _show(rf_viewer: RfViewer, fraction: np.ndarray) -> None:
    rf_viewer.set_snapshot(fraction, depth_step_mm=0.05, lateral_step_mm=0.1)


def test_starts_hidden_and_leaves_the_main_viewer_alone(main_viewer) -> None:
    """The RF canvas is hidden at first and adds nothing to the main viewer."""
    rf_viewer = RfViewer(main_viewer)
    assert not rf_viewer.visible
    assert len(main_viewer.layers) == 0


def test_show_and_hide(main_viewer) -> None:
    """The canvas can be shown, given a width, hidden and shown again."""
    rf_viewer = RfViewer(main_viewer)
    rf_viewer.show_viewer()
    assert rf_viewer.visible
    assert all(size > 0 for size in rf_viewer._splitter.sizes())
    rf_viewer.hide_viewer()
    assert not rf_viewer.visible
    rf_viewer.show_viewer()
    assert rf_viewer.visible


def test_snapshot_goes_to_the_rf_viewer_only(main_viewer) -> None:
    """A snapshot is a layer of the RF viewer with the clipping display settings."""
    rf_viewer = RfViewer(main_viewer)
    _show(rf_viewer, _snapshot(0.5))
    assert len(main_viewer.layers) == 0
    (layer,) = rf_viewer.model.layers
    assert layer.data.shape == (64, 32)
    assert tuple(layer.scale) == (0.05, 0.1)
    assert tuple(layer.contrast_limits) == (0.0, 1.0)


def test_geometry_sets_scale_and_origin(main_viewer) -> None:
    """The layer gets the steps and the start of the snapshot's own geometry."""
    rf_viewer = RfViewer(main_viewer)
    rf_viewer.set_snapshot(
        _snapshot(0.5),
        depth_step_mm=0.0483,
        lateral_step_mm=0.09,
        depth_start_mm=2.5,
        lateral_start_mm=-5.7,
    )
    (layer,) = rf_viewer.model.layers
    assert tuple(layer.scale) == pytest.approx((0.0483, 0.09))
    assert tuple(layer.translate) == pytest.approx((2.5, -5.7))


def test_new_geometry_is_applied_to_the_existing_layer(main_viewer) -> None:
    """A snapshot from another probe replaces the geometry, not just the data."""
    rf_viewer = RfViewer(main_viewer)
    rf_viewer.set_snapshot(_snapshot(0.5), depth_step_mm=0.05, lateral_step_mm=0.1)
    rf_viewer.set_snapshot(
        _snapshot(0.5),
        depth_step_mm=0.028,
        lateral_step_mm=0.05,
        depth_start_mm=1.0,
        lateral_start_mm=-3.0,
    )
    (layer,) = rf_viewer.model.layers
    assert tuple(layer.scale) == pytest.approx((0.028, 0.05))
    assert tuple(layer.translate) == pytest.approx((1.0, -3.0))


def test_new_snapshot_updates_in_place_and_restores_the_limits(main_viewer) -> None:
    """A second snapshot replaces the data, not the layer, and resets the limits."""
    rf_viewer = RfViewer(main_viewer)
    _show(rf_viewer, _snapshot(0.5))
    (layer,) = rf_viewer.model.layers
    layer.contrast_limits = (0.0, 0.4)
    _show(rf_viewer, _snapshot(0.8))
    assert len(rf_viewer.model.layers) == 1
    assert rf_viewer.model.layers[0] is layer
    assert tuple(layer.contrast_limits) == (0.0, 1.0)


def test_close_gives_the_central_area_back(main_viewer) -> None:
    """Closing puts the main canvas back in its original layout."""
    main_qt_viewer = main_viewer.window._qt_viewer
    layout = main_qt_viewer.parentWidget().layout()
    rf_viewer = RfViewer(main_viewer)
    assert layout.indexOf(main_qt_viewer) < 0
    rf_viewer.close()
    assert layout.indexOf(main_qt_viewer) >= 0
