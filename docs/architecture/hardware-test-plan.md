# Hardware test plan

There is no automated hardware test suite, so every change that touches acquisition,
storage or the time tags is checked by hand on a real system. Most of the plan passed
on 18 to 20 December 2026 ([results](#results)). Step 1 can be done remotely, with the
probe that is connected; the rest needs the L22-14v and someone at the machine. For each step, **Send** lists what to bring back so the result
can be judged without being there.

## Before you start

- **EchoFrame:** on the machine with the Verasonics system, check out the `effusive`
  branch of `sdiebolt/EchoFrame`, which merges `main` with the pull requests effusive is
  tested with (the RF time-tag check among them), and rebuild the MEX (`just build`; on
  Windows follow the EchoFrame README). With `main` alone effusive still runs, but logs
  `RF time-tag report unavailable` once and shows nothing about time tags.
- **Effusive:** `git pull` the `main` branch and `uv sync`.
- **GPU:** close everything else that uses it (browsers and chat apps take a few
  hundred MiB, and other jobs much more).
- **Storage:** put the storage folder on the drive you will really record to.
- **Hardware mode:** every step below is on hardware, **not** simulation.
- **Always send** with any result: the effusive log (`effusive_<session>.log` in the
  session folder under the storage folder; the log pane prints its path as
  `[viewer] Log: ...`), the effusive and EchoFrame commits, the probe, and the sequence
  settings used (angles, ensemble size, imaging depth, transmit frequency, frame rate,
  speed of sound).

## 1. RF writes against the receive ring

RF is written to disk straight from the receive ring, which holds 2 ensembles at the
default size, and each write ends after its ensemble was processed. The Vantage
transfers an ensemble into the ring when its acquisition ends. This finds out whether a
write is safe until the ensemble two later ends, as that suggests, or only until it
starts, as the system test's ring model assumes. EchoFrame checks each RF buffer again
when its write ends (`EF_STORAGE_VERIFY`) and can hold writes back
(`EF_STORAGE_DELAY_WRITE_MS`), which releases a write when the next one is queued.

Use the default sequence at half its frame rate, so that an ensemble lasts about 1.2 s:
type `7407` in the frame-rate box (135 µs). Save only **RF**. For
each run below, start effusive from an administrator PowerShell with
`C:\effusive-offline\ring_test.ps1 -DelayMs <delay>`, press Run, record 1 minute, stop,
and close effusive. The start-up log should say `verify on` and the write delay.

1. `-DelayMs 0`: writes as usual.
2. `-DelayMs 1`: each RF write starts when the next ensemble is queued, so it ends about
   one ensemble later.
3. `-DelayMs 1300`, a little more than one ensemble (1.22 s): each write starts after its
   buffer was refilled. This shows that the check catches an overwrite.
4. Optional, the case that matters: `-DelayMs 0` at the default frame rate, recording 5
   minutes with every stream on, as in the long recording. Its writes slowed down to
   0.94 s once the drive's cache ran out, close to the time a buffer is safe.

**Pass:** runs 1 and 2 have no corrupt record, and run 3 has all of them corrupt. Then a write is safe until the ensemble two later ends, and
the system test's model is one period too strict. Corrupt records in run 2 mean the
model is right. Run 4 says whether a slow drive corrupts RF with the current settings.

**Send:** tell me when each run is done: the log is read over SSH. Its
`[storage] ..._rf.dat` line ends with `verified N, corrupt M`.

## 2. Probe checks

1. With the L22-14v connected and selected, press Run: it must start. This is the
   first run of the L22-14v, so it also checks that its connector ID (`02AB18`) is
   read.
2. Unplug the probe and press Run: the start is refused, and the label and a
   notification say `No probe is connected`.

**Send:** the log of both starts.

## 3. Depth against frame rate

The receive window starts at the echo delay and the depth snaps to whole 128-sample
blocks, so the window VSX acquires is deeper than the depth asked for, and the cap must
be checked on hardware.

1. Drag the depth slider: it moves in blocks (3.09 mm for the L22-14v at 15.625 MHz,
   BS100BW and 1510 m/s). Type `10` in the box: it shows `12.37`. The tooltip gives the
   step and the maximum.
2. At 15 kHz (67 µs), drag the depth to its **maximum** (46.39 mm for the setting
   above) and start. Note the maximum.
3. Raise the frame rate by a few steps in the box with the arrow keys: the depth
   should fall by itself, and the log should say `Imaging depth reduced to ...`.
4. At the maximum depth for the rate you use, run for a few minutes.

**Pass:** no `timeToNextAcq` warning in the log, no `⚠ timeToNextAcq` in the viewer
and no `missedTimeToNextAcq` on the hardware, at the maximum depth. VSX also adds
transmit and overhead time, so the cap is only a lower bound: if the warning appears
at the maximum, the cap needs a margin.

**Send:** the maximum depth at two rates, and whether the warning appeared.

## 4. Depth scale

Only simulated so far: before the echo delay fix, a point at 5.80 mm was shown at
6.11 mm. Verasonics' own reconstruction accounts for the lens and the pulse peak, so it
is the reference.

1. Clamp the L22-14v over a phantom with a thin reflector (a wire, or a coverslip in
   water) 5 to 10 mm deep.
2. Run Verasonics' `SetUpL22_14vFlash.m` (`Example_Scripts/Biomedical/Vantage 128 and
   256/UTA-260-S and 260-D/L22-14v`) and read the reflector's depth in the VSX display
   (axes in mm).
3. Without moving the probe, run effusive with the speed of sound at 1540 m/s (the
   script's default) and hover over the reflector in the B-mode layer: the status bar
   gives its depth in mm.

**Pass:** the two depths agree within 0.1 mm. About 0.3 mm deeper in effusive means the
old window offset is back.

**Send:** both depths and a screenshot of each.

## 5. TGC ramp

Optional. It shows at which gain a strong echo starts to clip.

1. Aim at a strong reflector and lower the TGC.
2. Raise **TGC All Gain** step by step, taking an RF snapshot at each step.

**Pass:** the snapshot's peak rises with the gain, and the clipped region turns red once
the peak passes 100% of the clipping level.

**Send:** the peak at each step.

## 6. System test, other settings and cancel

1. Change the ensemble size or select a different storage folder on the same drive:
   if that combination hasn't been tested, the verdict should go back to
   `not run for these settings`. Change it back: the verdict returns.
2. Press **Test this machine** and cancel it after a few seconds. It should say
   `cancelled`, and `effusive_benchmark` should be gone from the storage folder.

**Send:** the verdict text after each change.

## 7. Time tags under hardware accumulation

Optional, and a Verasonics question: effusive does not support accumulation yet.

1. Take an acquisition from a Vantage example that uses `Receive.mode = 1` (accumulate),
   with accumulation counts 1, 2 and 4, saving the RF.
2. Read the first two samples of channel 1 for the first three events, as the low and
   high words of the 32-bit tag, for each count:

   ```matlab
   for k = 0:2
       r = k * nSamples + 1;
       tag = double(typecast(int16(RcvData{1}(r, 1)), 'uint16')) + ...
             65536 * double(typecast(int16(RcvData{1}(r + 1, 1)), 'uint16'));
       fprintf('event %d: tag %d (%.1f us)\n', k, tag, tag * 25);
   end
   ```

**Pass:** either the tag is the same whatever the count, so accumulation leaves the check
valid, or it is a multiple of the count, so the tag is summed and must be excluded.

**Send:** the three tags for each count.

## Results

Vantage 5.0.1-p1, Windows 11, RTX A6000, MATLAB R2024a, CUDA 13.1, MiniProbe, storage on
a Samsung PM9A1 NVMe (2 TB), EchoFrame's `effusive` branch. The default sequence (30
angles × 300 repeats) has a 1.18 GB RF ensemble, so its receive ring holds 2.

- **Start-up and pre-flight: passed.** The readout and the viewer label agree, and an
  error disables Run. The voltage stops at each probe's limit and resets to 1.6 V on a
  probe change. On the MiniProbe, which has no ID chip, effusive refuses a run for
  another probe before VSX starts. In simulation, MATLAB is gone about 1.5 s after
  `vsExit`, after Stop, after closing the viewer, and after both. Found and fixed on
  the way: a ring above 4 GiB, an odd number of frames, VSX prompts that hung the
  worker, and the probe ID check.
- **GPU memory: passed.** The worker took 8.42 GiB; the estimate is 9.02 GiB with the
  context and workspace overhead.
- **Quantized TX/RX period: passed.** 12 kHz runs at 84 µs. Over 639,000 events the
  mean step is 84.000 µs, with only 75 and 100 µs steps (25 µs ticks), and no gap
  between ensembles.
- **Long recording: passed, and the drive is the limit for RF.** Live for 6 minutes
  with no timing warning. A 5-minute recording with every stream on: 337 ensembles,
  none corrupted, no delay for the first 2 min 20 s, then 154 delayed ensembles (35.6 s
  lost). The drive's write cache ran out after about 240 GB, and the drive then writes
  slower than the 1.8 GiB/s the RF needs.
- **RF integrity text: passed.** Nothing after freeze/resume and start/stop. A 2.5 s
  stall of the worker gave amber `Acquisition delayed: 1 gap, 1.9 s lost`. No red in any
  run.
- **SVD range: passed**, after two fixes: locked sliders kept their colour, and a typed
  value applied digit by digit.
- **Clipping level: passed.** Transmit feedthrough in air clipped on 120 of 128 channels,
  marked red, with a peak of 200% of 16384: filters push a clipped signal past the
  documented full scale.
- **System test: passed.** With RF: `cannot sustain` (settled at 1.19 GiB/s for 2.07
  GiB/s needed, fell behind after 176 ensembles), as in the long recording. Without RF:
  `can run`, at 3.59 times the 249 MiB/s needed. It writes up to 400 GiB, for at most 5
  minutes, to get past the drive's cache.

## If MATLAB dies with `Eigen decomposition failed`

This was traced to lookup tables built for a different number of transmissions than
the sequence (EchoFrame reads past a table that is too short). On hardware the tables
come from the real `TX` structs, so it should not happen; EchoFrame now refuses such
tables at init with an explicit message. If you ever see the abort, note how many
ensembles had been processed and send the MATLAB log together with the sequence
settings.
