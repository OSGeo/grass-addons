#!/usr/bin/env python3
"""GRASS gunittest for r.hydro.reliability (synthetic DEM, small ensemble)."""

import json
import os

import grass.script as gs
from grass.gunittest.case import TestCase
from grass.gunittest.main import test


class TestHydroReliability(TestCase):
    dem = "test_hydro_dem"
    prefix = "test_hydro_rel"

    @classmethod
    def setUpClass(cls):
        cls.use_temp_region()
        cls.runModule("g.region", n=60, s=0, e=60, w=0, res=1)
        # V-shaped valley along x=30 with a longitudinal slope
        cls.runModule(
            "r.mapcalc",
            expression="%s = abs(col() - 30) * 2 + (60 - row()) * 0.4" % cls.dem,
            overwrite=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls.del_temp_region()
        rasters = [cls.dem] + [
            cls.prefix + s
            for s in (
                "_p",
                "_H",
                "_core",
                "_corridor",
                "_ghost",
                "_strahler",
                "_core_thin",
                "_core_null",
                "_corridor_null",
                "_dist_core",
                "_swing_raw",
                "_swing_nbr",
            )
        ]
        vectors = [cls.prefix + "_streams", cls.prefix + "_corridor_vect"]
        cls.runModule("g.remove", type="raster", name=rasters, flags="f", quiet=True)
        cls.runModule("g.remove", type="vector", name=vectors, flags="f", quiet=True)

    def test_outputs_exist(self):
        self.assertModule(
            "r.hydro.reliability",
            dem=self.dem,
            prefix=self.prefix,
            simulations=4,
            sigma=1.0,
            correlation_length=2,
            threshold=50,
            threshold_uncertainty=0.2,
            threshold_steps=8,
            seed=7,
            overwrite=True,
        )
        for suffix in ("_p", "_H", "_core", "_corridor", "_ghost", "_strahler"):
            self.assertRasterExists(self.prefix + suffix)
        self.assertVectorExists(self.prefix + "_streams")
        self.assertVectorExists(self.prefix + "_corridor_vect")

    def test_probability_range(self):
        stats = gs.parse_command("r.univar", map=self.prefix + "_p", flags="g")
        self.assertGreaterEqual(float(stats["min"]), 0.0)
        self.assertLessEqual(float(stats["max"]), 1.0)
        self.assertGreater(float(stats["max"]), 0.0, "probability map is all zero")

    def test_report_contains_stability_window(self):
        path = os.path.join(os.getcwd(), self.prefix + "_report.json")
        self.assertTrue(os.path.isfile(path), "JSON report missing")
        with open(path, encoding="utf-8") as fp:
            report = json.load(fp)
        self.assertEqual(report["module"], "r.hydro.reliability")
        self.assertIn("threshold_stability", report)
        self.assertIn("threshold_min", report["threshold_stability"])
        self.assertIn("threshold_max", report["threshold_stability"])
        self.assertEqual(report["reproducibility"]["seed"], 7)
        self.assertEqual(report["parameters"]["simulations"], 4)
        self.assertGreaterEqual(len(report["threshold_stability"]["curve"]), 8)

    def test_vector_attributes_consistent(self):
        """Core segments must stay in the p >= p_core region and carry an order."""
        out = gs.read_command(
            "v.db.select",
            map=self.prefix + "_streams",
            columns="p_mean,p_min,strahler",
            format="csv",
            quiet=True,
        ).strip()
        rows = [r for r in out.splitlines()[1:] if r.strip()]
        self.assertTrue(rows, "no stream segments in attribute table")
        for row in rows:
            p_mean, p_min, strahler = [float(v) for v in row.split(",")]
            self.assertGreaterEqual(p_mean, 0.94, "core segment p_mean below p_core")
            self.assertGreaterEqual(p_min, 0.94, "core segment p_min below p_core")
            self.assertGreaterEqual(
                strahler, 1.0, "core segment without Strahler order"
            )

    def test_stability_window_not_in_tail(self):
        path = os.path.join(os.getcwd(), self.prefix + "_report.json")
        with open(path, encoding="utf-8") as fp:
            report = json.load(fp)
        win = report["threshold_stability"]
        dmax = max(pt["density"] for pt in win["curve"])
        self.assertGreaterEqual(
            win["density_min"],
            0.29 * dmax,
            "stability window falls into the near-empty tail",
        )


if __name__ == "__main__":
    test()
