"""Tests for MATLAB Engine metadata without loading native MATLAB libraries."""

from __future__ import annotations

import os
import tempfile
import tomllib
import unittest
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from unittest.mock import Mock, patch

from effusive import config, matlab_worker
from effusive.matlab_installation import get_matlab_root


class MatlabInstallationTests(unittest.TestCase):
    """Keep installed Engine metadata authoritative for MATLAB discovery."""

    def setUp(self) -> None:
        """Provide isolated metadata and distribution lookup."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.arch_file = self.directory / "_arch.txt"
        engine = Mock()
        engine.locate_file.return_value = self.arch_file
        lookup = patch("effusive.matlab_installation.distribution", return_value=engine)
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)

    def test_recorded_root_without_importing_matlab(self) -> None:
        """Read even a moved installation without importing its native modules."""
        root = self.directory / "MATLAB" / "R2024a"
        self.arch_file.write_text(
            f"glnxa64\n{root / 'bin' / 'glnxa64'}\nengine\nextern\n",
            encoding="utf-8",
        )
        with (
            patch.dict("sys.modules", {"matlab": None}),
            patch.dict(os.environ, {"MATLAB_ROOT": "/ignored"}),
        ):
            self.assertEqual(get_matlab_root(), root)
        self.lookup.assert_called_once_with("matlabengine")

    def test_missing_engine(self) -> None:
        """Explain when the Engine distribution is not installed."""
        self.lookup.side_effect = PackageNotFoundError("matlabengine")
        with self.assertRaisesRegex(RuntimeError, "not installed"):
            get_matlab_root()

    def test_missing_metadata(self) -> None:
        """Report unreadable metadata without trying native imports."""
        with self.assertRaisesRegex(RuntimeError, "Cannot read"):
            get_matlab_root()

    def test_malformed_metadata(self) -> None:
        """Reject incomplete metadata and invalid recorded binary paths."""
        for text in (
            "",
            "glnxa64\n",
            "glnxa64\nrelative/bin/glnxa64\nx\ny\n",
            f"glnxa64\n{self.directory / 'wrong' / 'glnxa64'}\nx\ny\n",
        ):
            with self.subTest(text=text):
                self.arch_file.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "Invalid"):
                    get_matlab_root()

    def test_worker_rejects_missing_recorded_root(self) -> None:
        """Ignore explicit and environment overrides when MATLAB has moved."""
        root = self.directory / "missing"
        with (
            patch("effusive.matlab_worker.get_matlab_root", return_value=root),
            patch.dict(os.environ, {"MATLAB_ROOT": str(self.directory)}),
        ):
            with self.assertRaisesRegex(
                RuntimeError, "recorded installation does not exist"
            ):
                matlab_worker.main({"matlabRoot": str(self.directory)})

    def test_worker_uses_engine_root_for_library_path(self) -> None:
        """Configure native lookup from the same root the UI displays."""
        engine = Mock()
        engine.start_matlab.side_effect = RuntimeError("stop before MATLAB startup")
        matlab = Mock(engine=engine)
        with (
            patch(
                "effusive.matlab_worker.get_matlab_root", return_value=self.directory
            ),
            patch("effusive.matlab_worker.sys.platform", "linux"),
            patch.dict("sys.modules", {"matlab": matlab, "matlab.engine": engine}),
            patch.dict(
                os.environ, {"LD_LIBRARY_PATH": "/existing", "MATLAB_ROOT": "/ignored"}
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "stop before MATLAB startup"):
                matlab_worker.main(
                    {
                        "matlabRoot": "/ignored",
                        "echoFrameMexRoot": str(self.directory),
                        "vantageRoot": str(self.directory),
                    }
                )
            self.assertEqual(
                os.environ["LD_LIBRARY_PATH"],
                f"{self.directory / 'bin' / 'glnxa64'}:/existing",
            )

    def test_saved_matlab_override_is_discarded(self) -> None:
        """Preserve other user settings while retiring the old MATLAB override."""
        saved = self.directory / "current_config.toml"
        with (
            patch.object(config, "USER_CONFIG_DIR", self.directory),
            patch.object(config, "USER_CONFIG_PATH", saved),
        ):
            original = config.load_default_config()
            original.system.vantage_root = "/keep/vantage"
            config.save_config(original)
            saved.write_text(
                saved.read_text(encoding="utf-8").replace(
                    "[system]\n", '[system]\nmatlab_root = "/old/MATLAB"\n'
                ),
                encoding="utf-8",
            )
            loaded = config.load_config()
            self.assertEqual(loaded.system.vantage_root, "/keep/vantage")
            config.save_config(loaded)
            data = tomllib.loads(saved.read_text(encoding="utf-8"))
            self.assertNotIn("matlab_root", data["system"])


if __name__ == "__main__":
    unittest.main()
