"""MATLAB engine subprocess of the endurance benchmark.

Runs apart from the napari process, like `matlab_worker`, so that MATLAB's bundled Qt
libraries never enter the viewer. It starts MATLAB, builds the sequence as acquisition
does and calls `effusive.benchmark.measureEndurance`, which writes its timings to
`resultFile` as JSON. No Verasonics hardware is needed.

Usage:

```bash
python -m effusive.endurance_worker '<JSON config string>'
```

The configuration is the worker configuration of an acquisition (see `matlab_worker`)
plus `samplingMode`, `resultFile`, the stream flags `saveRF`, `saveBF`, `savePDI` and
`saveRFTimeTag`, and optionally `enduranceGiB` and `maxSeconds`.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from effusive.matlab_installation import get_matlab_root

_EFFUSIVE_ROOT = Path(__file__).resolve().parent.parent.parent
"""Repository root, which holds the `+effusive` MATLAB package."""

REQUIRED_KEYS = ("echoFrameMexRoot", "vantageRoot", "storagePath", "resultFile")


def _prepare_matlab_environment(matlab_root: Path) -> None:
    """Make the MATLAB libraries loadable, as `matlab_worker` does.

    Parameters
    ----------
    matlab_root : pathlib.Path
        Installation MATLAB Engine for Python was installed from.
    """
    if sys.platform == "win32":
        library = str(matlab_root / "bin" / "win64")
        existing = os.environ.get("PATH", "")
        os.environ["PATH"] = library + (";" + existing if existing else "")
        return
    library = str(matlab_root / "bin" / "glnxa64")
    existing = os.environ.get("LD_LIBRARY_PATH", "")
    os.environ["LD_LIBRARY_PATH"] = library + (":" + existing if existing else "")


def main(cfg: dict) -> int:
    """Run the benchmark in MATLAB.

    Parameters
    ----------
    cfg : dict
        Worker configuration, see the module docstring.

    Returns
    -------
    int
        Process exit code: 0 when the result file was written, 1 otherwise.
    """
    missing = [key for key in REQUIRED_KEYS if not str(cfg.get(key, "")).strip()]
    if missing:
        print(f"[endurance] Missing configuration: {', '.join(missing)}.", flush=True)
        return 1
    matlab_root = get_matlab_root()
    if not matlab_root.is_dir():
        print(
            f"[endurance] MATLAB Engine's installation does not exist: {matlab_root}. "
            "Reinstall MATLAB Engine for Python.",
            flush=True,
        )
        return 1
    _prepare_matlab_environment(matlab_root)

    import matlab.engine  # noqa: PLC0415  (import after the environment is set)

    print("[endurance] Starting MATLAB...", flush=True)
    engine = matlab.engine.start_matlab()
    try:
        engine.addpath(str(Path(cfg["echoFrameMexRoot"])), nargout=0)
        engine.addpath(str(_EFFUSIVE_ROOT), nargout=0)
        engine.eval(
            f"effusive.vantage.activateVantage('{cfg['vantageRoot']}');", nargout=0
        )
        engine.workspace["benchmarkCfgJson"] = json.dumps(cfg)
        print("[endurance] Measuring...", flush=True)
        engine.eval(
            "effusive.benchmark.measureEndurance(jsondecode(benchmarkCfgJson));",
            nargout=0,
        )
    except Exception as exc:
        print(f"[endurance] Benchmark failed: {exc}", flush=True)
        return 1
    finally:
        engine.quit()
    if not Path(cfg["resultFile"]).is_file():
        print("[endurance] MATLAB finished without writing a result.", flush=True)
        return 1
    print("[endurance] Done.", flush=True)
    return 0


if __name__ == "__main__":
    try:
        worker_cfg = json.loads(sys.argv[1] if len(sys.argv) > 1 else "{}")
    except json.JSONDecodeError as exc:
        print(f"[endurance] Bad JSON configuration: {exc}", file=sys.stderr)
        sys.exit(1)
    sys.exit(main(worker_cfg))
