"""Tests for the v.mgwr GRASS GIS add-on.

Run inside a GRASS GIS session with the module installed:

    grass --tmp-project XY --exec python testsuite/test_v_mgwr.py
"""

import unittest

import grass.script as gs
from grass.gunittest.case import TestCase
from grass.gunittest.gmodules import SimpleModule
from grass.gunittest.main import test


def mgwr_available():
    try:
        import mgwr  # noqa: F401
    except ImportError:
        return False
    return True


@unittest.skipUnless(mgwr_available(), "mgwr Python package is not available")
class TestVMgwr(TestCase):
    points = "test_v_mgwr_points"
    output = "test_v_mgwr_output"
    npoints = 80

    @classmethod
    def setUpClass(cls):
        cls.use_temp_region()
        cls.runModule("g.region", n=1000, s=0, e=1000, w=0, res=1)

        cls.runModule(
            "v.random",
            output=cls.points,
            npoints=cls.npoints,
            seed=42,
            overwrite=True,
        )
        cls.runModule(
            "v.db.addtable",
            map=cls.points,
            columns="y double precision, x1 double precision, x2 double precision",
        )
        cls.runModule(
            "db.execute",
            sql=(
                f"UPDATE {cls.points} SET "
                "x1 = (cat % 10), "
                "x2 = ((cat * 7) % 10), "
                "y = 0.5 * (cat % 10) - 0.3 * ((cat * 7) % 10) "
                "+ ((cat * 13) % 5)"
            ),
        )

    @classmethod
    def tearDownClass(cls):
        for name in (cls.points, cls.output):
            if gs.find_file(name, element="vector")["file"]:
                cls.runModule(
                    "g.remove", flags="f", type="vector", name=name, quiet=True
                )
        cls.del_temp_region()

    def test_output_is_copy_with_results(self):
        """The output is a copy of the input with yhat and residuals."""
        module = SimpleModule(
            "v.mgwr",
            flags="z",
            map=self.points,
            ycol="y",
            xcols="x1,x2",
            output=self.output,
        )
        self.assertModule(module)

        self.assertVectorExists(self.points)
        self.assertVectorExists(self.output)

        out_columns = gs.read_command("v.info", flags="c", map=self.output)
        self.assertIn("mgwr_yhat", out_columns)
        self.assertIn("mgwr_resid", out_columns)

        in_columns = gs.read_command("v.info", flags="c", map=self.points)
        self.assertNotIn("mgwr_yhat", in_columns)
        self.assertNotIn("mgwr_resid", in_columns)

        data = gs.read_command(
            "v.db.select",
            flags="c",
            map=self.output,
            columns="y,mgwr_yhat,mgwr_resid",
            separator="comma",
        )
        rows = [line for line in data.splitlines() if line.strip()]
        self.assertEqual(len(rows), self.npoints)

        for row in rows:
            y, yhat, resid = (float(value) for value in row.split(","))
            self.assertAlmostEqual(y, yhat + resid, places=6)


if __name__ == "__main__":
    test()
