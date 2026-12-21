# Experiment Control

A running Effusive can be driven from another program: a script that runs an
experiment, an agent that tunes parameters, or a terminal. The window stays open
and shows everything the program does.

!!! info "Validation"
    Checked on the acquisition machine on 2026-12-21, with Verasonics in simulation
    mode and the real motor: `run`, `wait`, `pause`, `resume`, live `set` and the
    refusal of locked parameters, `record_start` and `record_stop`, `stop` refused
    while recording, `motor_move`, a three-slice `stack_start`, `snapshot` and
    `stop`. Not yet checked with a probe transmitting.

## From a terminal

`effusive ctl` sends one command to the Effusive running on the same computer and
prints the answer as JSON. It exits with status 1 when Effusive refuses.

```bash
effusive ctl help                         # the commands and the parameters
effusive ctl status
effusive ctl set subject=mouse01 run=3
effusive ctl run
effusive ctl wait state=running timeout_s=120
effusive ctl record_start
effusive ctl record_stop
effusive ctl stop
```

## From Python

`effusive.client` needs only the standard library.

```python
from effusive.client import EffusiveClient, EffusiveError

with EffusiveClient() as effusive:
    effusive.call("run")
    effusive.call("wait", state="running", timeout_s=120)
    try:
        effusive.call("set", voltage_v=4.0)
    except EffusiveError as refusal:
        print(refusal)
    paths = effusive.call("snapshot")
```

## Commands

| Command | What it does |
|---|---|
| `help` | Lists the commands and the parameters. |
| `status` | State, frame, motor position and the last error. |
| `get` | Reads parameters: `names=[...]`, or all of them. |
| `set` | Changes parameters, `name=value`, in the unit the name carries. |
| `run`, `stop` | Start and stop the acquisition. |
| `pause`, `resume` | Pause and resume it. |
| `wait` | Answers once `state=` is reached, or fails after `timeout_s`. |
| `record_start`, `record_stop` | Record. `record_start` takes `subject=`, `session=`, `task=`, `acq=`, `proc=` and `run=`. |
| `motor_move` | Moves the motor: `by_mm=` or `to_mm=`. |
| `motor_home` | Homes the motor to 0 mm. |
| `stack_start`, `stack_abort` | Start and abort a z-stack. `stack_start` takes `start_mm=`, `step_mm=`, `slices=`, `frames_per_slice=` and `settle_ms=`. |
| `snapshot` | Saves the images shown as `.npy` and the canvas as `.png`, and returns the paths. Without `folder=`, they go to a cache from which snapshots older than a day are removed. |
| `log` | Last lines of the console. |

The states are `idle`, `starting`, `running`, `paused`, `recording`, `stack` and
`stopping`. `run` answers at once: follow it with `wait state=running`.

## What a program may not do

A command goes through the same control as a click, so it is refused whenever the
control is locked, with the reason the window shows. On top of that:

- **Voltage.** `voltage_v` stops at the limit of the probe, as the slider does,
  and nothing lower. A program can go anywhere up to it without being asked, so
  prepare the setup for that before letting one drive the voltage.
- **Confirmations.** No command opens a dialog. Stopping while recording and
  homing the motor need `confirm=true`.
- **Reach.** Effusive listens on the local machine only, on the port
  `remote_control_port` of the configuration (18861 by default). From another
  computer, run `effusive ctl` over SSH.

## Synchronized recordings

Effusive used to start recordings from
[mpep](https://github.com/cortex-lab/mpep) UDP messages. That server is gone: a
rig that needs it runs
[effusive-mpep-bridge](https://github.com/confusius-tools/effusive-mpep-bridge)
next to Effusive, which listens for mpep and calls `record_start` and
`record_stop`.
