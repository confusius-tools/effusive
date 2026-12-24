[![PyPI version](https://img.shields.io/pypi/v/effusive?style=flat-square&color=d93a54&label=PyPI)](https://pypi.org/project/effusive/)
[![Python versions](https://img.shields.io/pypi/pyversions/effusive?style=flat-square&color=0099e5&logo=python&logoColor=white)](https://pypi.org/project/effusive/)
[![License](https://img.shields.io/github/license/confusius-tools/effusive?style=flat-square&color=3ad9a4)](https://github.com/confusius-tools/effusive/blob/main/LICENSE)
[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.22555686-8b7ff7?style=flat-square)](https://doi.org/10.5281/zenodo.22555686)
[![Discord](https://img.shields.io/badge/Discord-join-5865F2?style=flat-square&logo=discord&logoColor=white)](https://discord.gg/mZd87tgmy2)

# EffUSIve

> [!WARNING]
> **Alpha status** — EffUSIve is in alpha and under active development. Use it at your
> own risk, especially on acquisition hardware. If you want to start experimenting with
> it, please contact the maintainers.

EffUSIve is an acquisition and control application for functional ultrasound
imaging (fUSI) on Verasonics Vantage systems. It provides a [napari](https://napari.org/)-based interface for
configuring acquisitions, visualizing B-mode and power Doppler images in real time, and
recording fUSI data. EffUSIve builds on
[EchoFrame](https://github.com/BrainEchoLab/EchoFrame) for high-performance ultrasound
beamforming and acquisition.

For post-acquisition exploration and analysis, see the companion project
[ConfUSIus](https://confusius.tools/).

## Features

- **Live Viewing**: Watch B-mode and power Doppler images in napari while you set up
  and run an acquisition.
- **Recording and Storage**: Record your data and organize it with BIDS-like names and
  metadata.
- **Experiment Control**: Drive a running EffUSIve from a script, an agent or a
  terminal.
- **Z-Stacks**: Acquire a stack of slices with motor control and export it to NIfTI.

## Requirements

- Linux or Windows.
- Python 3.11 with `uv`.
- MATLAB R2024a.
- Verasonics Vantage software 5.0.0.
- [EchoFrame](https://github.com/BrainEchoLab/EchoFrame), built from the
  [`effusive-0.2.0`](https://github.com/sdiebolt/EchoFrame/tree/effusive-0.2.0) tag of the `sdiebolt/EchoFrame` fork. effusive needs the
  RF time-tag check and fixes that are still open upstream (EchoFrame PRs #18, #32, #39
  and #41), and refuses to start with a MEX that lacks the check.

## Quick Start

On Windows, effusive needs administrator rights for storage. Started from a normal
terminal, it asks for them and reopens as administrator in a new console.

```bash
uv run effusive
```

On first launch, open the **System** panel and set the **MATLAB**, **Vantage**, and
**EchoFrame** paths. The EchoFrame path must point to the directory containing the
built `echoframe_mex.*` file, not just its repository root. These settings are saved
automatically; you do not need to configure environment variables.

Then click the play button in the napari sidebar. The UI stays in `Starting...`
until the first frame arrives from MATLAB.

## Configuration

Defaults ship in `src/effusive/default_config.toml`. User settings persist in
`platformdirs.user_config_dir("effusive")` as `current_config.toml`
(for example `~/.config/effusive/current_config.toml` on Linux).

Config covers probe defaults, acquisition settings, storage path,
simulate mode, z-stack defaults, BIDS-like metadata, and the last crop ROI.

The [documentation](https://confusius.tools/effusive/) is being rewritten; until its
user guide is back, this README is the reference.

## Citing EffUSIve

If you use EffUSIve in your research, please cite the software:

> Le Meur-Diebolt, S., Florescu, S., Krumin, M., Demi, A., Landemard, A., Bimbard, C.,
> Carandini, M., & Kruizinga, P. (2026). EffUSIve. *Zenodo*.
> https://doi.org/10.5281/zenodo.22555686

The same metadata is in [`CITATION.cff`](CITATION.cff).

## Development

```bash
uv sync            # Install dependencies (needs MATLAB R2024a).
just test          # Run tests.
just pre-commit    # Run linting, formatting, type and docstring checks.
just docs          # Build the documentation.
```

## License

EffUSIve is released under the [BSD 3-Clause License](LICENSE), from the release
after 0.2.0. Earlier releases are under the GNU General Public License v3.0.

Five MATLAB files in `+effusive/+echoframe/` are adapted from
[EchoFrame](https://github.com/BrainEchoLab/EchoFrame) and stay under the GNU Lesser
General Public License, version 3 or later, as their headers say:
`configureEchoFrameStorageSpecs.m`, `initializeImageReconstruction.m`,
`prepareFourierBeamforming.m`, `translateVsxToEchoFrameStructs.m` and
`validateEchoFrameStructs.m`. The LGPL text is in
[`LICENSES/LGPL-3.0-or-later.txt`](LICENSES/LGPL-3.0-or-later.txt); it builds on the GPL,
kept in [`LICENSES/GPL-3.0-or-later.txt`](LICENSES/GPL-3.0-or-later.txt).
