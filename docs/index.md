---
hide:
    - navigation
    - toc
---

<!-- Suppress the auto-injected page-title h1 from Zensical's content template.
     Visually hidden (not display:none) so screen readers still see the h1. -->
<h1 class="sr-only">EffUSIve</h1>

<div class="hero-banner" markdown>

<p class="hero-title">Ef<span class="fusi-accent">fUSI</span>ve</p>

<p class="hero-tagline">Acquisition and control for functional ultrasound imaging on Verasonics Vantage systems.</p>

<div class="hero-badges" markdown="span">
[![PyPI version](https://img.shields.io/pypi/v/effusive?style=flat-square&color=d93a54&label=PyPI)](https://pypi.org/project/effusive/){ target="_blank" rel="noopener noreferrer" }
[![Python versions](https://img.shields.io/pypi/pyversions/effusive?style=flat-square&color=0099e5&logo=python&logoColor=white)](https://pypi.org/project/effusive/){ target="_blank" rel="noopener noreferrer" }
[![License](https://img.shields.io/github/license/confusius-tools/effusive?style=flat-square&color=3ad9a4)](https://github.com/confusius-tools/effusive/blob/main/LICENSE){ target="_blank" rel="noopener noreferrer" }
[![DOI](https://img.shields.io/badge/DOI-10.5281%2Fzenodo.22555686-8b7ff7?style=flat-square)](https://doi.org/10.5281/zenodo.22555686){ target="_blank" rel="noopener noreferrer" }
[![Discord](https://img.shields.io/badge/Discord-join-5865F2?style=flat-square&logo=discord&logoColor=white)](https://discord.gg/mZd87tgmy2){ target="_blank" rel="noopener noreferrer" }
</div>

</div>

!!! warning "Alpha Status"
    EffUSIve is in **alpha** and under active development. Use it at your own risk,
    especially on acquisition hardware, and contact the maintainers before trying it on
    your system. Join us on [Discord](https://discord.gg/mZd87tgmy2) or open an [issue
    on GitHub](https://github.com/confusius-tools/effusive/issues) for questions and
    feature requests.

!!! info "Documentation under construction"
    The user guide, architecture notes and API reference are being rewritten. Until
    they are back, the [README](https://github.com/confusius-tools/effusive#readme)
    covers the requirements, launch and configuration.

## :lucide-rocket: Features

EffUSIve sets up acquisitions, shows live B-mode and power Doppler images, and records
fUSI data from a [napari](https://napari.org/) interface. It builds on
[EchoFrame](https://github.com/BrainEchoLab/EchoFrame) for beamforming and acquisition.

<div class="grid cards" markdown>

-   :lucide-app-window:{ .lg .middle } **Live Viewing**

    ---

    Watch B-mode and power Doppler images in napari while you set up and run an
    acquisition.

-   :lucide-hard-drive:{ .lg .middle } **Recording and Storage**

    ---

    Record your data and organize it with BIDS-like names and metadata.

-   :lucide-radio:{ .lg .middle } **Experiment Control**

    ---

    Drive a running EffUSIve from a script, an agent or a terminal.

-   :lucide-move-3d:{ .lg .middle } **Z-Stacks**

    ---

    Acquire a stack of slices with motor control and export it to NIfTI.

-   :lucide-brain:{ .lg .middle } **Analysis with ConfUSIus**

    ---

    Explore and analyze your recordings with the companion project
    [ConfUSIus](https://confusius.tools/).

</div>
