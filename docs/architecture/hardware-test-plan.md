# Hardware test plan

There is no automated hardware test suite, so every change that touches acquisition,
storage or the time tags is checked by hand on a real system. This is the plan for the
changes made since the receive ring was deepened, including the receive window that
now starts at the echo delay (lens and pulse peak) and the depth control in 128-sample
blocks. Run the steps in order: each one
assumes the earlier ones passed. For each step, **Send** lists what to bring back so
the result can be judged without being there.

## Before you start

- **EchoFrame:** on the machine with the Verasonics system, check out the `effusive`
  branch of `sdiebolt/EchoFrame`, which merges `main` with the pull requests effusive is
  tested with (the RF time-tag check among them), and rebuild the MEX (`just build`; on
  Windows follow the EchoFrame README). With `main` alone effusive still runs, but logs
  `RF time-tag report unavailable` once and shows nothing about time tags.
- **Effusive:** `git pull` the `main` branch and `uv sync`.
- **GPU:** close everything else that uses it (browsers and chat apps take a few
  hundred MiB, and other jobs much more). The memory checks are meaningless otherwise.
- **Storage:** put the storage folder on the drive you will really record to.
- **Hardware mode:** every step below is on hardware, **not** simulation, unless it says
  otherwise. Simulation produces no time tags, so the integrity text never appears there.
- **Always send** with any result: the effusive log (`effusive_<session>.log` in the
  session folder under the storage folder; the log pane prints its path as
  `[viewer] Log: ...`), and these, once:
    - effusive commit (`git rev-parse --short HEAD`), EchoFrame commit and branch
    - MATLAB release, Vantage version, operating system, GPU, probe
    - the sequence settings used: angles, ensemble size, imaging depth, transmit
      frequency, frame rate, speed of sound

## 1. Start-up and pre-flight

1. Start effusive and open the **System** and **Sequence** panels, before pressing Run.
2. Check that the pre-flight readout says what you expect for the settings (ready, or
   warnings you understand), and that the viewer label shows `Ready`, `Pre-flight
   warnings` or `Pre-flight errors` to match. The nominal B-mode / Power Doppler
   rate below the RF ensemble line should be the reciprocal of the ensemble period.
3. Raise the ensemble size until the readout turns red, confirm **Run is disabled**, and
   put it back.
4. Press Run with a configuration that passes.
5. Check the transmit voltage control stops at the probe's limit (25 V for the
   L22-14v, 40 V for the L35-16vX, 15 V for the MiniProbe), and that changing probe
   sets the new limit and resets the voltage to 1.6 V. With the run going, check the Sequence panel is locked.
   Type a voltage more than 2 V above the current one: it asks before applying it.
6. At 1.6 V, with the MiniProbe connected, select the L22-14v and press Run: effusive
   must refuse to start before VSX, the viewer must show the error status, and the log
   must say the connected probe has no ID. The MiniProbe has no ID chip, so VSX's own
   check accepts any script on it; effusive reads the connector itself. Then select
   the MiniProbe: it must start.
7. In simulation, start a run and note its MATLAB PID in `nvidia-smi`. Press **Stop**
   and verify that the PID disappears before **Run** becomes available again. Repeat
   by closing the viewer during a run, and again by clicking **Stop** and immediately
   closing the viewer. Check the session log for `Sending vsExit` and any timeout.

**Pass:** the readout and the viewer label agree, Run is disabled exactly when the
readout is red, and the worker starts with no `time-tag report unavailable` line. The voltage stops at the
probe's limit and MATLAB prints no `computeTWWaveform` current warning.
No MATLAB process from any stopped simulation remains in `nvidia-smi`.

**Send:** a screenshot of the pre-flight readout above the console (green or amber),
one with it red, and the log of the start.

## 2. GPU memory against the estimate

1. Open effusive, without running it, and close other programs that use the GPU: the
   probe counts any rise of the GPU's use after it starts.
2. Run `uv run python -m effusive.gpu_probe` (add `--angles`, `--repeats` and the other
   options if you changed them in the controls, because the config only saves on
   close).
3. Press Run in effusive.

**Pass:** the report says `The estimate is right`. If it says `TOO LOW`, the pre-flight
check could pass and the start still run out of memory.

**Send:** the whole probe output.

## 3. Quantized TX/RX period

1. Type `12000` Hz in the frame-rate box and press Enter: it should show `11,904.8 Hz`,
   and its tooltip `12,000.0 Hz → 11,904.8 Hz (84 µs)`.
2. Start, and record about a minute with **RF timestamps** ticked.
3. Read the stored time tags (`*_rftimestamps.dat`, one value per TX/RX event, in
   seconds) with the snippet at the end of this page.

**Pass:** VSX accepts 84 µs with no error, and the mean step between events is 84 µs.
The counter has 25 µs ticks, so each step is 75 or 100 µs and the median is 75 µs.

**Send:** the snippet's output.

## 4. Depth against frame rate

The receive window now starts later (by the echo delay) and the depth snaps to whole
128-sample blocks, so the window VSX acquires changed and the cap must be checked again.

1. Drag the depth slider: it moves in blocks (3.09 mm for the L22-14v at 15.625 MHz,
   BS100BW and 1510 m/s). Type `10` in the box: it shows `12.37`. The tooltip gives the
   step and the maximum.
2. At 15 kHz (67 µs), drag the depth to its **maximum** (46.39 mm for the setting
   above) and start. Note the maximum.
3. Raise the frame rate by a few steps in the box with the arrow keys: the depth
   should fall by itself, and the log should say `Imaging depth reduced to ...`.
4. At the maximum depth for the rate you use, run for a few minutes.

**Pass:** no `timeToNextAcq` warning in the log, no `⚠ timeToNextAcq` in the viewer
and no `missedTimeToNextAcq` on the hardware, at the maximum depth. This is the real test
of the cap: it counts the deeper window VSX acquires, and VSX also adds transmit and
overhead time, so the cap is only a lower bound. If the warning appears at the maximum,
the cap needs a margin.

**Send:** the maximum depth at two rates, and whether the warning appeared.

## 4b. Depth scale

Only simulated so far: before the echo delay fix, a point at 5.80 mm was shown at
6.11 mm. Verasonics' own reconstruction accounts for the lens and the pulse peak, so it
is the reference.

1. Clamp the L22-14v over a phantom with a thin reflector (a wire, or a coverslip in
   water) 5 to 10 mm deep.
2. Run Verasonics' `SetUpL22_14vFlash.m` (`Example_Scripts/Biomedical/Vantage 128 and
   256/UTA-260-S and 260-D/L22-14v`) and read the reflector's depth in the VSX display (axes in mm).
3. Without moving the probe, run effusive with the speed of sound at 1540 m/s (the
   script's default) and hover over the reflector in the B-mode layer: the status bar
   gives its depth in mm.

**Pass:** the two depths agree within 0.1 mm. About 0.3 mm deeper in effusive means the
old window offset is back.

**Send:** both depths and a screenshot of each.

## 5. Ring, queue and a long recording

1. Run for 5 minutes **without** saving. Watch for `timeToNextAcq` warnings.
2. Record 3 minutes with every stream on.
3. After stopping, look at the end-of-recording lines in the log (the storage summary)
   and at the size of the files.

**Pass:** no timing warning; the storage summary at the end of the recording shows
`process` spending a negligible time blocked on the write queue; the RF file holds the
ensembles recorded (size = ensembles × the RF size in the readout, plus padding).

**Send:** the log, and `ls -l` of the recording folder.

## 6. RF integrity text

The viewer should show nothing while the acquisition is healthy.

1. **Freeze and resume** three times, and **start and stop a recording** twice: no amber
   and no red, because one delay after a pause is ignored by design.
2. Record 5 minutes: still nothing.
3. **Provoke a delay.** While running, stall the MATLAB worker for 2 to 3 seconds
   (Linux: `kill -STOP <pid>` then `kill -CONT <pid>`; Windows: suspend and resume the
   process in Process Explorer). The pid is the `MATLAB` process of the worker.

**Pass:** step 1 and 2 show nothing. Step 3 shows amber, `Acquisition delayed: 1 gap,
about 2 s lost`, after the frame text, and the log has `Ensemble #N: acquisition delayed
by ...`.

**Red is a finding.** `RF corrupted in N ensembles` means channels disagreed on a tag, or
time went backwards, which is what a DMA race looks like. If you ever see it, stop
changing things and send the log and a screenshot.

**Send:** screenshots of the viewer in the healthy state and in the amber state, the
log lines for step 3, and whether anything red appeared at any point.

## 7. SVD range

1. While running, move the left and right handles of the SVD filter, and type values in
   the two fields.

**Pass:** the image changes, the log says `SVD tissue: drop first N components` and
`SVD noise: drop last N components`, with N the percentages you set times the ensemble
size, and nothing errors. Changing the ensemble size keeps the percentages. With
both changed in one move, the second applies one ensemble later.

**Send:** the log lines and a screenshot of the panel.

## 8. Clipping level

1. Aim at a strong reflector, raise the gain until the RF clips, and take an RF
   snapshot.
2. Read the plateau from the snapshot line: `peak P% of A/D full scale` means a plateau
   of P/100 × the clipping level. Check in the snapshot that it is flat, not a spike.

**Pass:** the snapshot marks the clipped region in red. The **clipping level** is the
documented full scale: 16384 on a Vantage (14 bit), 32768 on a Vantage NXT (16 bit). On a
Vantage the filters can push a clipped signal past 16384, up to 200%: that is clipping,
not a wider converter.

**Send:** the plateau, and the clipping line from the notification or log.

## 9. Time tags under hardware accumulation

This is a Verasonics question, outside effusive: effusive does not support
accumulation yet.

1. Take an acquisition from a Vantage example that uses `Receive.mode = 1` (accumulate),
   with accumulation counts 1, 2 and 4, saving the RF.
2. Read the first two samples of channel 1 for the first three events, as the low and
   high words of the 32-bit tag, for each count (snippet below).

**Pass:** either the tag is the same whatever the count, so accumulation leaves the check
valid, or it is a multiple of the count, so the tag is summed and must be excluded.

**Send:** the three tags for each count.

## 10. System test

1. Stop the acquisition, choose the real storage folder, and set the sequence you
   recorded with in step 5 (the default, 30 angles × 300 repeats, all streams).
2. In **Pre-flight checks**, press **Test this machine**. It writes up to 400 GiB, for at
   most 5 minutes of acquisition. The progress bar is indeterminate during setup, then shows the
   share of ensembles processed. It disappears when the verdict is ready. Hover
   over the verdict for measurement details, and check that it survives reopening.
3. Change the ensemble size or select a different storage folder on the same drive:
   if that combination hasn't been tested, the verdict should go back to
   `not run for these settings`. Change it back: the verdict returns.
4. Press the button again and cancel it after a few seconds. It should say `cancelled`,
   and `effusive_benchmark` should be gone from the storage folder.

**Pass:** the verdict agrees with what you saw in step 5. `can run this sequence`
means the long recording finished with no overrun, and `cannot sustain` means it
did not. A disagreement is the useful result: send it.

**Send:** the text of the verdict, the `System test:` lines of the log, and the outcome
of the recording in step 5.

## Snippets

Time-tag steps of a recording (`*_rftimestamps.dat`). It uses EchoFrame's reader from
`ECHOFRAME_PATH`:

```matlab
addpath(genpath(getenv('ECHOFRAME_PATH')));
fid = fopen('PATH/TO/sub-XX_..._rftimestamps.dat');
H = read_header(fid);
t = [];
for i = 1:H.buffersStored
    t = [t; fread(fid, H.effectiveBufferSize, '*double')]; %#ok<AGROW>
    fseek(fid, H.paddingBytes, 'cof');
end
fclose(fid);
step_us = diff(t) * 1e6;
within = step_us(step_us < 10 * median(step_us));   % drop the gaps between ensembles
fprintf('events %d, mean step %.2f us, min %.1f, max %.1f\n', numel(t), ...
        mean(within), min(within), max(within));
fprintf('gaps between ensembles above 2 periods: %d\n', sum(step_us > 2 * median(within)));
```

Tags of the first events of an RF acquisition (`RcvData` of a Verasonics run, channel
column 1, `nSamples` rows per event):

```matlab
for k = 0:2
    r = k * nSamples + 1;
    tag = double(typecast(int16(RcvData{1}(r, 1)), 'uint16')) + ...
          65536 * double(typecast(int16(RcvData{1}(r + 1, 1)), 'uint16'));
    fprintf('event %d: tag %d (%.1f us)\n', k, tag, tag * 25);
end
```

## If MATLAB dies with `Eigen decomposition failed`

This was traced to lookup tables built for a different number of transmissions than
the sequence (EchoFrame reads past a table that is too short). On hardware the tables
come from the real `TX` structs, so it should not happen; EchoFrame now refuses such
tables at init with an explicit message. If you ever see the abort, note how many
ensembles had been processed and send the MATLAB log together with the sequence
settings.
