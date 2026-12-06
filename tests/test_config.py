"""Test startup with saved settings from another Effusive version."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from effusive import cli, config


class ConfigStartupTests(unittest.TestCase):
    """Check startup errors for unsupported saved settings."""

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
