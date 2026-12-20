"""Test startup with saved Effusive settings."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from effusive import budget, cli, config, endurance


class ConfigStartupTests(unittest.TestCase):
    """Check startup with compatible and incompatible settings."""

    def test_startup_with_saved_storage_folder(self) -> None:
        """Open with a saved folder and refresh the verdict when it changes."""
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            saved = config.load_default_config()
            saved.system.storage_path = str(folder)
            with (
                patch.object(config, "USER_CONFIG_DIR", folder),
                patch.object(
                    config, "USER_CONFIG_PATH", folder / "current_config.toml"
                ),
                patch.object(
                    budget,
                    "query_system_resources",
                    return_value=budget.SystemResources(),
                ),
                patch.object(
                    endurance.platformdirs, "user_cache_dir", return_value=tmp
                ),
            ):
                config.save_config(saved)
                viewer = cli.napari.Viewer(show=False)
                try:
                    widget = cli.make_main_widget(viewer)
                    widget.deleteLater()
                    panel = widget._sequence_panel
                    group = panel.preflight_group
                    self.assertIn("not run", group._summary.text())

                    described = panel.endurance._sequence_and_folder()
                    assert described is not None
                    sequence, storage = described
                    times = endurance.EnduranceTimes(
                        (0.3,) * 24, 0.6, 1_000_000_000, 0.6, 0.0, 4
                    )
                    panel.endurance._cache.store(
                        endurance.signature(sequence, storage),
                        endurance.judge(times),
                        budget.free_disk_bytes(str(storage)) or 0,
                    )
                    panel.refresh_endurance()
                    self.assertIn("can run this sequence", group._summary.text())

                    other_folder = folder / "other"
                    other_folder.mkdir()
                    edit = widget._metadata_panel._storage_edit
                    edit.setText(str(other_folder))
                    self.assertIn("not run", group._summary.text())
                    self.assertEqual(group._summary.toolTip(), "")
                    edit.setText(str(folder))
                    self.assertIn("can run this sequence", group._summary.text())
                finally:
                    viewer.close()

    def test_unsupported_config_stops_startup_without_writing(self) -> None:
        """List incompatible settings together and leave the original file alone."""
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "current_config.toml"
            with (
                patch.object(config, "USER_CONFIG_DIR", path.parent),
                patch.object(config, "USER_CONFIG_PATH", path),
                patch.object(cli.napari, "Viewer") as viewer,
                patch.object(cli.napari, "run") as run,
                patch.object(
                    cli, "make_main_widget", side_effect=lambda _: config.load_config()
                ),
            ):
                config.load_config()
                valid = (
                    path.read_text(encoding="utf-8")
                    .replace(
                        "[system]\n", '[system]\nmatlab_root = "old-matlab-path"\n'
                    )
                    .replace(
                        "[acquisition]\n", "[acquisition]\nsvd_threshold_percent = 15\n"
                    )
                )
                path.write_text(
                    valid.replace(
                        "[system]\n", '[system]\nbeamformer = "DAS"\n'
                    ).replace(
                        "[sequence]\n", "[sequence]\nspeed_of_sound_m_s = 1510.0\n"
                    ),
                    encoding="utf-8",
                )
                original = path.read_bytes()

                with self.assertRaises(SystemExit) as raised:
                    cli.main()

                message = str(raised.exception)
                self.assertTrue(message.startswith("Effusive could not start:"))
                self.assertIn(str(path), message)
                self.assertIn("[system] beamformer", message)
                self.assertIn("[sequence] speed_of_sound_m_s", message)
                self.assertIn("Back it up", message)
                self.assertEqual(path.read_bytes(), original)
                viewer.return_value.close.assert_called_once_with()
                run.assert_not_called()

                path.write_text(valid, encoding="utf-8")
                self.assertEqual(config.load_config(), config.load_default_config())
