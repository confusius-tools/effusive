"""Configuration loading and persistence for Effusive.

Provides dataclasses for all tunable parameters and two-file persistence:
`default_config.toml` ships with the package and is never modified; the user's
`~/.config/effusive/current_config.toml` is created on first run and updated
when the widget closes or when a reset-to-defaults button is pressed.
"""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import TYPE_CHECKING

import platformdirs
import tomli_w

from effusive import txrx_timing
from effusive.client import DEFAULT_PORT

if TYPE_CHECKING:
    from effusive.napari.widget import EffusiveWidget

_DEFAULT_CONFIG_PATH = Path(__file__).parent / "default_config.toml"
"""Shipped read-only defaults."""

USER_CONFIG_DIR = Path(platformdirs.user_config_dir("effusive"))
"""Platform-appropriate user config directory (XDG on Linux, AppData on Windows)."""

USER_CONFIG_PATH = USER_CONFIG_DIR / "current_config.toml"
"""User-writable config file; created from defaults on first run."""


class UnsupportedConfigError(ValueError):
    """The saved configuration contains settings unknown to this version."""


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass
class ProbeConfig:
    """Sequence defaults for a single probe model.

    Attributes
    ----------
    transmit_frequency_mhz : float
        Default transmit centre frequency in MHz.
    txrx_frame_rate_hz : float
        Default TX/RX frame rate in Hz. It is rounded to a rate the sequencer can
        realize, which takes whole microseconds between TX/RX events, so a saved
        rate may have decimals.
    n_transmissions : int
        Default number of plane-wave transmissions per ensemble.
    n_repeats : int
        Default ensemble size (number of TX/RX cycles).
    planewave_opening_angle_deg : int
        Default compound plane-wave opening half-angle in degrees.
    """

    transmit_frequency_mhz: float
    txrx_frame_rate_hz: float
    n_transmissions: int
    n_repeats: int
    planewave_opening_angle_deg: int


@dataclass
class SystemConfig:
    """Persistent system-level settings.

    Attributes
    ----------
    default_probe : str
        Probe name selected at startup.
    storage_path : str
        Directory for saved data. Empty by default: the user must choose one
        before starting acquisition.
    vantage_root : str
        Optional Vantage (Verasonics) installation root override.
    echoframe_mex_root : str
        Optional EchoFrame runtime-MEX files directory override.
    simulate_mode : bool
        Whether simulate mode is on at startup.
    remote_control_port : int
        Local TCP port of the remote control, see `effusive.client`.
    rf_clipping_level : int
        Stored RF sample value at which the A/D converter saturates, at a receive
        apodization of 1. The RF snapshot marks values at or above it as clipped.
        Verasonics documents 16384 for a 14-bit converter: half of int16 full scale,
        leaving one bit of headroom. Whether that holds for every converter
        resolution is not documented, which is why the level is a setting.
    dma_bandwidth_gib_s : float
        Bandwidth of the DMA link that moves the RF from the Verasonics hardware to
        the host, in GiB/s. Verasonics advertises 6.6 GB/s (6.15 GiB/s) sustained over
        8 lanes of PCIe Gen 3; a Vantage 128 measured 4.95 GiB/s on 21 December 2026,
        hence 4.9. Halve it for a universal transducer adapter that splits the lanes
        across two connectors, such as the 260-D with a 128-channel array, and lower
        it for a host slot with fewer lanes or an older generation. The Measure
        button of the System panel measures it.
    dma_bandwidth_measured_on : str
        Date the bandwidth was measured on this machine, as `YYYY-MM-DD`, or empty
        while it is the default.
    probes_without_id_chip : list of str
        Probes whose connector reports no ID although their model has one, such as
        a modified L22-14v. They must report none, like the MiniProbe, and effusive
        can then no longer tell them apart from it. Each keeps its own voltage limit.
    """

    default_probe: str
    storage_path: str
    vantage_root: str = ""
    echoframe_mex_root: str = ""
    simulate_mode: bool = True
    remote_control_port: int = DEFAULT_PORT
    rf_clipping_level: int = 16384
    dma_bandwidth_gib_s: float = 4.9
    dma_bandwidth_measured_on: str = ""
    probes_without_id_chip: list[str] = field(default_factory=list)


@dataclass
class SequenceConfig:
    """Sequence parameters that are probe-independent.

    Attributes
    ----------
    transmit_pulse_length : int
        Default pulse length in half-cycles.
    imaging_depth_mm : float
        Default desired end depth in millimetres.
    sound_speed_m_s : float
        Speed of sound assumed by the sequence, in m/s. It converts the imaging depth
        into receive samples and the depth of an echo into a time, so it also sets the
        shortest TX/RX period that the depth allows.
    """

    transmit_pulse_length: int
    imaging_depth_mm: float
    sound_speed_m_s: float = 1510.0


@dataclass
class AcquisitionConfig:
    """Live-adjustable acquisition parameter defaults.

    Attributes
    ----------
    voltage_v : float
        Default transmit voltage in volts.
    tx_aperture_percent : int
        Default TX aperture as a percentage of the full array.
    rx_aperture_percent : int
        Default RX aperture as a percentage of the full array.
    svd_tissue_percent : float
        Share of the strongest SVD components rejected as tissue clutter [%].
    svd_noise_percent : float
        Share of the weakest SVD components rejected as noise [%]. Zero rejects none.
    tgc_control_points : list of int
        Eight TGC control-point values in the range 0–1023.
    """

    voltage_v: float
    tx_aperture_percent: int
    rx_aperture_percent: int
    svd_tissue_percent: float
    svd_noise_percent: float = 0.0
    tgc_control_points: list[int] = field(default_factory=lambda: [900] * 8)
    tgc_all_gain: float = 0.0


@dataclass
class StackConfig:
    """Z-stack acquisition defaults.

    Attributes
    ----------
    step_mm : float
        Default inter-slice step size in millimetres.
    n_slices : int
        Default number of slices.
    frames_per_slice : int
        Default number of Power Doppler frames to accumulate per slice.
    settle_ms : int
        Default motor settle time in milliseconds.
    motor_min_mm : float
        Lowest position the motor may move to [mm], to keep the probe clear of an
        obstacle. The motor itself accepts nothing below 0, its home.
    motor_max_mm : float
        Highest position the motor may move to [mm]. Infinity leaves the travel
        the motor reports as the only limit.
    motor_port : str
        Serial port of the stack motor, such as `COM1`. Empty selects the dummy
        motor, which moves nothing.
    """

    step_mm: float
    n_slices: int
    frames_per_slice: int
    settle_ms: int
    motor_min_mm: float
    motor_max_mm: float
    motor_port: str


@dataclass
class BidsConfig:
    """Persistent BIDS-like recording metadata defaults.

    Attributes
    ----------
    subject : str
        Default subject label without the `sub-` prefix.
    session : str
        Default session label without the `ses-` prefix.
    task : str
        Default task label without the `task-` prefix.
    acq : str
        Default acquisition label without the `acq-` prefix.
    proc : str
        Default processing label without the `proc-` prefix.
    run : int
        Default run value for recordings.
    """

    subject: str = ""
    session: str = ""
    task: str = ""
    acq: str = ""
    proc: str = ""
    run: int = 1


@dataclass
class CropConfig:
    """Persisted crop ROI shape.

    Attributes
    ----------
    vertices : list of list of float
        Four `[row, col]` vertices of the last applied rectangle in pixel
        coordinates.  An empty list means no crop ROI is saved.
    """

    vertices: list[list[float]] = field(default_factory=list)


@dataclass
class EffusiveConfig:
    """Top-level Effusive configuration.

    Attributes
    ----------
    probe_names : list of str
        Ordered list of available probe model names.
    system : SystemConfig
        System-level settings.
    probe_defaults : dict of str to ProbeConfig
        Per-probe sequence defaults keyed by probe name.
    sequence : SequenceConfig
        Probe-independent sequence defaults.
    acquisition : AcquisitionConfig
        Live-adjustable acquisition defaults.
    stack : StackConfig
        Z-stack acquisition defaults.
    bids : BidsConfig
        BIDS-like storage defaults and entity labels.
    crop : CropConfig
        Last applied crop ROI vertices.
    """

    probe_names: list[str]
    system: SystemConfig
    probe_defaults: dict[str, ProbeConfig]
    sequence: SequenceConfig
    acquisition: AcquisitionConfig
    stack: StackConfig
    bids: BidsConfig = field(default_factory=BidsConfig)
    crop: CropConfig = field(default_factory=CropConfig)

    def get_probe(self, name: str) -> ProbeConfig:
        """Return the config for a probe, falling back to the first available.

        Parameters
        ----------
        name : str
            Probe model name.

        Returns
        -------
        ProbeConfig
            Config for `name` if present, otherwise the first entry.
        """
        return self.probe_defaults.get(name) or next(iter(self.probe_defaults.values()))


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------


def _config_from_dict(data: dict, *, saved: bool = False) -> EffusiveConfig:
    """Build an EffusiveConfig from a raw TOML-parsed dictionary.

    Parameters
    ----------
    data : dict
        Dictionary as returned by `tomllib.load`.
    saved : bool, optional
        Report unsupported user settings after handling retired keys.

    Returns
    -------
    EffusiveConfig
        Fully populated config object.
    """
    with _DEFAULT_CONFIG_PATH.open("rb") as defaults_file:
        default_data = tomllib.load(defaults_file)

    stack_data = dict(default_data.get("stack", {}))
    stack_data.update(data.get("stack", {}))

    bids_data = dict(default_data.get("bids", {}))
    bids_data.update(data.get("bids", {}))

    system_data = dict(default_data.get("system", {}))
    system_data.update(data.get("system", {}))
    # MATLAB's location now belongs to the installed Engine, not saved settings.
    system_data.pop("matlab_root", None)
    # The UDP server left with mpep, which a separate bridge now speaks.
    system_data.pop("udp_control_enabled", None)
    system_data.pop("udp_control_port", None)

    acquisition_data = dict(default_data["acquisition"])
    acquisition_data.update(data["acquisition"])
    # Earlier names of the SVD cutoffs: counts, and percentages before them.
    for old_key in (
        "svd_tissue_components",
        "svd_noise_components",
        "svd_threshold_percent",
        "svd_lower_threshold_percent",
    ):
        acquisition_data.pop(old_key, None)

    if saved:
        _check_saved_config_keys(
            {**data, "system": system_data, "acquisition": acquisition_data}
        )

    unknown = set(system_data.get("probes_without_id_chip", [])) - set(
        data["probe_names"]
    )
    if unknown:
        raise UnsupportedConfigError(
            f"system.probes_without_id_chip names unknown probes: "
            f"{', '.join(sorted(unknown))}. Known probes: "
            f"{', '.join(data['probe_names'])}."
        )

    return EffusiveConfig(
        probe_names=data["probe_names"],
        system=SystemConfig(**system_data),
        probe_defaults={
            name: ProbeConfig(**probe_data)
            for name, probe_data in data.get("probe_defaults", {}).items()
        },
        sequence=SequenceConfig(**data["sequence"]),
        acquisition=AcquisitionConfig(**acquisition_data),
        stack=StackConfig(**stack_data),
        bids=BidsConfig(**bids_data),
        crop=CropConfig(vertices=data.get("crop", {}).get("vertices", [])),
    )


def _config_to_dict(config: EffusiveConfig) -> dict:
    """Serialise a EffusiveConfig to a plain dictionary suitable for TOML.

    Parameters
    ----------
    config : EffusiveConfig
        Config object to serialise.

    Returns
    -------
    dict
        Nested dict ready to pass to `tomli_w.dumps`.
    """
    return {
        "probe_names": config.probe_names,
        "system": {
            "default_probe": config.system.default_probe,
            "storage_path": config.system.storage_path,
            "vantage_root": config.system.vantage_root,
            "echoframe_mex_root": config.system.echoframe_mex_root,
            "simulate_mode": config.system.simulate_mode,
            "remote_control_port": config.system.remote_control_port,
            "rf_clipping_level": config.system.rf_clipping_level,
            "dma_bandwidth_gib_s": config.system.dma_bandwidth_gib_s,
            "dma_bandwidth_measured_on": config.system.dma_bandwidth_measured_on,
            "probes_without_id_chip": config.system.probes_without_id_chip,
        },
        "probe_defaults": {
            name: {
                "transmit_frequency_mhz": p.transmit_frequency_mhz,
                "txrx_frame_rate_hz": p.txrx_frame_rate_hz,
                "n_transmissions": p.n_transmissions,
                "n_repeats": p.n_repeats,
                "planewave_opening_angle_deg": p.planewave_opening_angle_deg,
            }
            for name, p in config.probe_defaults.items()
        },
        "sequence": {
            "transmit_pulse_length": config.sequence.transmit_pulse_length,
            "imaging_depth_mm": config.sequence.imaging_depth_mm,
            "sound_speed_m_s": config.sequence.sound_speed_m_s,
        },
        "acquisition": {
            "voltage_v": config.acquisition.voltage_v,
            "tx_aperture_percent": config.acquisition.tx_aperture_percent,
            "rx_aperture_percent": config.acquisition.rx_aperture_percent,
            "svd_tissue_percent": config.acquisition.svd_tissue_percent,
            "svd_noise_percent": config.acquisition.svd_noise_percent,
            "tgc_control_points": config.acquisition.tgc_control_points,
            "tgc_all_gain": config.acquisition.tgc_all_gain,
        },
        "stack": {
            "step_mm": config.stack.step_mm,
            "n_slices": config.stack.n_slices,
            "frames_per_slice": config.stack.frames_per_slice,
            "settle_ms": config.stack.settle_ms,
            "motor_min_mm": config.stack.motor_min_mm,
            "motor_max_mm": config.stack.motor_max_mm,
            "motor_port": config.stack.motor_port,
        },
        "bids": {
            "subject": config.bids.subject,
            "session": config.bids.session,
            "task": config.bids.task,
            "acq": config.bids.acq,
            "proc": config.bids.proc,
            "run": config.bids.run,
        },
        "crop": {
            "vertices": config.crop.vertices,
        },
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def validate_crop_vertices(vertices: list) -> bool:
    """Return True if `vertices` is a valid saved crop rectangle.

    A valid entry is a list of exactly four `[row, col]` pairs where both
    values are finite numbers.  This guards against hand-edited config files
    that contain malformed data.

    Parameters
    ----------
    vertices : list
        Value read from the `crop.vertices` config field.

    Returns
    -------
    bool
        `True` when the vertices can safely be passed to the shapes layer.
    """
    if not isinstance(vertices, list) or len(vertices) != 4:
        return False
    for point in vertices:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            return False
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in point):
            return False
    return True


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_default_config() -> EffusiveConfig:
    """Load the shipped read-only default configuration.

    Returns
    -------
    EffusiveConfig
        Config populated from `default_config.toml`.
    """
    with _DEFAULT_CONFIG_PATH.open("rb") as f:
        return _config_from_dict(tomllib.load(f))


def _check_saved_config_keys(data: dict) -> None:
    """Report all unknown keys in sections unpacked into dataclasses."""
    sections = [
        ("system", data.get("system"), SystemConfig),
        ("sequence", data.get("sequence"), SequenceConfig),
        ("acquisition", data.get("acquisition"), AcquisitionConfig),
        ("stack", data.get("stack"), StackConfig),
        ("bids", data.get("bids"), BidsConfig),
    ]
    probes = data.get("probe_defaults", {})
    if isinstance(probes, dict):
        sections.extend(
            (f"probe_defaults.{name}", settings, ProbeConfig)
            for name, settings in probes.items()
        )
    unknown = []
    for section, settings, config_class in sections:
        if isinstance(settings, dict):
            supported = {field.name for field in fields(config_class)}
            unknown.extend(
                f"[{section}] {key}" for key in sorted(settings.keys() - supported)
            )
    if unknown:
        settings_list = "\n".join(f"  - {setting}" for setting in unknown)
        raise UnsupportedConfigError(
            f"Saved settings in {USER_CONFIG_PATH} are not supported by this "
            f"version of Effusive:\n{settings_list}\n"
            "The file was not changed. Back it up, then remove the listed settings "
            "and restart, or run the Effusive version that supports them."
        )


def load_config() -> EffusiveConfig:
    """Load the user config, creating it from defaults if it does not exist.

    Returns
    -------
    EffusiveConfig
        Config populated from `~/.config/effusive/current_config.toml`,
        or from the shipped defaults if no user config exists yet.

    Raises
    ------
    UnsupportedConfigError
        If the saved file contains settings not supported by this version.
    """
    if USER_CONFIG_PATH.exists():
        with USER_CONFIG_PATH.open("rb") as f:
            return _config_from_dict(tomllib.load(f), saved=True)
    config = load_default_config()
    save_config(config)
    return config


def save_config(config: EffusiveConfig) -> None:
    """Write a config object to the user config file.

    Creates `~/.config/effusive/` if it does not exist.

    Parameters
    ----------
    config : EffusiveConfig
        Config to persist.

    Returns
    -------
    None
        Writes `~/.config/effusive/current_config.toml` in place.
    """
    USER_CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with USER_CONFIG_PATH.open("wb") as f:
        tomli_w.dump(_config_to_dict(config), f)


def update_config_from_widget(widget: "EffusiveWidget") -> None:
    """Collect current widget values into `widget._config` and save to disk.

    Reads all slider/spinbox values from the widget and writes them into the
    corresponding config fields, then calls `save_config`. Attributes are
    checked with `hasattr` so this is safe to call before all panels are built.

    Parameters
    ----------
    widget : EffusiveWidget
        Widget instance owning the UI controls and `_config`.

    Returns
    -------
    None
        Mutates `widget._config` in place and writes the user config file.
    """
    cfg = widget._config

    if hasattr(widget, "_system_panel"):
        cfg.system.simulate_mode = widget._system_panel._simulate_checkbox.isChecked()
    if hasattr(widget, "_sequence_panel"):
        cfg.system.default_probe = widget._sequence_panel._probe_combo.currentText()
    if hasattr(widget, "_system_panel"):
        cfg.system.vantage_root = widget._system_panel._vantage_root_edit.text().strip()
        cfg.system.echoframe_mex_root = (
            widget._system_panel._echoframe_mex_root_edit.text().strip()
        )
    if hasattr(widget, "_metadata_panel"):
        cfg.system.storage_path = widget._metadata_panel._storage_edit.text().strip()

    probe_name = cfg.system.default_probe
    if probe_name not in cfg.probe_defaults:
        cfg.probe_defaults[probe_name] = cfg.get_probe(probe_name)
    probe = cfg.probe_defaults[probe_name]

    if hasattr(widget, "_sequence_panel"):
        sp = widget._sequence_panel
        probe.transmit_frequency_mhz = sp._freq_slider.value() / 1000.0
        probe.txrx_frame_rate_hz = txrx_timing.period_to_rate(
            sp._fps_slider.period_us()
        )
        probe.n_transmissions = sp._tx_count_slider.value()
        probe.n_repeats = sp._ensemble_slider.value()
        probe.planewave_opening_angle_deg = sp._angle_slider.value()
        cfg.sequence.transmit_pulse_length = sp._pulse_slider.value()
        cfg.sequence.imaging_depth_mm = sp.depth_mm()
        cfg.sequence.sound_speed_m_s = sp._sound_speed_spinbox.value()

    if hasattr(widget, "_processing_panel"):
        pp = widget._processing_panel
        cfg.system.rf_clipping_level = pp._clipping_level_spinbox.value()
        cfg.acquisition.voltage_v = pp._voltage_slider.value() / 10.0
        cfg.acquisition.tx_aperture_percent = pp._tx_aperture_slider.value()
        cfg.acquisition.rx_aperture_percent = pp._rx_aperture_slider.value()
        cfg.acquisition.svd_tissue_percent, cfg.acquisition.svd_noise_percent = (
            pp.svd_percents
        )
        if len(pp._tgc_sliders) == 8:
            cfg.acquisition.tgc_control_points = [s.value() for s in pp._tgc_sliders]

    if hasattr(widget, "_stack_panel"):
        stp = widget._stack_panel
        cfg.stack.step_mm = stp._stack_step_mm_spinbox.value()
        cfg.stack.n_slices = stp._stack_n_slices_spinbox.value()
        cfg.stack.frames_per_slice = stp._stack_npdi_per_slice_spinbox.value()
        cfg.stack.settle_ms = stp._stack_settle_ms_spinbox.value()
        cfg.stack.motor_port = stp._stack_motor_combo.port()

    if hasattr(widget, "_metadata_panel"):
        mp = widget._metadata_panel
        cfg.bids.subject = mp._subject_edit.text().strip()
        cfg.bids.session = mp._session_edit.text().strip()
        cfg.bids.task = mp._task_edit.text().strip()
        cfg.bids.acq = mp._acq_edit.text().strip()
        cfg.bids.proc = mp._proc_edit.text().strip()
        cfg.bids.run = mp._run_spinbox.value()

    save_config(cfg)
