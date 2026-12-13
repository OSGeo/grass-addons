"""Unit tests for m.printws ImageMagick execution error handling."""

import builtins
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch


class _FatalError(RuntimeError):
    """Test exception raised when mocked grass.script.fatal is called."""


def _load_m_printws():
    if not hasattr(builtins, "_"):
        builtins._ = lambda text: text

    try:
        import grass.script  # noqa: F401
    except ImportError:
        grass_mod = types.ModuleType("grass")
        script_mod = types.ModuleType("grass.script")
        utils_mod = types.ModuleType("grass.script.utils")
        exceptions_mod = types.ModuleType("grass.exceptions")

        class CalledModuleError(Exception):
            pass

        def _fatal(msg):
            raise _FatalError(msg)

        script_mod.verbose = lambda msg: None
        script_mod.fatal = _fatal
        script_mod.utils = utils_mod
        utils_mod.try_rmdir = lambda path: None
        exceptions_mod.CalledModuleError = CalledModuleError
        grass_mod.script = script_mod

        sys.modules.setdefault("grass", grass_mod)
        sys.modules.setdefault("grass.script", script_mod)
        sys.modules.setdefault("grass.script.utils", utils_mod)
        sys.modules.setdefault("grass.exceptions", exceptions_mod)

    module_path = Path(__file__).resolve().parents[1] / "m.printws.py"
    spec = importlib.util.spec_from_file_location("m_printws_under_test", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestRunImageMagick(unittest.TestCase):
    """Tests for run_imagemagick() in m.printws."""

    @classmethod
    def setUpClass(cls):
        cls.module = _load_m_printws()

    def test_success_when_returncode_zero_and_output_exists(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_file = os.path.join(tmpdir, "map out.pdf")
            with open(output_file, "wb") as handle:
                handle.write(b"%PDF-1.4")

            completed = subprocess.CompletedProcess(
                args=["convert", output_file], returncode=0, stderr=""
            )
            with (
                patch.object(
                    self.module.subprocess, "run", return_value=completed
                ) as mock_run,
                patch.object(
                    self.module.gs, "fatal", side_effect=_FatalError
                ) as mock_fatal,
            ):
                self.module.run_imagemagick(["convert", output_file], output_file)

            mock_run.assert_called_once_with(
                ["convert", output_file],
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            mock_fatal.assert_not_called()

    def test_nonzero_returncode_calls_fatal(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_file = os.path.join(tmpdir, "out.pdf")
            completed = subprocess.CompletedProcess(
                args=["convert", output_file],
                returncode=1,
                stderr="convert: unable to open image",
            )
            with (
                patch.object(self.module.subprocess, "run", return_value=completed),
                patch.object(
                    self.module.gs, "fatal", side_effect=_FatalError
                ) as mock_fatal,
            ):
                with self.assertRaises(_FatalError):
                    self.module.run_imagemagick(["convert", output_file], output_file)

            msg = mock_fatal.call_args[0][0]
            self.assertIn("1", msg)
            self.assertIn("unable to open image", msg)

    def test_missing_executable_calls_fatal(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_file = os.path.join(tmpdir, "out.pdf")
            with (
                patch.object(
                    self.module.subprocess,
                    "run",
                    side_effect=FileNotFoundError("No such file"),
                ),
                patch.object(
                    self.module.gs, "fatal", side_effect=_FatalError
                ) as mock_fatal,
            ):
                with self.assertRaises(_FatalError):
                    self.module.run_imagemagick(["convert", output_file], output_file)

            self.assertIn("not found", mock_fatal.call_args[0][0])

    def test_missing_output_file_with_zero_returncode_calls_fatal(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output_file = os.path.join(tmpdir, "missing.pdf")
            completed = subprocess.CompletedProcess(
                args=["convert", output_file], returncode=0, stderr=""
            )
            with (
                patch.object(self.module.subprocess, "run", return_value=completed),
                patch.object(
                    self.module.gs, "fatal", side_effect=_FatalError
                ) as mock_fatal,
            ):
                with self.assertRaises(_FatalError):
                    self.module.run_imagemagick(["convert", output_file], output_file)

            self.assertIn("without creating", mock_fatal.call_args[0][0])

    def test_finalize_args_preserves_quoted_parameters_and_spaced_paths(self):
        base_args = [
            "convert",
            "-limit",
            "memory",
            "720000000",
            "(",
            "/tmp/my dir/layer 1.bmp",
            "-channel",
            "a",
            "-evaluate",
            "multiply",
            "0.5",
            "+channel",
            ")",
        ]
        output_file = "/tmp/my output/map sheet.pdf"
        args = self.module.finalize_imagemagick_args(
            base_args,
            '-title "My Map Sheet" -gravity center',
            150,
            output_file,
        )

        self.assertEqual(
            args,
            [
                *base_args,
                "-layers",
                "flatten",
                "-compress",
                "jpeg",
                "-quality",
                "92",
                "-title",
                "My Map Sheet",
                "-gravity",
                "center",
                "-units",
                "PixelsPerInch",
                "-density",
                "150",
                output_file,
            ],
        )

    def test_windows_and_unix_prefix_semantics_with_spaced_paths(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            spaced_dir = os.path.join(tmpdir, "dir with spaces")
            os.makedirs(spaced_dir)
            output_file = os.path.join(spaced_dir, "final map.pdf")
            with open(output_file, "wb") as handle:
                handle.write(b"%PDF-1.4")

            for prefix in (["convert"], ["magick", "convert"]):
                im_args = self.module.finalize_imagemagick_args(
                    [*prefix, os.path.join(spaced_dir, "layer 1.bmp")],
                    "",
                    300,
                    output_file,
                )
                completed = subprocess.CompletedProcess(
                    args=im_args, returncode=0, stderr=""
                )
                with (
                    patch.object(
                        self.module.subprocess, "run", return_value=completed
                    ) as mock_run,
                    patch.object(
                        self.module.gs, "fatal", side_effect=_FatalError
                    ) as mock_fatal,
                ):
                    self.module.run_imagemagick(im_args, output_file)

                self.assertEqual(mock_run.call_args[0][0][: len(prefix)], prefix)
                self.assertEqual(mock_run.call_args[0][0][-1], output_file)
                mock_fatal.assert_not_called()


if __name__ == "__main__":
    unittest.main()
