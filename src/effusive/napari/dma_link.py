"""Run the DMA link measurement as an acquisition of its own sequence."""

from __future__ import annotations

import dataclasses
import datetime
import time
from typing import TYPE_CHECKING, Any

from napari.utils.notifications import show_info, show_warning

from effusive import budget, dma_calibration
from effusive import config as cf_config
from effusive.napari import worker as worker_module

if TYPE_CHECKING:
    from effusive.napari.widget import EffusiveWidget


@dataclasses.dataclass
class MeasurementRun:
    """A DMA measurement in progress.

    Attributes
    ----------
    rf_bytes : int
        RF per ensemble of the calibration sequence [bytes].
    nominal_period_s : float
        Ensemble period of that sequence when nothing slows it [s].
    samples : list of DmaSample
        Ensembles read so far.
    started_s : float, optional
        Monotonic time of the first ensemble read [s].
    hidden_layer : napari.layers.Layer, optional
        Crop ROI layer hidden during the measurement, shown again after it.
    """

    rf_bytes: int
    nominal_period_s: float
    samples: list[dma_calibration.DmaSample] = dataclasses.field(default_factory=list)
    started_s: float | None = None
    hidden_layer: Any = None


def _log(widget: "EffusiveWidget", message: str) -> None:
    """Write a viewer line to the console log and the run's log file.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget that owns the log queue and the log file.
    message : str
        Line to write.
    """
    ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:12]
    line = f"[{ts}] [viewer] {message}\n"
    widget._log_queue.put(line)
    if widget._log_file is not None:
        try:
            widget._log_file.write(line)
            widget._log_file.flush()
        except OSError:
            pass


def start_measurement(
    widget: "EffusiveWidget", worker_script: str, timer_ms: int
) -> None:
    """Start an acquisition that measures the DMA link.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget whose acquisition runs the measurement.
    worker_script : str
        MATLAB worker entry point, as for Run.
    timer_ms : int
        Polling interval of the viewer [ms].
    """
    sp = widget._sequence_panel
    probe = sp._probe_combo.currentText()
    inputs = dma_calibration.calibration_inputs(
        probe,
        sp._freq_slider.value() / 1000.0,
        sp._sound_speed_spinbox.value(),
        widget._config.get_probe(probe).n_transmissions,
    )
    # The sequence outruns the link on purpose: check everything else.
    resources = dataclasses.replace(
        budget.query_system_resources(widget._config.system.dma_bandwidth_gib_s),
        dma_bandwidth_bytes_s=None,
    )
    plan = budget.compute_acquisition_budget(inputs, resources)
    if plan.errors:
        message = "Cannot measure the DMA link: " + " ".join(
            finding.message for finding in plan.errors
        )
        _log(widget, message)
        show_warning(message)
        return

    widget._dma_measurement = MeasurementRun(
        rf_bytes=plan.rf_ensemble_bytes, nominal_period_s=plan.ensemble_period_s
    )
    worker_module.start_acquisition(
        widget,
        worker_script,
        timer_ms,
        overrides={
            # Nothing is transmitted and EchoFrame does not run. The lowest voltage
            # as well, should a transmit ever slip through.
            "dmaCheck": True,
            "voltage": dma_calibration.CALIBRATION_VOLTAGE_V,
            "txrxPeriodUs": inputs.txrx_period_us,
            "nTransmissions": inputs.n_transmissions,
            "nRepeats": inputs.n_repeats,
            "desiredEndDepthMm": inputs.depth_mm,
        },
        image_pixels=plan.nz * plan.nx,
    )
    if widget._run_button_state != "running":
        widget._dma_measurement = None
    else:
        # The crop ROI belongs to the image of the run, not to the DMA check's.
        crop_layer = widget._crop_layer
        if crop_layer is not None and crop_layer.visible:
            crop_layer.visible = False
            widget._dma_measurement.hidden_layer = crop_layer
        # After the start, which opens the run's log file.
        _log(
            widget,
            f"Measuring the DMA link for {dma_calibration.CALIBRATION_SECONDS:.0f} s "
            "without transmitting: "
            f"{budget.format_bytes(plan.rf_ensemble_bytes)} "
            f"ensembles asking for {budget.format_bytes(plan.rf_rate_bytes_s)}/s.",
        )
    widget._system_panel.refresh_dma_link()


def observe_frame(widget: "EffusiveWidget", frame: int, time_s: float) -> None:
    """Record a published ensemble, and stop once the measurement has run long enough.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget whose acquisition runs the measurement.
    frame : int
        Frame counter read from the shared memory.
    time_s : float
        Hardware time tag of that ensemble [s].
    """
    run = widget._dma_measurement
    if run is None or frame < 1 or widget._run_button_state != "running":
        return
    if run.samples and run.samples[-1].frame == frame:
        return
    reader = widget._shared_memory_reader
    wait_ms = reader.read_timing()["wait_ms"] if reader is not None else 0.0
    run.samples.append(dma_calibration.DmaSample(frame, time_s, wait_ms))
    now = time.monotonic()
    if run.started_s is None:
        run.started_s = now
    elapsed_s = now - run.started_s
    widget._system_panel.refresh_dma_link(
        max(0.0, dma_calibration.CALIBRATION_SECONDS - elapsed_s)
    )
    if elapsed_s >= dma_calibration.CALIBRATION_SECONDS:
        worker_module.stop_acquisition(widget)


def finish_measurement(widget: "EffusiveWidget") -> None:
    """Judge a measurement once its acquisition has stopped, and save a measured rate.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget whose acquisition ran the measurement.
    """
    run = widget._dma_measurement
    if run is None:
        return
    widget._dma_measurement = None
    if run.hidden_layer is not None:
        run.hidden_layer.visible = True
    result = dma_calibration.measure_bandwidth(
        run.samples, run.rf_bytes, run.nominal_period_s
    )
    _log(widget, result.message)
    if result.verdict == "measured" and result.bandwidth_bytes_s is not None:
        system = widget._config.system
        system.dma_bandwidth_gib_s = dma_calibration.round_down_gib_s(
            result.bandwidth_bytes_s
        )
        system.dma_bandwidth_measured_on = datetime.date.today().isoformat()
        cf_config.save_config(widget._config)
        sp = widget._sequence_panel
        sp._update_depth_limits()
        sp.refresh_budget(fresh_resources=True)
        show_info(result.message)
    else:
        show_warning(result.message)
    widget._system_panel.refresh_dma_link()
