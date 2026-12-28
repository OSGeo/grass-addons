#!/usr/bin/env python3
"""Synthetic-data tests for r.slope.uncertainty.

Run inside a projected GRASS GIS session:

    grass --tmp-project EPSG:32633 --exec python -m unittest discover -s tests -v

or on Windows:

    grass84.bat -c EPSG:32633 %TEMP%\\slu_test --exec ^
        python -m unittest discover -s <repo>\\tests -v
"""

import json
import os
import subprocess
import sys
import unittest
from datetime import datetime

import numpy as np

import grass.script as gs
from grass.pygrass.raster import RasterRow


SCRIPT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "r.slope.uncertainty.py")
)


def read_raster(name):
    """Read a raster map into float64 numpy array; GRASS NULL becomes NaN."""
    with RasterRow(name, mode="r") as rast:
        rows, cols = rast.info.rows, rast.info.cols
        out = np.empty((rows, cols), dtype=np.float64)
        for r in range(rows):
            out[r] = np.asarray(rast[r], dtype=np.float64)
    return out


def run_module(prefix, **kwargs):
    """Run the plugin as a subprocess and return (returncode, stdout, stderr)."""
    args = [sys.executable, SCRIPT, "prefix={}".format(prefix)]
    for key, value in kwargs.items():
        args.append("{}={}".format(key.replace("_", ""), value))
    # GRASS messages on Windows may be in the system code page (GBK),
    # so decode defensively instead of assuming UTF-8.
    proc = subprocess.run(args, capture_output=True)
    stdout = proc.stdout.decode("utf-8", errors="replace")
    stderr = proc.stderr.decode("utf-8", errors="replace")
    return proc.returncode, stdout, stderr


def report_for(prefix):
    with open("{}_report.json".format(prefix), encoding="utf-8") as fh:
        return json.load(fh)


class SlopeUncertaintyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        gs.run_command("g.region", n=100, s=0, e=100, w=0, res=1)
        gs.mapcalc("slu_plane = 0.1 * x() + 0.05 * y()")
        gs.mapcalc("slu_flat = 100.0")
        gs.mapcalc(
            "slu_hole = if(row() > 20 && row() < 80 && col() > 20 && col() < 80, "
            "null(), slu_plane)"
        )
        gs.run_command(
            "r.slope.aspect",
            elevation="slu_plane",
            slope="slu_det",
            format="degrees",
            precision="DCELL",
            flags="a",
            quiet=True,
        )
        cls.det = read_raster("slu_det")
        cls.analytic_slope = float(np.degrees(np.arctan(np.hypot(0.1, 0.05))))
        cls.created_maps = ["slu_plane", "slu_flat", "slu_hole", "slu_det"]
        cls.created_reports = []

    @classmethod
    def tearDownClass(cls):
        names = set(cls.created_maps)
        for r in gs.read_command("g.list", type="raster", quiet=True).splitlines():
            r = r.strip()
            if r.startswith("slu_t") or r.startswith("tmp_"):
                names.add(r)
        if names:
            gs.run_command(
                "g.remove",
                flags="f",
                type="raster",
                name=",".join(sorted(names)),
                quiet=True,
            )
        for path in cls.created_reports:
            if os.path.exists(path):
                os.remove(path)

    def run_ok(self, prefix, **kwargs):
        rc, out, err = run_module(prefix, **kwargs)
        self.assertEqual(
            rc, 0, "Module failed:\nSTDOUT:\n{}\nSTDERR:\n{}".format(out, err)
        )
        for suffix in ("_mean", "_std"):
            self.created_maps.append(prefix + suffix)
        self.created_reports.append(os.path.abspath("{}_report.json".format(prefix)))
        return report_for(prefix)

    def test_01_zero_sigma_converges_to_deterministic_slope(self):
        """T1: sigma_z=0 reproduces deterministic slope and gives zero std."""
        self.run_ok(
            "slu_t_zero",
            elevation="slu_plane",
            sigma_z=0.0,
            iterations=3,
            seed=1,
        )
        mean = read_raster("slu_t_zero_mean")
        std = read_raster("slu_t_zero_std")
        self.assertTrue(np.allclose(mean, self.det, equal_nan=True, atol=1e-6))
        self.assertAlmostEqual(float(np.nanmean(mean)), self.analytic_slope, places=4)
        self.assertEqual(float(np.nanmax(std)), 0.0)

    def test_02_small_sigma_converges(self):
        """T2: tiny sigma_z yields near-deterministic slope."""
        self.run_ok(
            "slu_t_small",
            elevation="slu_plane",
            sigma_z=1e-6,
            iterations=5,
            seed=2,
        )
        mean = read_raster("slu_t_small_mean")
        std = read_raster("slu_t_small_std")
        self.assertLess(float(np.nanmax(np.abs(mean - self.det))), 1e-3)
        self.assertLess(float(np.nanmax(std)), 1e-3)

    def test_03_same_seed_is_bit_exact(self):
        """T3: identical seed gives bit-exact reproducible output."""
        r1 = self.run_ok(
            "slu_t_seed_a",
            elevation="slu_plane",
            sigma_z=0.5,
            iterations=8,
            seed=42,
        )
        r2 = self.run_ok(
            "slu_t_seed_b",
            elevation="slu_plane",
            sigma_z=0.5,
            iterations=8,
            seed=42,
        )
        for suffix in ("_mean", "_std"):
            a = read_raster("slu_t_seed_a" + suffix)
            b = read_raster("slu_t_seed_b" + suffix)
            self.assertTrue(np.array_equal(a, b, equal_nan=True), suffix)
        self.assertEqual(r1["inputs"]["seed"], 42)
        self.assertEqual(r2["inputs"]["seed"], 42)
        self.assertGreater(float(np.nanmean(read_raster("slu_t_seed_a_std"))), 0.0)

    def test_04_flat_plane_with_noise(self):
        """T4: zero slope plus noise produces positive slope and uncertainty."""
        self.run_ok(
            "slu_t_flat",
            elevation="slu_flat",
            sigma_z=0.5,
            iterations=10,
            seed=7,
        )
        mean = read_raster("slu_t_flat_mean")
        std = read_raster("slu_t_flat_std")
        self.assertGreater(float(np.nanmean(mean)), 0.0)
        self.assertGreater(float(np.nanmean(std)), 0.0)
        self.assertTrue(np.isfinite(mean[50, 50]))
        self.assertTrue(np.isfinite(std[50, 50]))

    def test_05_null_propagation(self):
        """T5: DEM NULLs propagate to outputs without failure."""
        self.run_ok(
            "slu_t_null",
            elevation="slu_hole",
            sigma_z=0.2,
            iterations=3,
            seed=3,
        )
        mean = read_raster("slu_t_null_mean")
        std = read_raster("slu_t_null_std")
        self.assertTrue(np.isnan(mean[50, 50]))
        self.assertTrue(np.isnan(std[50, 50]))
        self.assertGreater(int(np.count_nonzero(np.isnan(mean))), 59 * 59)
        self.assertTrue(np.isfinite(mean[5, 5]))

    def test_06_region_restored_and_temp_maps_cleaned(self):
        """T6 & T7: original computational region is restored; no temp maps remain."""
        gs.run_command("g.region", n=80, s=20, e=80, w=20, res=2)
        before = gs.parse_command("g.region", flags="g")
        try:
            self.run_ok(
                "slu_t_region",
                elevation="slu_plane",
                sigma_z=0.1,
                iterations=2,
                seed=5,
            )
            after = gs.parse_command("g.region", flags="g")
            self.assertEqual(before, after)
            rasters = [
                line.strip()
                for line in gs.read_command(
                    "g.list", type="raster", quiet=True
                ).splitlines()
            ]
            self.assertFalse(
                [r for r in rasters if r.startswith("tmp_")],
                "Temporary raster maps were left behind",
            )
        finally:
            gs.run_command("g.region", n=100, s=0, e=100, w=0, res=1)

    def test_07_report_metadata(self):
        """T9: JSON report contains required provenance metadata."""
        report = self.run_ok(
            "slu_t_report",
            elevation="slu_plane",
            sigma_z=0.3,
            iterations=4,
            seed=11,
        )
        self.assertEqual(report["module"], "r.slope.uncertainty")
        self.assertEqual(report["inputs"]["sigma_z"], 0.3)
        self.assertEqual(report["inputs"]["iterations"], 4)
        self.assertEqual(report["inputs"]["seed"], 11)
        self.assertFalse(report["inputs"]["seed_generated"])
        self.assertTrue(report["grass_version"])
        self.assertNotIn(report["crs"]["proj"].lower(), ("ll", "xy", ""))
        self.assertIn("sensitivity", report["assumptions"]["disclaimer"].lower())
        self.assertEqual(report["summary"]["valid_cells"], 10000)
        self.assertIn("not a DEM accuracy", report["assumptions"]["disclaimer"])
        datetime.fromisoformat(report["timestamp_utc"])
        self.assertTrue(os.path.isfile(report["outputs"]["report"]))

    def test_08_generated_seed_is_recorded(self):
        """Omitting seed still produces a reproducible, recorded seed."""
        report = self.run_ok(
            "slu_t_autoseed",
            elevation="slu_plane",
            sigma_z=0.2,
            iterations=2,
        )
        self.assertTrue(report["inputs"]["seed_generated"])
        self.assertIsInstance(report["inputs"]["seed"], int)
        self.assertGreaterEqual(report["inputs"]["seed"], 0)

    def test_09_invalid_inputs_rejected(self):
        """T8: illegal parameters and output collisions fail without side effects."""
        for kwargs in (
            {"elevation": "slu_plane", "sigma_z": -1.0, "iterations": 2, "seed": 1},
            {"elevation": "slu_plane", "sigma_z": 0.5, "iterations": 1, "seed": 1},
            {
                "elevation": "slu_nonexistent",
                "sigma_z": 0.5,
                "iterations": 2,
                "seed": 1,
            },
        ):
            rc, _, _ = run_module("slu_t_bad", **kwargs)
            self.assertNotEqual(rc, 0, "Expected failure for {}".format(kwargs))
            self.assertFalse(gs.find_file("slu_t_bad_mean", element="cell")["file"])

        # Output collision without --overwrite
        self.run_ok(
            "slu_t_collision",
            elevation="slu_plane",
            sigma_z=0.0,
            iterations=2,
            seed=1,
        )
        rc, _, err = run_module(
            "slu_t_collision",
            elevation="slu_plane",
            sigma_z=0.0,
            iterations=2,
            seed=1,
        )
        self.assertNotEqual(rc, 0)
        self.assertIn("already exists", err)


if __name__ == "__main__":
    unittest.main()
