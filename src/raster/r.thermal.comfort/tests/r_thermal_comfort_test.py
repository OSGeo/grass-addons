#!/usr/bin/env python3
"""Tests for the r.thermal.comfort addon."""

import importlib.util
import os
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE_FILE = os.path.join(ROOT, "r.thermal.comfort.py")
EXAMPLE_DIR = os.path.join(ROOT, "examples")

spec = importlib.util.spec_from_file_location("r_thermal_comfort", MODULE_FILE)
rtc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rtc)


class TestNumericalCore(unittest.TestCase):
    """Numerical core tests that do not require a GRASS session."""

    def test_utci_known_reference_values(self):
        # Values from the official UTCI approximation (Bröde et al. 2012),
        # cross-checked against pythermalcomfort.models.utci.
        cases = (
            (25.0, 25.0, 1.0, 50.0, 24.6121),
            (30.0, 30.0, 0.5, 50.0, 30.4094),
            (32.5, 55.0, 1.5, 60.0, 39.4427),
            (-10.0, -10.0, 2.0, 50.0, -15.8879),
        )
        for ta, mrt, v, rh, expected in cases:
            with self.subTest(ta=ta, mrt=mrt, v=v, rh=rh):
                self.assertAlmostEqual(rtc.utci(ta, mrt, v, rh), expected, places=3)

    def test_utci_matches_pythermalcomfort(self):
        try:
            from pythermalcomfort.models import utci as ref_utci
        except ImportError:
            self.skipTest("pythermalcomfort is not installed")
        tas = np.array([-20.0, -10.0, 0.0, 10.0, 20.0, 25.0, 30.0, 32.5, 35.0, 40.0])
        dts = np.array([-20.0, -10.0, 0.0, 5.0, 10.0, 20.0, 30.0, 40.0, 50.0])
        ws = np.array([0.5, 1.0, 1.5, 3.0, 8.0, 15.0])
        rhs = np.array([20.0, 50.0, 60.0, 80.0, 95.0])
        ta, dt, v, rh = np.meshgrid(tas, dts, ws, rhs, indexing="ij")
        mrt = ta + dt
        mine = rtc.utci(ta.ravel(), mrt.ravel(), v.ravel(), rh.ravel())
        ref = np.asarray(
            ref_utci(
                tdb=ta.ravel(),
                tr=mrt.ravel(),
                v=v.ravel(),
                rh=rh.ravel(),
                limit_inputs=False,
                round_output=False,
            ).utci,
            dtype=float,
        )
        self.assertTrue(np.allclose(mine, ref, rtol=0.0, atol=1e-6))

    def test_wind_speed_clamping(self):
        self.assertEqual(
            rtc.utci(25.0, 25.0, 0.0, 50.0), rtc.utci(25.0, 25.0, 0.5, 50.0)
        )

    def test_stress_classes(self):
        values = np.array(
            [-45.0, -30.0, -20.0, -5.0, 5.0, 20.0, 29.0, 35.0, 42.0, 50.0]
        )
        expected = np.arange(1, 11, dtype=np.int32)
        np.testing.assert_array_equal(rtc.utci_stress_class(values), expected)
        self.assertEqual(rtc.utci_stress_class(26.0), 7)
        self.assertEqual(rtc.utci_stress_class(9.0), 6)

    def test_applicability_domain(self):
        self.assertTrue(bool(rtc.utci_domain_mask(32.5, 55.0, 1.5, 60.0)))
        self.assertFalse(bool(rtc.utci_domain_mask(60.0, 60.0, 1.5, 60.0)))
        self.assertFalse(bool(rtc.utci_domain_mask(32.5, 55.0, 25.0, 60.0)))
        self.assertFalse(bool(rtc.utci_domain_mask(32.5, 55.0, 1.5, 2.0)))

    def test_mrt_sunlit_vs_shaded(self):
        ta, rh, v = 32.5, 60.0, 1.5
        sunlit = rtc.compute_mrt(ta, rh, v, 1.0, 700.0, 100.0, 80.0, 0.2)
        shaded = rtc.compute_mrt(ta, rh, v, 0.3, 0.0, 60.0, 30.0, 0.2)
        self.assertGreater(sunlit, ta + 15.0)
        self.assertLess(shaded, sunlit)
        self.assertGreater(rtc.utci(ta, sunlit, v, rh), rtc.utci(ta, shaded, v, rh))
        self.assertTrue(np.isfinite(sunlit) and np.isfinite(shaded))

    def test_surface_temperature_and_sky(self):
        t_sky = rtc.effective_sky_temperature(32.5, 60.0)
        t_surf = rtc.estimate_surface_temperature(32.5, 60.0, 1.5, 0.2, 800.0)
        self.assertLess(t_sky, 32.5)
        self.assertGreater(t_surf, 32.5)
        # Absorbed short-wave is (1 - albedo) * global_rad: brighter surfaces
        # stay cooler than dark ones under identical irradiance.
        dark = rtc.estimate_surface_temperature(30.0, 60.0, 1.5, 0.05, 750.0)
        bright = rtc.estimate_surface_temperature(30.0, 60.0, 1.5, 0.60, 750.0)
        self.assertGreater(dark, bright)
        # Reference case from the OSGeo/grass-addons review (albedo 0.2).
        # h_conv = 11.4, h_rad ~ 6.0, absorbed = 600 W/m2 -> ~64.5 deg C.
        self.assertAlmostEqual(
            rtc.estimate_surface_temperature(30.0, 60.0, 1.5, 0.2, 750.0),
            64.5,
            delta=1.0,
        )

    def test_mrt_six_directional_view_factors(self):
        # Six-directional angle factors: 0.22 lateral, 0.06 up/down.
        self.assertAlmostEqual(4.0 * rtc.SIX_DIR_LATERAL_WEIGHT, 0.88)
        self.assertAlmostEqual(2.0 * rtc.SIX_DIR_VERTICAL_WEIGHT, 0.12)
        self.assertAlmostEqual(rtc.DIRECT_PROJECTION, 0.28)
        # In deep shade SVF -> 0, MRT should approach the obstacle/air
        # temperature rather than exceed it by tens of degrees.
        ta, rh, v = 32.5, 60.0, 1.5
        shaded = rtc.compute_mrt(ta, rh, v, 0.0, 0.0, 60.0, 30.0, 0.2, lst=ta)
        self.assertLess(abs(shaded - ta), 5.0)

    def test_parsers(self):
        self.assertEqual(rtc.parse_date("2026-07-15"), 196)
        self.assertEqual(rtc.parse_time("14:00"), 14.0)
        self.assertEqual(rtc.parse_time("14.5"), 14.5)
        self.assertEqual(
            rtc.parse_albedo_table("1=0.15,2=0.12,3=0.25,4=0.18,5=0.06"),
            {1: 0.15, 2: 0.12, 3: 0.25, 4: 0.18, 5: 0.06},
        )
        self.assertEqual(rtc.parse_albedo_table("1-3=0.2"), {1: 0.2, 2: 0.2, 3: 0.2})
        with self.assertRaises(ValueError):
            rtc.parse_albedo_table("1=1.5")
        with self.assertRaises(ValueError):
            rtc.parse_date("2026/07/15")
        with self.assertRaises(ValueError):
            rtc.parse_time("25:00")

    def test_color_rules(self):
        rules = rtc.stress_color_rules()
        self.assertEqual(len(rules.strip().splitlines()), 10)
        class_rules = rtc.class_color_rules()
        self.assertEqual(len(class_rules.strip().splitlines()), 19)

    def test_r_sun_albedo_and_terrain_wiring(self):
        """r.sun always receives the albedo used by the surface energy balance."""
        import types
        from unittest import mock

        calls = []
        counter = [0]

        def tempname(length=8):
            del length
            counter[0] += 1
            return "tmp_albedo_%d" % counter[0]

        fake_gs = types.SimpleNamespace(
            tempname=tempname,
            run_command=lambda cmd, **kwargs: calls.append((cmd, kwargs)),
        )
        with mock.patch.object(rtc, "gs", fake_gs):
            with mock.patch.object(rtc, "read_raster", return_value=np.zeros((2, 2))):
                rtc.compute_radiation("dsm", 196, 14.0, None, 0.35, 3.0, None, 0)
                sun = [kw for cmd, kw in calls if cmd == "r.sun"][0]
                slope = [kw for cmd, kw in calls if cmd == "r.slope.aspect"][0]
                self.assertEqual(slope["format"], "degrees")
                self.assertIn("slope", sun)
                self.assertIn("aspect", sun)
                self.assertAlmostEqual(sun["albedo_value"], 0.35)
                self.assertNotIn("albedo", sun)

                calls[:] = []
                counter[0] = 0
                rtc.compute_radiation("dsm", 196, 14.0, "alb_map", 0.35, 3.0, 1.0, 4)
                sun = [kw for cmd, kw in calls if cmd == "r.sun"][0]
                self.assertEqual(sun["albedo"], "alb_map")
                self.assertNotIn("albedo_value", sun)
                self.assertEqual(sun["civil_time"], 1.0)
                self.assertEqual(sun["nprocs"], 4)
                self.assertEqual(sun["time"], 14.0)
        rtc._TMP_MAPS[:] = []


class TestGrassChainMock(unittest.TestCase):
    """Simulate the GRASS module chain to verify parameter wiring and outputs.

    This complements the real GRASS integration test below and catches
    argument and array-flow errors on machines without GRASS installed.
    """

    def test_full_chain_with_scenario(self):
        import re
        import sys
        import types
        from unittest import mock

        ncols = nrows = 60
        res = 2.0
        rasters = {}
        calls = []

        # Build a small synthetic city DSM from the bundled example data
        dsm_rows = []
        lc_rows = []
        tree_rows = []
        with open(os.path.join(EXAMPLE_DIR, "sample_dsm.asc"), encoding="ascii") as fh:
            for line in fh.read().splitlines()[6:]:
                dsm_rows.append([float(v) for v in line.split()])
        with open(
            os.path.join(EXAMPLE_DIR, "sample_landcover.asc"), encoding="ascii"
        ) as fh:
            for line in fh.read().splitlines()[6:]:
                lc_rows.append([int(v) for v in line.split()])
        with open(
            os.path.join(EXAMPLE_DIR, "sample_trees.asc"), encoding="ascii"
        ) as fh:
            for line in fh.read().splitlines()[6:]:
                tree_rows.append([int(v) for v in line.split()])
        rasters["city_dsm"] = np.asarray(dsm_rows, dtype=float)
        rasters["lc"] = np.asarray(lc_rows, dtype=float)
        rasters["new_trees"] = np.asarray(tree_rows, dtype=float)

        class FakeArray(np.ndarray):
            def __new__(cls, mapname=None, dtype=None, **kwargs):
                del dtype, kwargs
                data = (
                    np.zeros((nrows, ncols), dtype=float)
                    if mapname is None
                    else rasters[mapname].copy()
                )
                return data.view(cls)

            def write(self, mapname, overwrite=None):
                rasters[mapname] = np.array(self, dtype=float).copy()
                return 0

        region_info = {
            "n": nrows * res,
            "s": 0.0,
            "e": ncols * res,
            "w": 0.0,
            "north": nrows * res,
            "south": 0.0,
            "east": ncols * res,
            "west": 0.0,
            "rows": nrows,
            "cols": ncols,
            "nsres": res,
            "ewres": res,
        }

        def fake_parse_command(cmd, flags=None, map=None, **kwargs):
            calls.append((cmd, flags))
            if cmd == "g.proj":
                return {"units": "meters", "proj": "xy"}
            if cmd == "g.region":
                return region_info
            if cmd == "r.info":
                return region_info
            raise AssertionError(f"Unexpected parse_command: {cmd}")

        def fake_run_command(cmd, **kwargs):
            calls.append((cmd, kwargs))
            if cmd in ("g.region", "g.remove"):
                return
            if cmd == "r.horizon":
                step = kwargs["step"]
                base = kwargs["output"]
                for angle in range(0, 360, step):
                    rasters["%s_%03d" % (base, angle)] = np.full((nrows, ncols), 10.0)
                return
            if cmd == "r.slope.aspect":
                rasters[kwargs["slope"]] = np.zeros((nrows, ncols), dtype=float)
                rasters[kwargs["aspect"]] = np.full((nrows, ncols), 270.0)
                return
            if cmd == "r.sun":
                elevation = rasters[kwargs["elevation"]]
                beam = np.where(elevation <= 0.1, 700.0, 0.0)
                # Approximate a southern sun casting shadows 1-3 cells to the north
                for shift in (1, 2, 3):
                    beam[shift:, :] = np.where(
                        elevation[:-shift, :] > 0.1, 0.0, beam[shift:, :]
                    )
                rasters[kwargs["beam_rad"]] = beam
                rasters[kwargs["diff_rad"]] = np.full((nrows, ncols), 100.0)
                rasters[kwargs["refl_rad"]] = np.full((nrows, ncols), 80.0)
                return
            if cmd == "r.mapcalc":
                expr = kwargs["expression"]
                name = expr.split("=", 1)[0].strip()
                match = re.search(r"null\(\), ([A-Za-z0-9_@.]+)\)", expr)
                self.assertIsNotNone(match, expr)
                tmp = match.group(1)
                data = rasters[tmp].copy()
                data[~np.isfinite(rasters["city_dsm"])] = np.nan
                if "int(" in expr:
                    data = np.round(data)
                rasters[name] = data
                return
            raise AssertionError(f"Unexpected run_command: {cmd}")

        def fake_write_command(cmd, **kwargs):
            calls.append((cmd, kwargs))
            self.assertEqual(cmd, "r.colors")
            self.assertEqual(kwargs["rules"], "-")
            self.assertGreater(len(kwargs["stdin"].strip().splitlines()), 0)

        counter = [0]

        def fake_tempname(length=8):
            counter[0] += 1
            return "tmp_mock_%d" % counter[0]

        fake_gs = types.ModuleType("grass.script")
        fake_array = types.ModuleType("grass.script.array")
        fake_grass = types.ModuleType("grass")
        fake_array.array = FakeArray
        fake_gs.array = fake_array
        fake_gs.parser = lambda: (
            {
                "dsm": "city_dsm",
                "landcover": "lc",
                "lst": "",
                "temperature": "32.5",
                "temperature_map": "",
                "relative_humidity": "60",
                "relative_humidity_map": "",
                "wind_speed": "1.5",
                "wind_speed_map": "",
                "date": "2026-07-15",
                "time": "14:00",
                "output": "utci_1400",
                "mrt_output": "mrt_1400",
                "stress_output": "stress_1400",
                "svf_output": "svf",
                "scenario_trees": "new_trees",
                "tree_height": "7.0",
                "tree_albedo": "0.18",
                "tree_lst_reduction": "0.4",
                "delta_output": "dutci_trees",
                "shade_output": "shade_trees",
                "scenario_utci_output": "utci_trees",
                "albedo_table": "1=0.15,2=0.12,3=0.25,4=0.18,5=0.06",
                "default_albedo": "0.20",
                "obstacle_factor": "0.50",
                "horizon_step": "15",
                "svf_method": "horizon",
                "ndir": "16",
                "maxdistance": "",
                "bufferzone": "",
                "linke_value": "3.0",
                "civil_time": "",
                "nprocs": "0",
            },
            {},
        )
        fake_gs.overwrite = lambda: True
        fake_gs.tempname = fake_tempname
        fake_gs.parse_command = fake_parse_command
        fake_gs.find_file = lambda name: {"file": "mock" if name in rasters else ""}
        fake_gs.read_command = lambda cmd, flags=None, **kwargs: (
            "-PROJ_UNITS\nunits : meters\n" if cmd == "g.proj" else ""
        )
        fake_gs.run_command = fake_run_command
        fake_gs.write_command = fake_write_command
        fake_gs.message = lambda *args, **kwargs: None
        fake_gs.warning = lambda *args, **kwargs: None
        fake_gs.fatal = lambda msg: (_ for _ in ()).throw(RuntimeError(msg))
        fake_grass.script = fake_gs

        mock_spec = importlib.util.spec_from_file_location(
            "r_thermal_comfort_mock", MODULE_FILE
        )
        module = importlib.util.module_from_spec(mock_spec)
        with mock.patch.dict(
            sys.modules,
            {
                "grass": fake_grass,
                "grass.script": fake_gs,
                "grass.script.array": fake_array,
            },
        ):
            mock_spec.loader.exec_module(module)
            module._TMP_MAPS[:] = []
            module.main()

        for name in (
            "utci_1400",
            "mrt_1400",
            "stress_1400",
            "svf",
            "dutci_trees",
            "shade_trees",
            "utci_trees",
        ):
            self.assertIn(name, rasters)
        self.assertGreater(float(np.nanmax(rasters["dutci_trees"])), 0.5)
        self.assertGreaterEqual(float(np.nanmin(rasters["stress_1400"])), 1.0)
        self.assertLessEqual(float(np.nanmax(rasters["stress_1400"])), 10.0)
        self.assertLessEqual(float(np.nanmax(rasters["svf"])), 1.0)
        self.assertEqual(sum(1 for cmd, _ in calls if cmd == "r.sun"), 2)
        self.assertEqual(sum(1 for cmd, _ in calls if cmd == "r.horizon"), 2)
        self.assertEqual(sum(1 for cmd, _ in calls if cmd == "r.slope.aspect"), 2)
        self.assertEqual(sum(1 for cmd, _ in calls if cmd == "r.colors"), 3)
        sun_calls = [kw for cmd, kw in calls if cmd == "r.sun"]
        self.assertEqual(len(sun_calls), 2)
        for kw in sun_calls:
            self.assertIn("albedo", kw)
            self.assertNotIn("albedo_value", kw)
            self.assertIn("slope", kw)
            self.assertIn("aspect", kw)
        for cmd, kw in calls:
            if cmd == "r.slope.aspect":
                self.assertEqual(kw["format"], "degrees")


def _stats(tools, name):
    """Return r.univar -g key/value statistics for a raster."""
    output = tools.r_univar(map=name, flags="g").text
    stats = dict(
        line.strip().split("=", 1) for line in output.splitlines() if "=" in line
    )
    # GRASS versions differ between min/max and minimum/maximum in -g output.
    for short, long in (("min", "minimum"), ("max", "maximum")):
        if short in stats and long not in stats:
            stats[long] = stats[short]
    return stats


def _assert_raster_exists(session, name):
    """Check that a raster map was created in the active GRASS session."""
    import grass.script as gs

    assert gs.find_file(name, element="cell", env=session.env)["file"], name


def test_baseline_and_scenario(comfort_session):
    """Run the complete baseline and tree-canopy scenario chain in GRASS."""
    from grass.tools import Tools

    with Tools(session=comfort_session) as tools:
        tools.r_thermal_comfort(
            dsm="city_dsm",
            landcover="lc",
            temperature=32.5,
            relative_humidity=60,
            wind_speed=1.5,
            date="2026-07-15",
            time="14:00",
            output="utci_1400",
            mrt_output="mrt_1400",
            stress_output="stress_1400",
            svf_output="svf",
            scenario_trees="new_trees",
            tree_height=7.0,
            delta_output="dutci_trees",
            shade_output="shade_trees",
            scenario_utci_output="utci_trees",
        )
        for name in (
            "utci_1400",
            "mrt_1400",
            "stress_1400",
            "svf",
            "dutci_trees",
            "shade_trees",
            "utci_trees",
        ):
            _assert_raster_exists(comfort_session, name)

        assert float(_stats(tools, "svf")["maximum"]) <= 1.0
        assert float(_stats(tools, "dutci_trees")["maximum"]) > 0.0
        stress = _stats(tools, "stress_1400")
        assert 1.0 <= float(stress["minimum"]) <= float(stress["maximum"]) <= 10.0
        shade = _stats(tools, "shade_trees")
        assert 0.0 <= float(shade["minimum"]) <= float(shade["maximum"]) <= 1.0


def test_no_landcover_albedo_value(comfort_session):
    """Without land cover, r.sun receives the scalar albedo_value."""
    from grass.tools import Tools

    with Tools(session=comfort_session) as tools:
        tools.r_thermal_comfort(
            dsm="city_dsm",
            temperature=32.5,
            relative_humidity=60,
            wind_speed=1.5,
            date="2026-07-15",
            time="14:00",
            output="utci_scalar_albedo",
            default_albedo="0.35",
        )
        _assert_raster_exists(comfort_session, "utci_scalar_albedo")
        stats = _stats(tools, "utci_scalar_albedo")
        assert -50.0 <= float(stats["minimum"]) <= float(stats["maximum"]) <= 70.0
