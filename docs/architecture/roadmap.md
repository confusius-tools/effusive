---
icon: lucide/map
---

# Acquisition Roadmap

This page collects the design decisions for making long, high-framerate acquisitions
robust and cheap to store. It follows the recommendations of Lowerison et al.,
*Programming Continuous, High Framerate, and Long-Duration Data Acquisitions on the
Verasonics Ultrasound System* (bioRxiv, 2026), and builds on what EchoFrame already
provides.

EffUSIve is an alpha application: breaking changes are preferred over compatibility
layers. Everything on this page is a plan unless it is marked **Done**.

!!! warning "Hardware-sensitive"
    Acquisition, storage and motor changes can lose data or move hardware. Every item
    that touches the event loop, the receive ring or the writers needs the smoke flows
    from `AGENTS.md` (run/stop, freeze/resume, recording, crop, z-stack) before it is
    considered finished. EchoFrame and VSX are external: changes to them are proposed
    upstream, not made from this repository.

## Status

| # | Workstream | Status |
|---|------------|--------|
| 1 | [Receive ring and RF queue depth](#1-receive-ring-and-rf-queue-depth) | **Done**, tested on hardware; page-locking the ring up front is proposed upstream |
| 2 | [RF integrity checking](#2-rf-integrity-checking) | Layer 1 **done**, tested on hardware; layers 2 and 3 designed |
| 3 | [Pre-flight budget and drive benchmark](#3-pre-flight-budget-and-drive-benchmark) | Tiers 0, 1 and 2 **done**, tested on hardware; the drive rate is not used by tier 1 yet |
| 4 | [Quantized TX/RX period](#4-quantized-txrx-period) | **Done**, tested on hardware |
| 5 | [Storage backend: io_uring, padding, O_DIRECT](#5-storage-backend) | Needs a Linux benchmark |
| 6 | [Zarr sink](#6-zarr-sink) | Designed, needs EchoFrame change |
| 7 | [Write benchmark](#7-write-benchmark) | **Done**, tested on hardware |
| 8 | [Hardware accumulation](#8-hardware-accumulation) | Designed, needs hardware experiments |
| 9 | [RF snapshot clipping display](#9-rf-snapshot-clipping-display) | **Done**, tested on hardware |
| 10 | [EchoFrame options as specs, not environment variables](#10-echoframe-options-as-specs) | Idea |
| 11 | [Reconstruction and clutter-filter parameters](#11-reconstruction-and-clutter-filter-parameters) | Idea |

The hardware results are in the [test plan](hardware-test-plan.md#results). Next:
running the DMA measurement on hardware ([workstream 7](#dma)), page-locking the ring up
front, then 5/6 and 8.

## 1. Receive ring and RF queue depth

### The problem

RF is written asynchronously straight out of the Verasonics receive ring. A queued
write is only safe while the ring has not wrapped onto that buffer. EffUSIve used a
2-deep ring with a hard-coded 16-deep RF write queue, which breaks EchoFrame's own rule
(`init_storage.m`): the queue depth must not exceed the ring depth. This is the DMA race
of the paper, and it corrupts stored RF without any other sign.

### Decision

- `nBuffers` is the ring depth and the RF queue depth: up to **4**, as many as fit in
  4 GiB, rounded down to an even number. The Vantage stalls on a frame that crosses
  4 GiB of receive buffer, and VSX refuses an odd number of frames other than 1. The
  default ensemble (1.18 GB) therefore gets 2 buffers, and 105 repeats get 4.
- `configureEchoFrameStorageSpecs` raises `effusive:rfQueueExceedsRing` if
  `numberOfBuffers - 1 >= nBuffers`. `EF_RF_STORAGE_BUFFERS`, an environment variable
  read by `echoframe_mex` on every `init` and `re-init` that replaces the queue depth,
  is applied to that check too.
- `ReceiveSpec.nBuffers` is no longer overwritten in `validateEchoFrameStructs`.
- RF is written straight from the receive ring, with no slot ring of its own, and
  `storeBuffer` waits for the previous RF write, so one RF write is in flight at most.

### Costs and risks

- Host RAM: up to 4 GiB of ring, page-locked.
- The Event array grows with `nBuffers`; VSX accepted it at 4 buffers.
- `simulateMode=2` playback needs at least `nBuffers` frames in `RcvData`.

### GPU memory on small GPUs

`nBuffers` does not change GPU memory: in the current EchoFrame source it only sizes the
storage write queues. The default ensemble (30 angles × 300 repeats) needs about 8.1 GiB
of GPU memory for its buffers, and about 9.0 GiB with the CUDA context and an allowance
for transient workspace. EchoFrame's own
`check_gpu_memory_fit` gives only 6.2 GiB for it, because it leaves out the raw and the
formatted RF (3.3 GiB), which is why it did not predict the out-of-memory failures. On a
12 GiB GPU that also drives a desktop, `echoframe_mex('init')` fails with a CUDA
out-of-memory error; use a smaller ensemble there (for example 114 repeats, or 250 with
7.7 GiB). The pre-flight budget ([workstream 3](#3-pre-flight-budget-and-drive-benchmark))
counts the real buffers.

This is the failure the tier-0 GPU-fit check of
[workstream 3](#3-pre-flight-budget-and-drive-benchmark) is meant to catch before
starting.

### On hardware

Effusive sets `EF_STORAGE_SLOT_RINGS_{BF,PDI,TIMETAG}=1` and `EF_PIN_RF=1` before
EchoFrame initializes. A 5-minute recording with every stream on kept every ensemble
intact, and the time tags step evenly (see the [test plan](hardware-test-plan.md#results)).

Page-locking cuts the host-to-GPU copy of a 1.18 GB ensemble from 202 to 161 ms, but
`EF_PIN_RF` locks each buffer on its first use, which costs about 53 ms and shows as a
short delay at the start. [EchoFrame#36](https://github.com/BrainEchoLab/EchoFrame/issues/36)
proposes a `pinRF` command, called once from a Process with `srcframenum = 0` (the whole
receive buffer), so the ring is locked before the first ensemble.

## 2. RF integrity checking

The hardware writes a 32-bit time tag (25 µs ticks) into the first two samples of every
channel of every TX/RX event. EffUSIve enables tags and shows the first one, but never
validates them. The only channel read is channel 1 of the first event, so a
channel-wise race (the paper's Fig. 1c) is invisible.

### Terms

Everything is counted in **ensembles**: one ensemble is one RF super-frame, which is also
one power Doppler image.

- **Corrupted ensemble:** the tags of an ensemble disagree across channels, or are not
  monotonic. In a healthy run every channel carries the same tag for an event, so a
  spread above zero means the buffer mixes data from two moments: a DMA race.
- **Gap:** the time since the previous ensemble is longer than
  `nTx × nRepeats × period`. A stall is legitimate (a slow write pauses the hardware),
  but it should be visible. It is reported with the total time lost.

### Three layers

What each layer can see depends on what is stored. EchoFrame's saved timestamp stream
(`*_rftimestamps.dat`) holds **channel 0 only**, one value per TX/RX event, in seconds,
copied at processing time.

1. **Live check, on the GPU in EchoFrame**, on the RF in device memory. It reads the tag
   of **every event on every channel** and reports (EchoFrame, `time_tag_check_gpu` and
   `time_tag_check`, described by the optional `ReceiveSpec.hasTimeTags` field and read
   with `echoframe_mex('time_tag_report')`):
    - **Corruption** is a part of the buffer that comes from another ensemble, so its tags
      are whole ensembles away from the rest: channels that disagree on the tag of an
      event, spans that differ between channels, or time stepping backwards. Every event
      is checked, so a block inside the time series of some channels, whole-channel
      blocks, a prefix or a suffix of memory, and a single bad tag are all found, with the
      first bad event and how many there were.
    - **Delays** are a stall of the sequencer: one step longer than the event period, with
      the event it happened at and its size (`maxStepEvent`, `maxStepErrorSeconds`), a
      span longer than expected, or a gap since the previous ensemble longer than one
      period. The shortest step (`minStepEvent`) locates a backward step the same way.
    - **Why the GPU.** What a race does to the buffer is not known: the transfer is a
      single DMA with precomputed scatter-gather lists and per-channel rates, so channels
      may be streamed in parallel or in groups, and the paper's real example (Fig. 1c)
      shows channel data mixed from two sets of events, which its synthetic model
      approximates with random blocks of 8 contiguous channels. A check that reads every
      event does not need to guess the shape. On the CPU that costs 10 to 25 ms on the
      clinic protocol, too much for the loop. On the GPU it takes **about 0.23 ms** on
      1.18 GB with 128 channels and **0.29 ms** on 1.7 GB with 1024 channels (RTX 5070,
      caches cold), against 28 to 36 ms for the host-to-device copy, and enabling it was
      not measurable in the full `process()` call.
    - **The right data.** It reads the device copy, which is what the beamformer uses, so a
      corruption that happens *during* the host-to-device copy shows too. A check on the
      host buffer before the copy would miss it. The result is collected after the PDI
      transfer, which already waits for the GPU, so it adds no wait.
    - **Verified** against a plain CPU reading of the same tags: 728 patterns, shapes and
      random-tag cases agree exactly in every field, and the MATLAB harness
      `verify_time_tag_check` passes through the MEX on the GPU.
    - **Settings are facts about the data, not a switch.** `ReceiveSpec` gains the optional
      fields `hasTimeTags` (default false), `transmitReceiveTimeMus` (the expected step,
      which effusive already sets as the integer passed to `timeToNextAcq`, see
      [workstream 4](#4-quantized-txrx-period)) and `timeTagTickSeconds` (default 25 µs, from
      the Verasonics manual, shared with the stored timestamps). There is no enable flag:
      the check runs whenever `hasTimeTags` is true.
    - This is the only layer that sees cross-channel corruption, and it works whether or
      not RF or timestamps are saved.
2. **Timestamp-file check after a recording**, from `*_rftimestamps.dat` alone, so no RF
   is needed: event-to-event spacing, gaps between ensembles, lost time, monotonic
   order. It cannot see channel mismatches or the RF write path. If the file was not
   saved, it says so. The plan is to always save timestamps outside simulation.
3. **RF file read-back**, only when RF was saved: a few events per ensemble across all
   channels, the one test of the asynchronous write path. Dropped: checking past
   recordings is not needed. For new ones, EchoFrame's write verifier
   (`EF_STORAGE_VERIFY`) sees a buffer that changes during its write; keeping it on and
   showing its count is the alternative, if writes turn out to be at risk.

The live check only makes sense on real hardware (in simulation the tags are zeros) or in
playback of an `RcvData` file that carries tags, so effusive enables it only there, and not
under accumulation until the tags there are understood.

### UI

Implemented. The text is added to the frame and time line at the **bottom left of the
viewer**, after a dot, like the other parts of that line: `Live view  •  Frame 120  •
t = 12.300 s  •  RF corrupted in 3 ensembles (last: #118)`. It is absent while everything
is healthy, and when it appears the whole frame line takes its colour:

- Amber: `Acquisition delayed: 2 gaps, 1.2 s lost` (milliseconds below one second).
- Red: `RF corrupted in 3 ensembles (last: #118)`. Corruption outranks delay, and when
  both happened the text shows both, in red.

It appears on hardware only (`ReceiveSpec.hasTimeTags`), because simulation carries no
tags.

A pause makes the next ensemble late by design: after a freeze/resume, or a storage
re-initialization (a recording starting or ending, crop, new experiment), effusive ignores
one `delayed` verdict. The report carries `hasPreviousEnsemble` and the gap, so EchoFrame
needs no special handling. `corrupted` is never ignored, and a stall inside that one
ensemble is lost with the gap, which is rare enough not to matter.

The counts restart when a recording or a z-stack starts and when it ends, as well as
when acquisition starts, so the text describes the recording or z-stack in progress, or
the live view otherwise. Each
corrupted or delayed ensemble is written to the log with what was wrong (the events with
disagreeing channels and the first of them, a step backwards, or the time lost before and
inside the ensemble). The first 20 of each kind are logged, then every 100th, so a
persistent fault does not flood the log, and all of them are counted. The end of a
recording logs one summary line, for example
`RF time tags: 300 ensembles checked, 1 corrupted, 2 delayed (0.20 s lost).`

Ensembles are numbered by the checked ensembles since the last restart, not by the
displayed frame number: an ensemble that has no frame to show, such as the one that
applies an SVD threshold update, is counted and numbered but never displayed.

How it works: `effusive.rf.updateTimeTagIntegrity` reads `echoframe_mex('time_tag_report')`
after every processed ensemble, and the pure `effusive.rf.nextTimeTagIntegrity` folds it
into the counts. `publishProcessedFrame` writes the counts to `cf_meta` (bytes 45 to 60,
and bit 2 of the runtime flags), and the viewer formats them (`effusive.napari.integrity`) and appends them to the frame line.
The MATLAB logic has `matlab.unittest` tests in `tests/matlab`.

On hardware, freezing, resuming and recording showed nothing, and a 2.5 s stall of the
worker showed `Acquisition delayed: 1 gap, 1.9 s lost`. It needs the time-tag check of
[EchoFrame#18](https://github.com/BrainEchoLab/EchoFrame/pull/18), which is not merged yet.

### Policy for a corrupt ensemble

Process, display and save it anyway. Skipping `process` would misalign the PDI/BF/RF file
indices, and the raw RF is the evidence. **Nothing is flagged in the saved data for now**:
there is no per-recording sidecar for fUSI recordings yet (only `_seq.mat` and the
session-level `scans.tsv` rows). Once the [Zarr sink](#6-zarr-sink) exists, the per-ensemble
result goes into its `integrity` array and attributes. Z-stack slice averaging should skip
corrupted frames and re-acquire them.

### Testing without hardware

The checks are pure functions of a tag array, so they are tested with synthetic tags:
a healthy run, a gap, a corrupted block in the middle, a block on the first or last event,
and a mismatch on a single channel. The whole pipeline can be exercised in playback with
an `RcvData` file generated with planted tags, which shows the overlay and the log lines.
Simulation itself cannot record real tags.

### Open

How accumulation affects the tags (see [Hardware accumulation](#8-hardware-accumulation)).
Accumulation adds raw words in the hardware's memory, so the tag words may be summed;
the manual does not say. To be measured on the system. The notes in
`vantage/reverse_notes` contain nothing about it.

## 3. Pre-flight budget and drive benchmark

| Tier | When | Cost | Checks |
|------|------|------|--------|
| 0: budget | Live as controls change, and at sequence build | Instant | GB/s, ensemble bytes against the 2 GiB super-frame limit, ring RAM against host RAM, queue ≤ ring, TX/RX period against depth round-trip, GPU fit |
| 1: record | On Record with RF saving | Seconds | Free space ≥ duration × rate × 1.1, drive fullness, cached drive rate against required rate |
| 2: drive benchmark | Explicit button | Minutes | Sustained write rate after the SLC cache is exhausted, cached per path |

- Tier 0 is a pure Python `compute_acquisition_budget(config)` with pytest tests, shown
  as a green/amber/red readout above the console. MATLAB re-asserts the hard limits
  at startup against shared test fixtures. Errors (data-loss conditions) block;
  warnings do not.
- **DMA throughput belongs in tier 0.** RF rate against `system.dma_bandwidth_gib_s`:
  warn above 70%, error above 95%.
- **GPU fit belongs in tier 0.** The out-of-memory failure above would have been
  caught by it. Port the arithmetic of EchoFrame's `check_gpu_memory_fit`, and query
  free VRAM with `nvidia-smi`.
- Tier 2 is the **system test** button of the pre-flight group
  ([Write benchmark](#7-write-benchmark)), the real end-to-end path. Results are cached
  with a timestamp and invalidated when free space changes a lot.

### Implemented

**Tier 0, the budget.** `effusive.budget.compute_acquisition_budget` is a pure function of
the controls and of what it could read about the machine. The Pre-flight checks group,
above the console, sums it up in one line with the system test while idle, and opens
on its details. The viewer shows Ready in green, Pre-flight
warnings in amber, or Pre-flight errors in red. These update as controls change and the
resource checks run again after the worker stops, not during acquisition. The budget checks:

| Check | Error when | Warning when |
|-------|------------|--------------|
| Receive buffer limit | one RF ensemble is above 2 GiB | above 90% of it |
| Pinned host memory (receive ring and BF slots) | above 80% of the host RAM | above 50% |
| GPU memory (EchoFrame Fourier and covariance-PDI buffers, plus the CUDA context and an allowance for transient workspace) | the estimate exceeds the free VRAM | above 85% of it |
| RF write queue against the receive ring | `EF_RF_STORAGE_BUFFERS` is deeper than the ring | |
| TX/RX period against the round trip to the end of the receive window (VSX acquires a deeper window than the depth requested) | the period is shorter | |

The Pre-flight checks group includes RF ensemble duration, size, and throughput.
Data to save shows only the estimated write rate for the checked streams, including
while acquisition is running. Free VRAM comes from `nvidia-smi`, as
in EchoFrame, and a reading is reused for 3 s, so dragging a slider does not call it at
every step. Pressing Run reads it again. **An error disables Run** with the reason in its
tooltip, and the start is refused with the reason in the log. Warnings do not block.

The thresholds of the host memory (50% and 80%) and of the GPU warning (85%) are
judgement calls, not measurements. Everything else is a limit of the hardware or of
EchoFrame.

The arithmetic is tested against `tests/fixtures/budget_from_matlab.json`. The receive
samples come from `configureReceiveSpec` (48 cases); MATLAB also asserts the 2 GiB
limit when the sequence is built. The fixture contains five reference sizes from
EchoFrame's `check_gpu_memory_fit` for the GPU buffers it covers. Effusive also counts
raw and formatted RF and covariance PDI scratch buffers, which that estimate missed.
GPU workspace and CUDA context overhead are covered by a heuristic margin, not measured.

**Tier 1, recording.** When a recording starts, the free space of the drive that holds the
storage folder is compared with the write rate of the streams chosen, with a 10% margin:
less than a minute of recording is refused, less than ten minutes draws a warning, and the
log is not touched otherwise. A folder that does not exist yet is judged by its nearest
existing parent.

**Tier 2** is the system test of [workstream 7](#7-write-benchmark).

**Not implemented.** Tier 1 does not use the system test's settled rate to predict how
long a recording can run before the drive falls behind, and EchoFrame's
`check_storage_headroom` summary is not shown after a recording.

**Checking the memory estimate.** It was measured, not assumed. On an RTX 5070, with the
MEX of the EchoFrame branch and the effusive default of 256 IQ samples, 128 channels and a
256 × 256 grid, the memory the MATLAB worker held after `init` (per process, from
`nvidia-smi`) was:

| Angles × repeats | Measured | Buffers + 0.45 GiB context | EchoFrame's `check_gpu_memory_fit` |
|------------------|----------|----------------------------|-------------------------------------|
| 1 × 16 | 0.43 GiB | 0.48 GiB | 0.02 GiB |
| 5 × 100 | 0.97 GiB | 1.00 GiB | 0.31 GiB |
| 10 × 100 | 1.40 GiB | 1.43 GiB | 0.57 GiB |
| 15 × 150 | 2.55 GiB | 2.56 GiB | 1.23 GiB |
| 20 × 200 | 4.11 GiB | 4.12 GiB | 2.16 GiB |
| 30 × 200 | 5.82 GiB | 5.83 GiB | 3.19 GiB |
| 30 × 250 | 7.19 GiB | 7.13 GiB | 3.98 GiB |
| 30 × 300 | out of memory with 8.1 GiB free | needs 8.5 GiB | 4.8 GiB |

The buffers of the model plus a fixed CUDA context of about 0.45 GiB reproduce what the
worker held to within 64 MiB at every size. The old estimate was about 55% of it, which is
why it passed what then ran out of memory. The earlier 30% multiplier asked for about
2 GiB more than the default needs, and it would have refused 250 repeats on a GPU with
8 GiB free, where it runs, so it was replaced by the measured fixed overhead: the context
(0.45 GiB) and 0.5 GiB for workspace that is allocated and freed during `init`, which
raised the memory in use on the GPU by up to 0.36 GiB above what the worker kept. The
measurements are in `tests/test_budget.py`.

To check it on any machine, with the GPU otherwise idle:

```bash
uv run python -m effusive.gpu_probe            # uses the saved settings
uv run python -m effusive.gpu_probe --repeats 200 --angles 30   # or name them
```

then press Run in Effusive. It watches `nvidia-smi`, counts only the processes that
appear, and reports what the worker took next to the estimate for the same settings. It
says so when the estimate is too low. What it cannot see is memory that other programs
take later, which is why the check also warns above 85% of the free memory.

**Units.** Every size and rate in the readouts is in binary units (GiB, MiB, KiB), as
`nvidia-smi` and the 2 GiB receive limit are, so no message mixes GB with GiB. The storage
panel follows the same convention.

**What the first numbers say.** On a 12 GiB GPU that also drives a desktop, the GPU, not
the 2 GiB receive limit, is what binds. For the L22-14v at 15.625 MHz, 12 mm and 30
angles, the estimate is about 9.0 GiB at 300 repeats, 7.7 GiB at 250 and 6.3 GiB at 200.
Simulation uses the same EchoFrame reconstruction path.

## 4. Quantized TX/RX period

`timeToNextAcq` takes integer microseconds (10 to 4,190,000). EffUSIve rounds
`1e6 / txrxFrameRate` itself and then keeps the nominal rate in `TransmitSpec`,
`dopplerSamplingFrequency` and the metadata.

### Decision

- Round the period **up**, so the realized rate never exceeds the requested one (the
  safe direction for acoustic output). 12 kHz becomes 84 µs (11,905 Hz) rather than the
  current 83 µs (12,048 Hz).
- MATLAB always receives the integer period. `TransmitSpec.txrxFrameRate` and
  `dopplerSamplingFrequency` carry the realized rate, and so does the saved metadata.

### Controls

- Pure function `quantize_txrx_rate(rate_hz) -> (period_us, rate_hz)` with pytest tests.
- The slider runs over integer periods (inverted so right is faster).
- The spinbox is a `QDoubleSpinBox` subclass showing Hz. Arrow steps move one
  microsecond of period. Typed values snap when editing finishes, not while typing.
- The tooltip always explains that the sequencer takes whole microseconds. After a snap
  it adds the typed and realized values, for example "15,000 Hz → 14,925.4 Hz (67 µs)".
- The frame rate wins over the imaging depth: the maximum depth follows the selected
  period, and raising the rate lowers a depth that no longer fits, with a log line. The
  rate is never changed for the depth, because it is the acoustic safety parameter.

### Implemented

- `effusive.txrx_timing`: `quantize_txrx_rate`, `period_to_rate` and
  `min_txrx_period_us`, with tests. A request within 0.05 Hz above a realizable rate
  snaps to it, so that the rate shown to 0.1 Hz can be typed back without drifting a
  microsecond down.
- `TxrxRateSpinBox` and `LogPeriodSlider` in the Sequence panel. Both run from 10 µs, the
  sequencer's absolute minimum, to 1000 µs (1 kHz). The slider is logarithmic in the
  period with the fast end at the right, so the 5 to 15 kHz in use takes 24% of the track
  instead of 14%. It keeps the period as its source of truth, so rounding to a position
  cannot drift it.
- The real fast limit is the event duration plus overhead (transmit, the receive window,
  TPC and receive-profile transitions, TGC settling), which VSX checks and reports with
  a `missedTimeToNextAcq` warning. The depth cap is the round trip to the end of the
  receive window at the sequence's speed of sound, plus the echo delay below. VSX takes
  samples in blocks of 128, so the depth control only offers whole blocks: the slider
  counts blocks and the spin box shows their depth (3.09 mm each for the L22-14v at
  15.625 MHz, BS100BW and 1510 m/s, so the default 12 mm is 12.37 mm). A typed depth
  snaps up to the next block. The block depends on the transmit frequency, the sampling
  mode and the speed of sound, and the requested depth is kept apart so that changing
  them and back does not move it. The cap is the most blocks whose window fits and whose RF
  the DMA link carries, below the pre-flight's error threshold. With 128 channels at
  BS100BW the link binds first at every rate: 12 blocks (37.11 mm) at 67 µs, where the
  window alone would allow 15 (46.39 mm for the L22-14v at 1510 m/s). VSX still adds
  transmit and overhead time, so the window's cap remains a lower bound on the
  period.
- An echo peaks later than its time of flight: it crosses the lens twice, and the pulse
  envelope peaks `TW.peak` after the transmit starts. MATLAB starts the receive window
  that much later (`computeEchoDelay`: the lens in wavelengths plus half `TW.peak`), so
  that the first sample is depth 0 for the reconstruction. A VSX simulation of a point
  scatterer, beamformed by EchoFrame, puts it within one grid step (0.05 mm) of its true
  depth; the window offset used before put it 0.3 mm too deep. The lens correction is
  rescaled to the sequence's speed of sound, because `computeTrans` takes it from the
  base workspace or 1540 m/s. Python uses the lens delay of each probe and an upper
  bound of 0.7 µs on `TW.peak` (`budget.echo_delay_us`), so the cap can be one block
  short of what fits exactly.
- Increasing the rate reduces the maximum depth. If the current depth exceeds that
  maximum, the controls reduce it and log the change. Slowing down allows deeper
  settings without changing the current depth.
- The speed of sound is `[sequence] sound_speed_m_s` in the config (default 1510) and is
  passed to MATLAB as `c0`, so the sequence and the depth limit use one value.
- MATLAB receives `txrxPeriodUs`. `configurePowerDopplerSequence` derives the realized
  rate from it, so `TransmitSpec.txrxFrameRate`, `dopplerSamplingFrequency` and
  `acquisitionTime` follow the integer period. The saved probe default is the realized
  rate.
- The frame rate is startup-only, so no runtime command was needed. The old
  `frame_rate_hz` command was not read by MATLAB and was not a `cf_cmd` field, so it was
  removed.
- On hardware, 12 kHz runs at 84 µs, and the stored time tags step by 84.000 µs on
  average. The depth cap is still to test on hardware.

### Open: record past the image depth

The receive window ends at the image depth, so echoes from deep pixels to far elements
arrive after it closes: the bottom of the image is formed with a narrower aperture. At
12.37 mm with the full 12.7 mm L22-14v aperture and a flat transmit, a pixel at depth
`z` hears an element at lateral distance `D` only if `z + √(z² + D²) ≤ 2 × 12.37 mm`, so
the full aperture holds down to about 9.1 mm at the image edges and 11.6 mm at the
centre. Steered transmits make it worse; receive apodization makes it milder.

The fix records to the depth where the farthest element still hears the deepest
corner (about 16 mm for 12.37 mm; for a steered transmit add `W |sin θ|`), and crops
the image back to the requested depth right after beamforming. Fourier beamforming
reconstructs the whole recording, so the crop has to happen in EchoFrame
([EchoFrame#34](https://github.com/BrainEchoLab/EchoFrame/issues/34)) before effusive
can use it. The depth control keeps meaning the image depth; the longer window then
counts against the TX/RX period cap. EchoFrame's demos do the same, so there is no
reference implementation to follow.

## 5. Storage backend

### Linux versus Windows

On Windows, overlapped unbuffered I/O is genuinely asynchronous: `WriteFile` returns
immediately and the driver keeps several writes outstanding at the device. EchoFrame's
README benchmark (`diskspd -o3`) keeps three writes outstanding.

On Linux, EchoFrame uses `aio_write` with `O_DIRECT | O_DSYNC`. glibc implements
`aio_write` in user space with helper threads doing blocking `pwrite`. As far as we
know, requests for one file descriptor are served by one worker, so the device may see a
queue depth of 1, with `O_DSYNC` making each write wait for durability. **This is
unmeasured.** If it holds, the Linux writer is slower than the Windows benchmark
suggests.

### Decision

Use **io_uring** (with libaio or POSIX AIO as fallback when `io_uring_setup` is refused,
for example by container seccomp or `kernel.io_uring_disabled`) to give Linux what
overlapped I/O gives Windows. The change belongs in EchoFrame's `Storage` library.
Measure first ([Write benchmark](#7-write-benchmark)).

- Keep `O_DSYNC` for an apples-to-apples comparison, then try plain `O_DIRECT` with a
  periodic `fdatasync`.
- No registered buffers: the Verasonics receive memory is not ours to pin.

### Padding

`O_DIRECT` needs offset, length and buffer address aligned to the logical block size.
For RF the ensemble is already a multiple of 32 KiB (VSX forces `nSamples` to a
multiple of 128, times 128 channels, times 2 bytes), so RF needs no padding. BF, PDI and
time tags are padded when their size is not sector-aligned (a non-power-of-two grid, or
cropping).

Remove the padding **from the file** rather than from the write: write the padded
length with `O_DIRECT`, then `ftruncate` to the exact size. Buffers EchoFrame owns
(`cudaMallocHost`) are allocated padded, so the extra read is safe. RF is never padded.

### Is O_DIRECT necessary?

Keep it for RF for now, as the safe choice. With buffered I/O the kernel copies the
data, so the receive buffer is free at once and the ring-lifetime hazard of
[workstream 1](#1-receive-ring-and-rf-queue-depth) disappears. The cost is one extra
copy and writeback throttling that can stall `write()` in bursts once the dirty-page
limit is reached. Whether that matters is a measurement
([Write benchmark](#7-write-benchmark)). With one file per ensemble, switching is cheap.
BF, PDI and time tags can use buffered writes if the benchmark shows no interference
with the RF stream.

## 6. Zarr sink

Replace the current sink with **Zarr**, one ensemble per chunk, no compression.

### Why it fits

An uncompressed Zarr chunk is raw bytes with no header and no padding. A chunk file is
exactly one ensemble. Declared in Fortran order (Zarr v2 `order: "F"`, or a v3
`transpose` codec), it matches MATLAB's column-major buffer with no copy. xarray, dask,
napari and ConfUSIus read it directly. A crash keeps everything already written, and
missing chunks read as the fill value.

### Layout

Zarr v3 with the `bytes` codec, flat chunk keys (`"separator": "."`):

```text
sub-01_ses-01_task-awake_run-01.zarr/
├── zarr.json                      # group attributes: sequence, probe, BIDS entities
├── rf/                            # int16   [nSamples, nTx, nRepeats, nChannels, nEns]
├── bf/                            # complex64 [nz, nx, nRepeats, nEns]
├── pdi/                           # float32 [nz, nx, nPDIPerEns, nEns]
├── rf_timetag/                    # float64 [nTx * nRepeats, nEns]
└── integrity/                     # uint8   [nEns], see workstream 2
```

Group attributes record `nTransmissions`, `nRepeats`, `nAccumulations`, the integer TX/RX
period, realized rates, and the BIDS entities.

### Open points

- The array shape grows during a recording. Rewrite the metadata atomically (temporary
  file, then rename) every few seconds and at the end. A repair command can rebuild it
  from the chunk files after a crash.
- Division of work: the EchoFrame writer gains a "file per record, no header" mode and
  writes chunk files; EffUSIve writes the metadata (`jsonencode` in MATLAB). This is an
  upstream EchoFrame proposal.
- Whether the BIDS directory layout in `+effusive/+bids` still applies unchanged, and
  whether a `.zarr` directory is acceptable for the data type.
- Whether to ship a small reader helper in the Python package.

## 7. Write benchmark

**Redefined:** the question is not "how fast can the drive write" but "can this machine
run the sequence end to end": beamforming, PDI and saving together. A write-only harness
would miss the GPU and the interference between stages, so it is dropped.

### Where it lives

Users get EchoFrame as compiled binaries, so the benchmark is part of effusive and needs
only the `echoframe_mex` it already uses.

- `+effusive/+benchmark/measureEndurance.m` builds the sequence and the EchoFrame
  structs as `effusive.napari.setup` does (no VSX, no hardware), initializes
  `echoframe_mex` with the same storage specifications and environment, and returns the
  time of each `process()` call.
- `effusive.endurance` replays those times against the receive ring, judges them, and
  remembers the verdict per sequence and storage folder (30 days, invalidated when
  the drive changes or free space changes by more than 25%). It is pure Python with
  pytest tests.
- `effusive.endurance_worker` runs MATLAB in a subprocess, `effusive.endurance_run`
  starts it, and the **Test this machine** button of the Pre-flight group shows the
  verdict beside the pre-flight checks.

EchoFrame's `storage_endurance` stays the reference this was adapted from, and is what
`benchmark_storage` endurance mode runs.

### What it does

- Builds random-looking RF of the exact size of the configured sequence, so neither the
  page cache nor compression flatter the drive. A small pool of distinct buffers is
  cycled; valid continuous time tags are planted in place.
- Runs the production writer of the current OS through the MEX (Linux or Windows), in a
  closed loop with the real `process(RF, true)`, for up to 400 GiB or 5 minutes of
  acquisition, whichever comes first. Drives often write fast into a cache of a few
  hundred GB, then slow down, so a shorter test can pass a sequence the drive cannot
  sustain.
- Stream sets: RF only, BF only, RF + BF, the effusive default, and all four.
- Reports the settled rate (after the SLC cache is exhausted), the rate needed by the
  sequence, and a verdict: `sustainable` (margin at least 1.25 and no delay in the
  ring replay), `marginal`, `not_sustainable` or `does_not_fit`. The result is also written
  as machine-readable JSON.

### Receive ring replay

The measured times are replayed against the receive ring as the hardware runs it. The
Vantage acquires an ensemble into its own memory and transfers it into a ring buffer at
the end of its acquisition (`transferToHost`, Sequence Programming Manual section 3.6).
effusive sets `waitForProcessing`, so VSX holds that transfer, and the acquisitions
after it, until the buffer is free: a slow write delays the acquisition. A buffer is free
once its RF write ends. EchoFrame keeps at most `nBuffers - 1` RF writes queued, so the
processing of ensemble `k + nBuffers - 2` waits for write `k`; with 2 buffers, `process`
returns only once its own RF is on disk. The replay reports the ensembles it would
delay and the time lost, as the integrity text does during acquisition.

On hardware, a slow drive cost time and never RF: with 2 buffers, step F's slow phase
delayed 154 ensembles and corrupted none. With 4 buffers (250 repeats, up to 3 RF writes
queued), EchoFrame's write verifier (`EF_STORAGE_VERIFY`) checked 434 writes of up to
2.75 s, more than 5 periods, while the drive was behind: none had changed under its
write (see the [test plan](hardware-test-plan.md#results)). That run has no positive
control, but the GPU time-tag check agreed.

The replay used to count an **overrun**, a buffer still held when the acquisition that
reuses it starts, as data loss, and added the write after a processing time that already
held it. It said "cannot sustain" for recordings that ran without a delay.
[EchoFrame#21](https://github.com/BrainEchoLab/EchoFrame/pull/21)'s `ring_replay` makes
the same assumptions.

Queueing the RF write before processing rather than after would give an isolated slow
write about 160 ms more, but nothing once the drive has fallen behind, since writes then
run back to back; not pursued.

On the Zettabyte drive, a Samsung PM9A1 (2 TB), the RF of the default sequence writes at
about 2.1 GiB/s until the cache runs out after about 240 GB, then at 1.19 GiB/s, below
the 2.07 GiB/s needed with every stream on. Without RF the sequence needs 249 MiB/s.

### DMA

The Verasonics host link is a hardware limit, modelled by one setting:

- **Throughput check** (pre-flight, tier 0): RF rate over the link bandwidth
  (`system.dma_bandwidth_gib_s`, default 4.9 GiB/s). Warn above 70%, error above 95%.
  The depth control stops at the error. A split adapter such as the 260-D halves the
  effective bandwidth: set the option accordingly.
- **Measured on Zettabyte: 4.95 GiB/s (5.31 GB/s).** Verasonics advertises 6.6 GB/s
  sustained over PCIe Gen 3 x8; no independent measurement was found. At 37.11 mm, 150
  repeats and 67 µs, a 1.65 GiB ensemble took 333 ms to arrive instead of 301.5 ms,
  with MATLAB waiting 94 ms for each one and processing for 240 ms, so the link, not
  the GPU, was the limit. The Vantage's four channel boards are each PCIe Gen 2 x4.
- **Measured from the System panel** (`effusive.dma_calibration`, run by
  `effusive.napari.dma_link`). The Measure button runs the normal acquisition for
  about 20 s at 1.6 V, the lowest transmit voltage, and a sequence that asks for about
  7.3 GiB/s: the deepest receive window that fits 100 us, with about 1 GiB ensembles
  and nothing recorded. The viewer already reads the frame counter and the time tag of
  each ensemble, so the bandwidth is the RF of the ensembles between two it read over
  the time between their tags, without the first three while the ring fills. It is
  saved, rounded down, with the date, only when the link set the pace: the period was
  more than 5% above the nominal one, and MATLAB waited for the ensembles for at
  least 10% of it. Otherwise it is reported as a lower bound. Not yet run on
  hardware. The first try used a 0% transmit aperture and ended MATLAB: EchoFrame
  takes its plane-wave delays from the spacing of the transmitting elements
  (`echoframe_setup_fourier.m`), which is NaN with none, so every image was NaN and
  the clutter filter's eigendecomposition failed. A sequence with fewer than two
  transmitting elements is now refused before EchoFrame starts. The second try ended
  VSX on the first ensemble: its 1536 x 256 image did not fit the image segments, a
  fixed 512 x 512 pixels. The viewer now sizes them for the run's image, and setup
  refuses an image larger than them before VSX starts.
- **Ring replay**: the DMA time delays the arrival of each ensemble, so it lengthens
  how long a buffer is held. It is not added to the processing time, because the
  transfer overlaps the next acquisition.

### Still open

- io_uring and Zarr backends wait for the measurements this benchmark produces.
- Whether a verdict should gate starting or recording, or stay informational.

## 8. Hardware accumulation

### Why

The RF data rate is `txrxFrameRate × bytes per TX/RX`, so it does not depend on the
number of angles. Accumulating A repeats of each angle in the hardware's local memory
(`Receive.mode = 1`) divides data volume, storage rate and GPU load by A. At equal TX/RX
count per frame (for example 30 angles against 15 angles × 2), acquisition time, Doppler
sampling rate and acoustic output are identical.

### Backend

- `nAccumulations` (A ≥ 1, default 1) in `configurePowerDopplerSequence`.
- A second set of `Receive` structs with `mode=1` and matching `bufnum`, `framenum` and
  `acqNum`. That is 2× the structs, not A×.
- Per repeat and angle: one `mode=0` TX/RX, then A−1 `mode=1` TX/RX of the same angle.
  Unrolled this is `nBuffers × (nRepeats × nTx × A + 4)` events. If VSX cannot take that,
  use `loopCnt` and `loopTst` loops (the loop overhead against the TX/RX period must be
  checked). Note that the stock Verasonics example re-runs the whole frame A times,
  which is not what is wanted here.
- `rowsPerFrame` is unchanged, so EchoFrame still sees
  `[nSamples × nTx × nRepeats, nChannels]` int16.
- `dopplerSamplingFrequency = txrx / (nTx × A)`, and ensemble time scales by A.
  `TransmitSpec.txrxFrameRate = txrx / A`, because EchoFrame's MATLAB-side
  storage-demand arithmetic assumes one TX/RX per slot.
- A cheap `max|RF|` check on subsampled rows in Process 2. The A/D converter is 14 bit
  and, at the nominal `Receive.Apod = 1`, a full-scale A/D value is stored as 16384 in
  the 16-bit data (half of int16 full scale, one bit left for word growth). Summing two
  acquisitions of a full-scale signal therefore already reaches the int16 limit, and the
  accumulator clips there (Vantage Product Specification section 4.3, Sequence
  Programming Manual `Receive.Apod`). Warn against 32767 / A. Verasonics' own
  accumulation example (`SetUpL7_4FlashAccum`, 5 accumulations) keeps `Receive.Apod = 1`
  and does not rescale, relying on signals well below full scale. Scaling `Receive.Apod`
  by 1 / A is possible (the range is -4 to 3.9997) but it is our own idea, not
  something the examples do.
- Data are sums, so PDI power scales by A². Save `nAccumulations` so offline code can
  normalize.

### Python and UI

- `n_accumulations` per probe in `default_config.toml`, `config.py`, `matlab_worker.py`,
  `worker.py` and `commands.py`, mirroring `n_repeats`.
- An "Accumulations" spinbox (1 to 16) in the startup-only group of the Sequence panel,
  with a tooltip on noise averaging and saturation.
- A read-only readout beside it: TX/RX per ensemble, ensemble duration, Doppler
  sampling rate, RF GiB per ensemble, GiB/s. This is the tier-0 readout of
  [workstream 3](#3-pre-flight-budget-and-drive-benchmark).

### Hardware experiments (before relying on it)

1. **Time tags.** Inspect `RF(1:2, :)` with A = 1, 2, 4. The tag words may be summed
   into saturated garbage. If so, the integrity check of
   [workstream 2](#2-rf-integrity-checking) needs another source of timing.
2. **Saturation.** Measure `max|RF|` on tissue and skull at A = 1, 2, 4, 8, against the
   16384 × `Receive.Apod` A/D limit and the 32767 accumulator limit.
3. **Event count.** Does VSX accept the unrolled Event array?
4. **Timing.** VSX warnings for missed `timeToNextAcq`.

### Staging

1. Refactor with A = 1, with the Event and Receive arrays checked identical to today's.
2. Add A in simulate mode.
3. Run the hardware experiments.
4. Compare 30 angles against 15 angles × 2 in A/B/A/B blocks in one animal, same
   voltage. Metrics: PDI SNR and CNR, temporal SNR, noise floor, speckle contrast, PSF,
   vessel FWHM. It cannot be emulated offline, because summing different angles is not
   the same as accumulating one angle.

## 9. RF snapshot clipping display

The RF snapshot is meant for checking gain and TGC, so it shows where the A/D converter
clipped.

- MATLAB (`effusive.rf.rfPeakProjection`) computes the peak absolute sample per depth and
  channel over **every acquisition of the ensemble**, not one angle, so clipping anywhere
  shows up. It is an int16 `max`/`min` reduction with no envelope computation and no
  copy of the ensemble, about 0.05 s for a 1.18 GB ensemble in a test with random data.
- The display geometry comes from MATLAB, not from the image: the depth step from the
  stored sample rate and the speed of sound, the depth origin from the start depth, and the
  lateral axis from the transducer element positions (`effusive.rf.rfSnapshotGeometry`).
  It travels in the header of the `cf_rf` segment, so it follows the probe, depth and
  sampling mode.
- Each channel is divided by its receive apodization, because the A/D converter saturates
  at `Receive.Apod × full scale` in the stored data. Apodization is tapered and changes
  with the RX aperture, so this is what lets one clipping level apply to every channel.
  Elements with zero apodization show zero.
- The viewer divides by the **clipping level** (Acquisition panel, default 16384, saved in
  the user config) and uses a colormap that is gray up to 99% of it and red above, with the
  contrast limits fixed at `(0, 1)` and restored on every snapshot. Each snapshot reports
  the clipped positions and the peak as a percentage of full scale in the log and in a
  notification (a warning when anything clipped), not over the canvas.
- The clipping level and the Snapshot button sit in the Acquisition panel, with the TGC
  controls, because that is where the display is used.
- The snapshot is shown in its **own napari viewer** beside the main canvas, not as a
  layer of the main viewer: it is a depth-by-channel image at a different scale from the
  B-mode and power Doppler images. The viewer shares the central area through a splitter
  (the pattern of ConfUSIus's video viewer) and is created once on first use and then
  only hidden and shown. The **RF viewer: Show** checkbox in the Acquisition panel toggles it, and taking a snapshot shows it.
- The snapshot is disabled while recording, so the scan never delays a recording.
- If the projection fails, MATLAB falls back to the envelope of one acquisition.
- On hardware, transmit feedthrough in air clipped on 120 of 128 channels and showed
  in red, with a peak of 200% of the clipping level.

The clipping level is a setting rather than a derived value because the stored full-scale
count of a given converter is not documented beyond the 14-bit case (16384, half of the
int16 range). If the NXT stores its 16-bit converter differently, change the level to the
measured plateau (see the open questions).

## 10. EchoFrame options as specs

EchoFrame configures some behaviour with environment variables (slot rings, RF queue
depth, RF pinning) and the rest with MATLAB structs. Effusive now sets three of them
on purpose (`EF_STORAGE_SLOT_RINGS_*`, `EF_PIN_RF`), so they are settings, not
diagnostics. The idea:

- Move the slot rings, the RF queue depth and RF pinning into `StorageSpec`.
- Move the diagnostics (log level, write verification, write delay, statistics) into a
  separate options spec.
- Keep the variables as an override for developers, if at all.

Each new spec changes the positional `echoframe_mex('init', ...)` signature and needs
binding in C++, the MEX, Python and MATLAB, so this is its own piece of EchoFrame
work.

## 11. Reconstruction and clutter-filter parameters

Effusive builds the reconstruction and PDI specs in `setup.m` with fixed values. Only
four things reach the UI today: the imaging depth and ensemble size (Sequence, startup
only), and the SVD upper threshold and TGC (Processing, live). The speed of sound is a
config value (`[sequence] sound_speed_m_s`, workstream 4) with no control.

Overlapping PDIs (an ensemble shift below the ensemble size) are out of scope.

### What is fixed in code, and what EchoFrame supports

| Parameter | Today | EchoFrame | Kind | Worth exposing |
|-----------|-------|-----------|------|----------------|
| Speed of sound `c0` | **implemented**: a control in the Sequence panel, saved in the config, default 1510 m/s | `TransmitSpec.c0`, `ReconSpec.c0`, VSX `speedOfSound` | Startup | Done, see below |
| SVD lower (noise) threshold | **implemented**: a second slider, default 0 | `PDISpec.lowerThreshold`, runtime `updatePDInoiseThreshold&process` | Live | Done, see below |
| Lateral grid `extraVoxelsX` | 128, so 256 pixels across the 128-element aperture | `ReconSpec.extraVoxelsX` | Startup | Not for now. If it is exposed later, as an **interpolation factor**, not a field of view (see below) |
| Axial grid `extraVoxelsZ` | 0, so one pixel per IQ sample | same | Startup | With the lateral grid |
| SVD method | `Covariance` | `Covariance` or `Full` | Startup | No: a developer option |
| Frequency filter | off | `ReconSpec.filterFrequencies` | Startup | No, until its effect is understood |
| Apodization tapers | 0.1 transmit, 0.2 receive | per-element vectors | Startup | No |
| TGC kernel and margins | fixed in `initializeImageReconstruction` | derived `tgcVector` | Startup | No |

### SVD noise threshold

Implemented. The Processing panel has two rows: **SVD tissue threshold** (the existing one,
the share of the strongest components rejected as tissue) and **SVD noise threshold** (the
share of the weakest components rejected as noise, default 0, so nothing changes unless it
is used). They reject from opposite ends of the SVD, so the noise slider cannot go above
`100 - tissue`: raising the tissue threshold lowers the noise threshold with it, and the
lowered value is sent. EchoFrame also keeps at least one component. It is a separate row,
not a two-handle slider, because the tissue slider already means "share rejected" and a
range slider would have flipped it to "share kept".

The command is new fields at the end of `cf_cmd` (now 124 bytes). EchoFrame takes one
threshold per processed ensemble, so when both change the noise threshold is applied on the
ensemble after the tissue one. Each update drops the displayed frame, as the tissue update
already did.

### Grid size

`extraVoxelsX` and `extraVoxelsZ` zero-pad the spatial-frequency data before the inverse
FFT, so the reconstruction interpolates (EchoFrame's kernel says so: "the zero-padding
at the wrap point ... so the IFFT interpolates"). They do **not** widen the field of
view: `xAxis` spans the same aperture width whatever the grid, and with the default 128
extra voxels the 256 lateral pixels are half a pitch apart. The image gets smoother, with
no new information, and the BF and PDI frames double in size (150 MiB per ensemble of BF at
the default size, against 75 MiB with no padding). If it is exposed later, make it a lateral interpolation
factor (1×, 2×, 4×) rather than a voxel count, and show the resulting size, since it is a
cost to the drive and the GPU as much as a display choice. Whether 2× is wanted for
registration or display is a decision for the users of the images.

### Speed of sound

- It is one value shared by VSX (`Resource.Parameters.speedOfSound`, which sets how many
  samples a given depth needs), `TransmitSpec.c0` and `ReconSpec.c0`. A requested 12 mm
  comes out as 12.1, 12.4 and 12.6 mm at 1480, 1510 and 1540 m/s.
- **Startup only.** Changing it changes the receive window and the Fourier tables
  (`delayIndices`, `interpolationWeights`, `frequencyAxis`), and EchoFrame can re-initialize
  only storage and cropping at runtime. So the control goes in the Sequence panel, by the
  imaging depth, and locks while running like the rest. The depth cap set by the frame
  rate already follows it (workstream 4).
- **One value.** The control feeds one setting. VSX (`speedOfSound`), `TransmitSpec.c0`
  and `ReconSpec.c0` each carry a copy because each struct belongs to a different
  system, and `setup.m` fails with `effusive:soundSpeedMismatch` if they disagree
  (`effusive.echoframe.assertSoundSpeedConsistent`). Different speeds for transmit
  and reconstruction have no use here: steering uses the speed to set the delays, and the
  reconstruction must assume the same one to compound the angles consistently.
- **Implemented** as a spin box, 1300 to 1800 m/s in steps of 10, under the imaging depth,
  locked while running. Changing it moves the depth cap, and the tooltip of the depth names
  the speed it used. The default of 1510 m/s is unchanged
  from before, so nothing changes until it is used.

### Where it goes

- **Sequence panel** (startup): speed of sound (done). The interpolation factor is not
  exposed for now.
- **Processing panel** (live): the SVD range, with the lower (noise) threshold.
- A separate "Beamforming" group is not worth it with so few controls.

## Open questions

- Who holds the motor's serial port. Windows gives a port to one program. Python holds
  it to home and jog, and closes it when a z-stack starts; MATLAB then opens it inside
  the acquisition callback, which took 754 ms on 2026-12-21 and delayed the hardware by
  55 ms, before the first slice settles. MATLAB keeps it until VSX exits, so a jog
  after a z-stack in the same run probably fails (not yet checked). The stall is
  accepted for now. For multi-plane functional recordings, where the motor moves many
  times within a recording:
    - MATLAB holding the port for the whole run is ruled out: a jog during the run
      would go through the callback and wait up to an ensemble, about 1 s for long
      ensembles.
    - Python holding it always is the starting point. MATLAB writes the target plane to
      shared memory at the end of a plane's ensemble and waits for Python to report the
      motor there; Python adds only its polling interval. A plane change has to wait
      for the callback whoever holds the port, unless a Vantage trigger output drives
      the motor controller directly.

- Writes on a nearly full drive. Saving to a nearly full drive delayed the acquisition.
  The likely cause is the drive's write cache, which consumer drives carve out of free
  space, so it shrinks as the drive fills: on an empty PM9A1 it lasted about 240 GB. The
  system test runs on the drive as it is, so it sees this. Benchmark preallocation
  (effusive records with `preallocateFullFile = false`) only if delays appear on a drive
  that the system test passes.

- A/D full scale of the Vantage NXT. The NXT has a 16-bit converter, and at
  `Receive.Apod = 1` its full scale fills the int16 sample (NXT Sequence Programming
  Manual, `Receive.Apod`), so its clipping level should be 32768. The Vantage running
  Vantage 5.x software stores its 14-bit full scale at 16384, the default. Filtering
  a clipped signal can still reach 32767 there: on 2026-12-18 transmit feedthrough in
  air peaked at 200% of 16384, so a peak above 100% means the converter clipped, not
  that the level is wrong.

- Is the glibc-AIO queue-depth-1 behaviour real? Answered by running the system test on
  Linux.
- Zarr version and BIDS compatibility (workstream 6).
- Whether Windows hosts need the same treatment: overlapped I/O is already asynchronous
  there, so only the Zarr layout and unpadded files apply.
