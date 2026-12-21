---
icon: lucide/code
---

# Python API Reference

Reference documentation for the EffUSIve Python package.

<div class="grid cards" markdown>

- **[:lucide-settings: Configuration](config.md)**

    ---

    Dataclasses and loading functions for the two-file config system.

- **[:lucide-share-2: Shared Memory](shared_memory.md)**

    ---

    Session-scoped Python shared-memory segments, layout constants, and the IPC protocol.

- **[:lucide-terminal: CLI](cli.md)**

    ---

    Command-line entry point for the napari viewer.

- **[:lucide-cpu: MATLAB Worker](matlab_worker.md)**

    ---

    Subprocess that runs the MATLAB engine and drives the VSX acquisition loop.

- **[:lucide-radio: Remote Control](client.md)**

    ---

    Client for driving a running Effusive from another program, and the [server](remote_control.md) behind it.

- **[:lucide-move-3d: Motor Controller](motor_controller.md)**

    ---

    Python-side serial controller for manual z-stack motor jogging.

</div>
