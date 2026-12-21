# Configuration

## Set up your system paths

Launch EffUSIve with:

```bash
uv run effusive
```

Before starting an acquisition, open the **System** panel and check the
fields under **System paths**:

| Field | Location |
|---|---|
| **MATLAB** | Read-only path recorded by the installed MATLAB Engine for Python. |
| **Vantage** | Your Verasonics Vantage installation root, containing `VSX.m`. |
| **EchoFrame** | The directory containing the built `echoframe_mex.*` runtime MEX file. |

The EchoFrame field needs the MEX directory, not just the EchoFrame repository.
Build EchoFrame in its own checkout following
[its instructions](https://github.com/BrainEchoLab/EchoFrame), from the
[`effusive-0.2.0`](https://github.com/sdiebolt/EchoFrame/tree/effusive-0.2.0) tag of the `sdiebolt/EchoFrame` fork: effusive needs
changes that upstream has not merged yet. Or use a prebuilt MEX of that tag that
matches your MATLAB and CUDA versions.

EffUSIve checks the paths and shows a status indicator beside each field. The
MATLAB path comes from Engine's installation metadata, without importing its native
libraries into the viewer. If MATLAB moves, reinstall MATLAB Engine for Python
from the new installation to update that metadata. Saved MATLAB path overrides and
`MATLAB_ROOT` are not used.

Vantage and EchoFrame paths are saved automatically, so you only need to enter them
once unless those installations move. **You do not need an environment file or environment variables.** EffUSIve
also detects its own repository root automatically.

## Measure the DMA link

The **DMA link** group of the **System** panel shows how fast the link from the
Verasonics hardware to the host carries the RF. It caps the depth, and the pre-flight
checks every sequence against it. Until it is measured, EffUSIve assumes 4.9 GiB/s,
what a Vantage 128 carried in December 2026, and the system test of the pre-flight
says so.

With simulation off and the selected probe connected, press **Measure**. EffUSIve
acquires for about 20 s at the lowest transmit voltage, 1.6 V, with a sequence that asks for more RF
than the link carries, and saves the rate the hardware sustains with the date. Press
**Stop** to cancel. If processing, not the link, set the pace, or the link carried
all the sequence asked for, the result is only a lower bound and the setting is left
as it was. Measure again after moving the Vantage to another slot or host, or after
changing the transducer adapter: a 260-D splitting a 128-channel array carries about
half as much.

!!! warning "Before using acquisition hardware"
    EffUSIve is in alpha. Valid paths do not guarantee that your hardware setup is
    compatible; contact the maintainers before experimenting on your system.

## Where settings are saved

User settings are stored in `current_config.toml` in the platform-specific EffUSIve
configuration directory. On Linux, this is usually
`~/.config/effusive/current_config.toml`.

The application creates this file from its shipped defaults on first launch. Use
the interface to change settings rather than editing the shipped
`src/effusive/default_config.toml`.

If startup reports unsupported settings after switching versions or branches,
EffUSIve leaves your saved config unchanged. Back up the file at the path shown
in the error, then remove only the listed settings, or open the file with the
EffUSIve version that supports them.

!!! info "Documentation under construction"
    We're still building this guide. Detailed explanations of acquisition settings,
    storage, simulation, and z-stack configuration are coming soon.

The [Python configuration reference](../api/python/config.md) is available.
