"""Viewer text for the RF time-tag integrity of the acquisition."""

from __future__ import annotations

from effusive.shared_memory import TimeTagIntegrity

CORRUPTED_COLOR = "#ff5a5a"
"""Colour of the text when an ensemble was corrupted, as for a recording."""

DELAYED_COLOR = "#f0b04a"
"""Colour of the text when the acquisition was late, as for a pause."""


def _plural(count: int, noun: str) -> str:
    """Return `count` with `noun`, pluralized.

    Parameters
    ----------
    count : int
        Number of things.
    noun : str
        Singular noun.

    Returns
    -------
    str
        For example `"1 gap"` or `"3 gaps"`.
    """
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _format_duration(seconds: float) -> str:
    """Format a time lost, in milliseconds below one second.

    Parameters
    ----------
    seconds : float
        Duration [s].

    Returns
    -------
    str
        For example `"850 ms"` or `"1.2 s"`.
    """
    if seconds < 1.0:
        return f"{seconds * 1e3:.0f} ms"
    return f"{seconds:.1f} s"


def format_integrity(integrity: TimeTagIntegrity) -> tuple[str, str] | None:
    """Describe the integrity counts as text and a colour for the viewer.

    The text is shown only when something is wrong, so a healthy acquisition has no
    text at all. Corruption outranks delay: it is red, and a delay then follows in
    the same text.

    Parameters
    ----------
    integrity : TimeTagIntegrity
        Counts published by MATLAB.

    Returns
    -------
    tuple[str, str] or None
        The text and its colour, or None when nothing is wrong.
    """
    parts: list[str] = []
    if integrity.n_corrupted > 0:
        parts.append(
            f"RF corrupted in {_plural(integrity.n_corrupted, 'ensemble')} "
            f"(last: #{integrity.last_corrupted})"
        )
    if integrity.n_delayed > 0:
        parts.append(
            f"Acquisition delayed: {_plural(integrity.n_delayed, 'gap')}, "
            f"{_format_duration(integrity.lost_time_s)} lost"
        )
    if not parts:
        return None
    color = CORRUPTED_COLOR if integrity.n_corrupted > 0 else DELAYED_COLOR
    return " • ".join(parts), color


def append_to_info(
    info_text: str, problem: tuple[str, str] | None
) -> tuple[str, str | None]:
    """Put the integrity text after the frame and time text, as another dotted part.

    Parameters
    ----------
    info_text : str
        Frame and time text, such as `"Frame 118 \u2022 t = 12.300 s"`.
    problem : tuple[str, str] or None
        Text and colour from `format_integrity`, or None when nothing is wrong.

    Returns
    -------
    tuple[str, str or None]
        The text to show and the colour of the whole line, which is None, meaning
        the neutral colour, when nothing is wrong.
    """
    if problem is None:
        return info_text, None
    text, color = problem
    return f"{info_text} \u2022 {text}", color
