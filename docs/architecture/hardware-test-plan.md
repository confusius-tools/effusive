# Hardware test plan

There is no automated hardware test suite, so every change that touches acquisition,
storage or the time tags is checked by hand on a real system. The required steps
passed on 18 to 21 December 2026 ([results](#results)), before the DMA measurement
(step 1) was added; it can be started remotely. Steps 2 and 3 are optional: step 2
needs someone at the machine, step 3 can be done remotely. For each step, **Send** lists
what to bring back so the result can be judged without being there.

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

## 1. DMA measurement

With simulation off and the selected probe connected (no phantom needed: nothing is
transmitted), press **Measure** in the **System** panel.

1. The run stops by itself after about 20 s, and the group shows the rate and today's
   date. On Zettabyte it should be close to 4.95 GiB/s.
2. The log has `The DMA link carries`, and the timing summary shows MATLAB waiting for
   the ensembles. A `lower bound` instead means the GPU or the sequence set the pace.
3. The depth control and the pre-flight follow the new value.
4. Press Measure again and Stop it after a few seconds: the setting is not changed,
   and a notification says why.

**Send:** the log of both runs.

## 2. TGC ramp

Optional. It shows at which gain a strong echo starts to clip.

1. Aim at a strong reflector and lower the TGC.
2. Raise **TGC All Gain** step by step, taking an RF snapshot at each step.

**Pass:** the snapshot's peak rises with the gain, and the clipped region turns red once
the peak passes 100% of the clipping level.

**Send:** the peak at each step.

## 3. Time tags under hardware accumulation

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
  worker, and the probe ID check. Unplugged, a start is refused with `No probe is
  connected`.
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
- **Depth against frame rate: the DMA link limits the depth, at 4.95 GiB/s.** With 128
  channels at BS100BW, the RF at the window's depth cap fills the TX/RX period, about
  7.3 GiB/s, so the link binds first at every rate and the window's cap cannot be
  reached on this probe. At the link's cap for 6 GiB/s (37.11 mm, 150 repeats, 67 µs),
  every ensemble arrived 31.5 ms late, with `timeToNextAcq` warnings, while MATLAB
  waited 94 ms for each: the link carries 4.95 GiB/s, now the default.
- **L22-14v: passed.** The lab's probe reports no ID, so effusive refused it as a
  possible MiniProbe until it was listed in `system.probes_without_id_chip`; it then
  starts, and the log says it cannot be identified.
- **Depth scale: passed.** On a phantom wire target near the centre, at 1540 m/s,
  effusive put the brightest pixel at 8.31 mm and Verasonics' `SetUpL22_14vFlash.m` at
  about 8.35 mm, read from its mm axis: 0.04 mm apart, under one effusive pixel
  (0.048 mm). The old window offset would have put it about 0.3 mm deeper. VSX's data
  tips are not in mm: read the axis.
- **System test: passed.** With RF: `cannot sustain` (settled at 1.29 GiB/s for 2.07
  GiB/s needed, fell behind after 184 ensembles, would delay 103 of the last 106
  ensembles and lose 22.2 s a minute), as in the long recording. Without RF: `can run`,
  at 3.51 times the 249 MiB/s needed. It writes up to 400 GiB, for at most 5 minutes,
  to get past the drive's cache. A verdict shows only for the settings it was measured
  with, and so does `cancelled`; a cancelled test leaves no `effusive_benchmark`
  folder.
- **RF writes against the receive ring: RF is safe, a slow drive costs time.** With
  EchoFrame's write verifier on (`EF_STORAGE_VERIFY=1`), a recording at 250 repeats,
  whose RF fits a 4-buffer ring with up to 3 writes queued, wrote 434 ensembles for 5
  minutes while the drive fell behind: writes took up to 2.75 s, over 5 periods, 195
  ensembles were delayed (59 s lost), and no write saw its buffer change. With 2
  buffers, `process` returns only once its RF is written, so VSX cannot refill the
  buffer before.

## If MATLAB dies with `Eigen decomposition failed`

This was traced to lookup tables built for a different number of transmissions than
the sequence (EchoFrame reads past a table that is too short). On hardware the tables
come from the real `TX` structs, so it should not happen; EchoFrame now refuses such
tables at init with an explicit message. If you ever see the abort, note how many
ensembles had been processed and send the MATLAB log together with the sequence
settings.
