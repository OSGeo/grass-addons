#!/usr/bin/env python3
"""GRASS gunittest for r.hydro.streamprob (synthetic DEM, small ensemble)."""

import grass.script as gs
from grass.gunittest.case import TestCase
from grass.gunittest.main import test


class TestHydroStreamprob(TestCase):
    dem = "test_streamprob_dem"
    output = "test_streamprob_out"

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
        cls.runModule(
            "g.remove",
            type="raster",
            name="%s,%s" % (cls.dem, cls.output),
            flags="f",
            quiet=True,
        )
        cls.del_temp_region()

    def test_output_exists_and_range(self):
        self.assertModule(
            "r.hydro.streamprob",
            dem=self.dem,
            output=self.output,
            simulations=4,
            sigma=1.0,
            correlation_length=2,
            threshold=50,
            seed=7,
            overwrite=True,
        )
        self.assertRasterExists(self.output)
        stats = gs.parse_command("r.univar", map=self.output, flags="g")
        self.assertGreaterEqual(float(stats["min"]), 0.0)
        self.assertLessEqual(float(stats["max"]), 1.0)
        self.assertGreater(float(stats["max"]), 0.0, "probability map is all zero")

    def test_reproducible(self):
        self.assertModule(
            "r.hydro.streamprob",
            dem=self.dem,
            output=self.output,
            simulations=4,
            sigma=1.0,
            seed=7,
            overwrite=True,
        )
        first = gs.read_command("r.univar", map=self.output, flags="g", quiet=True)
        self.assertModule(
            "r.hydro.streamprob",
            dem=self.dem,
            output=self.output,
            simulations=4,
            sigma=1.0,
            seed=7,
            overwrite=True,
        )
        second = gs.read_command("r.univar", map=self.output, flags="g", quiet=True)
        self.assertEqual(first, second, "same seed must give identical output")


if __name__ == "__main__":
    test()
