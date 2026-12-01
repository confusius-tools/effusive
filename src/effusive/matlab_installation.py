"""Locate MATLAB from the installed Engine package without loading its libraries."""

from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path


def get_matlab_root() -> Path:
    """Read the MATLAB location recorded when Engine was installed.

    Returns
    -------
    pathlib.Path
        MATLAB installation root recorded in Engine's `_arch.txt` metadata.
        The directory may no longer exist if MATLAB has moved.

    Raises
    ------
    RuntimeError
        If MATLAB Engine is missing or its installation metadata is unreadable
        or malformed.
    """
    try:
        engine = distribution("matlabengine")
    except PackageNotFoundError as exc:
        raise RuntimeError("MATLAB Engine for Python is not installed.") from exc

    arch_file = Path(str(engine.locate_file("matlab/engine/_arch.txt")))
    try:
        lines = arch_file.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise RuntimeError(
            f"Cannot read MATLAB Engine installation metadata: {arch_file}. "
            "Reinstall MATLAB Engine for Python."
        ) from exc

    bin_dir = Path(lines[1].strip()) if len(lines) == 4 else Path()
    if not bin_dir.is_absolute() or bin_dir.parent.name != "bin":
        raise RuntimeError(
            f"Invalid MATLAB Engine installation metadata: {arch_file}. "
            "Reinstall MATLAB Engine for Python."
        )
    return bin_dir.parent.parent
