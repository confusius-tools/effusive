# Z-Stacks

A z-stack moves the probe with a motorized stage and records one power Doppler
image per position. Everything is set in the **Z-stack** panel.

!!! info "Documentation under construction"
    The motor controls below are validated on a Zaber stage. The sections on the
    exported files are still to be written.

## Choosing the motor

The **Motor** list offers the serial ports of the computer and
**Dummy (no motion)**, which runs a z-stack without moving anything. The choice is
remembered between sessions. A remembered port that is no longer present is kept
in the list and marked "not found".

When a port is chosen, Effusive asks the motor for three things, none of which
moves it: the length of its travel, whether it is homed, and its position. If
nothing answers as a motor does, the log says so and the travel limits stay
greyed out.

## Homing

The motor knows where it is only after it has found its home sensor, at 0 mm.
It loses that reference when its power is switched off.

- A motor that reports it is homed can be used straight away, and its position
  is shown.
- Otherwise the panel shows **Motor position: not homed** and jogging and
  z-stacks are refused until you press **Home**.

!!! warning
    Homing drives the motor to 0 mm whatever the travel limits are. Check that
    the path to 0 mm is clear before confirming.

## Travel limits

The **Travel limits** slider sets the positions the motor may move to. It spans
the travel the motor reports, and both handles start at its ends. Narrow it to
keep the probe clear of an obstacle. Limits are kept to 0.1 mm, the value shown
next to each handle.

- The limits can be changed while the live view runs, which is usually when you
  can see what the probe might hit. They are locked during a z-stack.
- A jog stops at a limit. A z-stack whose range goes past a limit is refused
  before the motor moves.
- If the motor is outside limits you have just narrowed, it may only move back
  towards them.

## Moving by hand

**<- Back** and **Front ->** move the motor by the **Step size**. Homing and
jogging work with or without a running acquisition, but not during a z-stack, a
recording, or while the acquisition starts or stops.

The knob on the stage also moves the motor. Effusive cannot see that happen, and
the knob ignores the travel limits. After turning it:

- press **Read** to show the new position, or
- press a jog button: Effusive notices the motor is not where it left it, shows
  the new position with a warning and moves nothing. Check the position, then
  jog again.

## Recording a z-stack

Start the acquisition with the play button, then set:

| Setting | Meaning |
|---|---|
| Start position | Position of the first slice [mm]. |
| Step size | Distance between slices [mm]. |
| Slices | Number of positions. |
| Frames / slice | Power Doppler frames recorded at each position. |
| Settle time | Wait after each move before recording [ms]. |

The stack is written as a NIfTI image with a JSON sidecar.
