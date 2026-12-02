"""Small reusable Qt widgets for the Effusive napari UI."""

from __future__ import annotations

import math
import typing

from qtpy import QtGui
from qtpy.QtCore import QSize, Qt, Signal
from qtpy.QtWidgets import QDoubleSpinBox, QLabel, QSlider, QWidget

from effusive import txrx_timing


class ElidedPathLabel(QLabel):
    """Single-line label that elides long text and keeps the full tooltip.

    Parameters
    ----------
    parent : QWidget, optional
        Optional parent widget.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        """Initialize the label with elision enabled.

        Parameters
        ----------
        parent : QWidget, optional
            Optional parent widget.

        Returns
        -------
        None
            This initializer does not return a value.
        """
        super().__init__(parent)
        self._full_text = ""
        self.setWordWrap(False)

    def set_full_text(self, text: str) -> None:
        """Store the original text and refresh the visible elided label.

        Parameters
        ----------
        text : str
            The full string to preserve in the tooltip and elide for display.

        Returns
        -------
        None
            This method updates the label state in place.
        """
        self._full_text = text
        self.setToolTip(text)
        self._refresh_elision()

    def minimumSizeHint(self) -> QSize:
        """Return a near-zero minimum width so the label never blocks layout shrinkage.

        Returns
        -------
        QSize
            Minimum size with zero width and one line-height.
        """
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, a0: typing.Optional[QtGui.QResizeEvent]) -> None:
        """Recompute the elided label whenever the widget width changes.

        Parameters
        ----------
        a0 : QtGui.QResizeEvent or None
            The Qt resize event forwarded by the widget system.

        Returns
        -------
        None
            This method updates the visible label after delegating to Qt.
        """
        super().resizeEvent(a0)
        self._refresh_elision()

    def _refresh_elision(self) -> None:
        """Update the visible label text for the current available width.

        Returns
        -------
        None
            This method recomputes the displayed elided text.
        """
        metrics = self.fontMetrics()
        available = max(self.contentsRect().width(), 12)
        elided = metrics.elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, available
        )
        self.setText(elided)


class TxrxRateSpinBox(QDoubleSpinBox):
    """Frame-rate spin box that only takes rates the sequencer can realize.

    The sequencer takes the time between TX/RX events in whole microseconds, so the
    box works on that period and shows the rate it gives, in Hz. An arrow step moves
    the period by one microsecond, and a typed rate snaps to the realized one when
    editing finishes, not while typing.

    Parameters
    ----------
    period_us : int
        Initial period [us].
    min_period_us : int, default: 10
        Shortest allowed period [us], which is the fastest rate.
    max_period_us : int, default: 1000
        Longest allowed period [us], which is the slowest rate.
    parent : QWidget, optional
        Optional parent widget.

    Attributes
    ----------
    period_changed : Signal
        Emitted with the new period [us] when the user changes it. Setting it from
        code does not emit.
    """

    period_changed = Signal(int)

    _EXPLANATION = (
        "The sequencer takes the time between TX/RX events in whole microseconds, "
        "so the frame rate is 1e6 / period. A typed rate is rounded to the next "
        "longer period, so the realized rate never exceeds the one you ask for."
    )

    def __init__(
        self,
        period_us: int,
        min_period_us: int = txrx_timing.MIN_TXRX_PERIOD_US,
        max_period_us: int = 1000,
        parent: QWidget | None = None,
    ) -> None:
        """Initialize the spin box on a period.

        Parameters
        ----------
        period_us : int
            Initial period [us].
        min_period_us : int, default: 10
            Shortest allowed period [us].
        max_period_us : int, default: 1000
            Longest allowed period [us].
        parent : QWidget, optional
            Optional parent widget.

        Returns
        -------
        None
            This initializer does not return a value.
        """
        super().__init__(parent)
        self.setDecimals(1)
        self.setSuffix(" Hz")
        self.setGroupSeparatorShown(True)
        # valueChanged then fires when editing finishes, not for every keystroke.
        self.setKeyboardTracking(False)
        self._min_period_us = min_period_us
        self._max_period_us = max_period_us
        self._snap_note = ""
        self._limit_note = ""
        self._period_us = self._clamp_period(period_us)
        self._update_range()
        self._show_period()
        self.editingFinished.connect(self._snap_typed_rate)

    def period_us(self) -> int:
        """Return the current period.

        Returns
        -------
        int
            Time between TX/RX events [us].
        """
        return self._period_us

    def set_period_us(self, period_us: int) -> None:
        """Set the period from code, without emitting `period_changed`.

        Parameters
        ----------
        period_us : int
            Time between TX/RX events [us], clamped to the allowed range.

        Returns
        -------
        None
            This method updates the displayed rate in place.
        """
        period_us = self._clamp_period(period_us)
        if period_us == self._period_us:
            # Already shown, and a rate that was just rounded keeps its explanation.
            return
        self._period_us = period_us
        self._snap_note = ""
        self._show_period()

    def set_period_limits(self, min_period_us: int, max_period_us: int) -> None:
        """Change the allowed periods, keeping the current one inside them.

        Parameters
        ----------
        min_period_us : int
            Shortest allowed period [us].
        max_period_us : int
            Longest allowed period [us].

        Returns
        -------
        None
            This method updates the range in place and does not emit.
        """
        self._min_period_us = min_period_us
        self._max_period_us = max_period_us
        self._period_us = self._clamp_period(self._period_us)
        self._update_range()
        self._show_period()

    def set_limit_note(self, note: str) -> None:
        """Say in the tooltip why the fastest rate is not reachable.

        Parameters
        ----------
        note : str
            Explanation of the limit, or an empty string when nothing limits the
            rate beyond the range itself.

        Returns
        -------
        None
            This method updates the tooltip in place.
        """
        self._limit_note = note
        self._show_period()

    def stepBy(self, steps: int) -> None:
        """Move the period by one microsecond per step, a faster rate going up.

        Parameters
        ----------
        steps : int
            Number of arrow steps; positive steps raise the rate.

        Returns
        -------
        None
            This method updates the period and emits `period_changed`.
        """
        self._change_period(self._period_us - steps, note="")

    def _update_range(self) -> None:
        """Set the rate range that the period limits give."""
        self.setRange(
            txrx_timing.period_to_rate(self._max_period_us),
            txrx_timing.period_to_rate(self._min_period_us),
        )

    def _show_period(self) -> None:
        """Display the rate of the current period and refresh the tooltip."""
        self.blockSignals(True)
        self.setValue(txrx_timing.period_to_rate(self._period_us))
        self.blockSignals(False)
        text = self._EXPLANATION
        for note in (self._limit_note, self._snap_note):
            if note:
                text += f"\n\n{note}"
        self.setToolTip(text)

    def _change_period(self, period_us: int, note: str) -> None:
        """Apply a period chosen by the user and announce it if it changed.

        Parameters
        ----------
        period_us : int
            New period [us], clamped to the allowed range.
        note : str
            What to add to the tooltip, such as how a typed rate was rounded.

        Returns
        -------
        None
            This method updates the display and emits when the period changed.
        """
        period_us = self._clamp_period(period_us)
        changed = period_us != self._period_us
        self._period_us = period_us
        self._snap_note = note
        self._show_period()
        if changed:
            self.period_changed.emit(period_us)

    def _clamp_period(self, period_us: int) -> int:
        """Keep a period inside the allowed range.

        Parameters
        ----------
        period_us : int
            Period [us].

        Returns
        -------
        int
            The period, clamped to the allowed range.
        """
        return min(max(period_us, self._min_period_us), self._max_period_us)

    def _snap_typed_rate(self) -> None:
        """Round the typed rate to a realizable one once editing is finished."""
        typed_hz = self.value()
        period_us = self._clamp_period(
            txrx_timing.quantize_txrx_rate(typed_hz).period_us
        )
        realized_hz = txrx_timing.period_to_rate(period_us)
        note = ""
        if abs(typed_hz - realized_hz) > txrx_timing.RATE_SNAP_HZ:
            note = (
                f"{typed_hz:,.1f} Hz \u2192 {realized_hz:,.1f} Hz ({period_us} \u00b5s)"
            )
        self._change_period(period_us, note)


class LogPeriodSlider(QSlider):
    """Slider over TX/RX periods on a logarithmic scale, the fastest rate at the right.

    A linear slider over 20 to 1000 us would spend most of its travel on rates
    nobody uses. On a log scale every step changes the rate by the same fraction.
    The slider keeps the period as its source of truth: a position only becomes a
    new period when the user moves it, so rounding a period to a position and back
    cannot drift it.

    Parameters
    ----------
    min_period_us : int, default: 10
        Shortest period on the scale [us], at the right end.
    max_period_us : int, default: 1000
        Longest period on the scale [us], at the left end.
    period_us : int, default: 67
        Initial period [us].
    parent : QWidget, optional
        Optional parent widget.

    Attributes
    ----------
    period_changed : Signal
        Emitted with the new period [us] when the user moves the slider. Setting
        it from code does not emit.
    """

    period_changed = Signal(int)

    _N_POSITIONS = 1000

    def __init__(
        self,
        min_period_us: int = txrx_timing.MIN_TXRX_PERIOD_US,
        max_period_us: int = 1000,
        period_us: int = 67,
        parent: QWidget | None = None,
    ) -> None:
        """Initialize the slider on a period.

        Parameters
        ----------
        min_period_us : int, default: 10
            Shortest period on the scale [us].
        max_period_us : int, default: 1000
            Longest period on the scale [us].
        period_us : int, default: 67
            Initial period [us].
        parent : QWidget, optional
            Optional parent widget.

        Returns
        -------
        None
            This initializer does not return a value.
        """
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._scale_min_us = min_period_us
        self._scale_max_us = max_period_us
        self.setRange(0, self._N_POSITIONS)
        # Position 0 is the shortest period, so inverting puts it at the right, and
        # the keys and the wheel follow what is on screen.
        self.setInvertedAppearance(True)
        self.setInvertedControls(True)
        self._min_allowed_us = min_period_us
        self._period_us = min(max(period_us, min_period_us), max_period_us)
        self._show_period()
        self.valueChanged.connect(self._on_position_changed)

    def position_of(self, period_us: int) -> int:
        """Return the slider position of a period.

        Parameters
        ----------
        period_us : int
            Period [us], clamped to the scale.

        Returns
        -------
        int
            Position from 0 (shortest period) to the number of positions.
        """
        period_us = min(max(period_us, self._scale_min_us), self._scale_max_us)
        span = math.log(self._scale_max_us / self._scale_min_us)
        fraction = math.log(period_us / self._scale_min_us) / span
        return round(fraction * self._N_POSITIONS)

    def period_at(self, position: int) -> int:
        """Return the period at a slider position.

        Parameters
        ----------
        position : int
            Slider position.

        Returns
        -------
        int
            Period [us], a whole number.
        """
        fraction = position / self._N_POSITIONS
        ratio = self._scale_max_us / self._scale_min_us
        return round(self._scale_min_us * ratio**fraction)

    def period_us(self) -> int:
        """Return the current period.

        Returns
        -------
        int
            Time between TX/RX events [us].
        """
        return self._period_us

    def set_period_us(self, period_us: int) -> None:
        """Set the period from code, without emitting `period_changed`.

        Parameters
        ----------
        period_us : int
            Time between TX/RX events [us], clamped to the allowed range.

        Returns
        -------
        None
            This method moves the handle in place.
        """
        self._period_us = min(max(period_us, self._min_allowed_us), self._scale_max_us)
        self._show_period()

    def set_min_period_us(self, min_period_us: int) -> None:
        """Stop the handle short of the fastest rates, keeping the period inside.

        Parameters
        ----------
        min_period_us : int
            Shortest period the handle may reach [us].

        Returns
        -------
        None
            This method updates the range in place and does not emit.
        """
        self._min_allowed_us = max(min_period_us, self._scale_min_us)
        self.blockSignals(True)
        self.setMinimum(self.position_of(self._min_allowed_us))
        self.blockSignals(False)
        self._period_us = max(self._period_us, self._min_allowed_us)
        self._show_period()

    def _show_period(self) -> None:
        """Move the handle to the position of the current period, silently."""
        self.blockSignals(True)
        self.setValue(self.position_of(self._period_us))
        self.blockSignals(False)

    def _on_position_changed(self, position: int) -> None:
        """Turn a move by the user into a period and announce it.

        Parameters
        ----------
        position : int
            New slider position.

        Returns
        -------
        None
            This method updates the period and emits when it changed.
        """
        if position == self.position_of(self._period_us):
            return
        period_us = max(self.period_at(position), self._min_allowed_us)
        if period_us != self._period_us:
            self._period_us = period_us
            self.period_changed.emit(period_us)
