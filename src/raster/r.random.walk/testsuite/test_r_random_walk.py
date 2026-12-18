#!/usr/bin/env python3

############################################################################
#
# NAME:      r_random_walk_test
#
# AUTHOR:    Corey T. White
#
# PURPOSE:   This is a test file for r.random.walk
#
# COPYRIGHT: (C) 2022 by Corey T. White and the GRASS Development Team
#
#            This program is free software under the GNU General Public
#            License (>=v2). Read the file COPYING that comes with GRASS
#            for details.
#
#############################################################################

# Dependencies
import shutil
import unittest

from importlib.machinery import SourceFileLoader
from importlib.util import spec_from_loader, module_from_spec

from grass.gunittest.case import TestCase
from grass.gunittest.main import test

try:
    import resource
except ImportError:
    # Not available on Windows.
    resource = None

spec = spec_from_loader(
    "random_walk_lib",
    SourceFileLoader("random_walk_lib", shutil.which("r.random.walk")),
)

random_walk_lib = module_from_spec(spec)
spec.loader.exec_module(random_walk_lib)


# Tests
class TestRandomWalk(TestCase):
    # Setup variables to be used for outputs
    random_walk = "test_random_walk"

    @classmethod
    def setUpClass(cls):
        """Ensures expected computational region"""
        # to not override mapset's region (which might be used by other tests)
        cls.use_temp_region()
        # cls.runModule or self.runModule is used for general module calls
        cls.runModule("g.region", raster="elevation")

    @classmethod
    def tearDownClass(cls):
        """Remove temporary region"""
        cls.del_temp_region()

    @classmethod
    def tearDown(self):
        """
        Remove the outputs created from the centroids module
        This is executed after each test run.
        """
        self.runModule("g.remove", flags="f", type="raster", name=self.random_walk)

    def test_random_walk_no_overlap_4_dir_output(self):
        """Test that r.random.walk runs when specifying no overlaps"""
        # assertModule is used to call module which we test
        # we expect module to finish successfully
        self.assertModule(
            "r.random.walk", output=self.random_walk, steps=1000, seed=0, flags="sa"
        )

    def test_random_walk_with_overlap_4_dir_output(self):
        """Test that r.random.walk runs with overlaps are expected output"""
        # assertModule is used to call module which we test
        # we expect module to finish successfully
        self.assertModule(
            "r.random.walk", output=self.random_walk, steps=1000, seed=0, flags="s"
        )

    def test_random_walk_with_overlap_8_dir_output(self):
        """Test that random.walk are expected output"""
        # assertModule is used to call module which we test
        # we expect module to finish successfully
        self.assertModule(
            "r.random.walk",
            output=self.random_walk,
            steps=1000,
            directions="8",
            seed=0,
            flags="s",
        )

    def test_random_walk_with_overlap_8_dir_parallel_output(self):
        """Test that random.walk are expected output"""
        # assertModule is used to call module which we test
        # we expect module to finish successfully
        self.assertModule(
            "r.random.walk",
            output=self.random_walk,
            steps=1000,
            directions="8",
            seed=0,
            nprocs=2,
            nwalkers=4,
            flags="s",
            overwrite=True,
        )

    def test_random_walk_with_overlap_8_dir_parallel_path_sampling_output(self):
        """Test that random.walk are expected output"""
        # assertModule is used to call module which we test
        # we expect module to finish successfully
        self.assertModule(
            "r.random.walk",
            output=self.random_walk,
            steps=1000,
            directions="8",
            seed=0,
            nprocs=2,
            nwalkers=4,
            flags="st",
        )

    def test_random_walk_nprocs_zero(self):
        """Test that nprocs=0 resolves to all cores instead of failing"""
        self.assertModule(
            "r.random.walk",
            output=self.random_walk,
            steps=1000,
            seed=0,
            nprocs=0,
        )

    def test_random_walk_nprocs_negative(self):
        """Test that a negative nprocs resolves to cpu_count + nprocs"""
        self.assertModule(
            "r.random.walk",
            output=self.random_walk,
            steps=1000,
            seed=0,
            nprocs=-1,
        )

    @unittest.skipIf(resource is None, "Open file limit cannot be changed")
    def test_random_walk_low_open_file_limit(self):
        """Test that walks are averaged when they exceed the open file limit"""
        limits = resource.getrlimit(resource.RLIMIT_NOFILE)
        # The tool inherits the limit from this process.
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, limits[1]))
        try:
            self.assertModule(
                "r.random.walk",
                output=self.random_walk,
                steps=100,
                seed=0,
                nprocs=2,
                nwalkers=40,
            )
        finally:
            resource.setrlimit(resource.RLIMIT_NOFILE, limits)
        self.assertRasterExists(self.random_walk)

    def test_series_settings_no_limit(self):
        """Test that the requested threads are used without a limit"""
        settings = random_walk_lib.series_settings(100, 8, None)
        self.assertEqual(settings, (8, ""))

    def test_series_settings_lowers_threads(self):
        """Test that threads are lowered to fit the open file limit"""
        settings = random_walk_lib.series_settings(100, 8, 1024)
        self.assertEqual(settings, (4, ""))

    def test_series_settings_does_not_keep_files_open(self):
        """Test that files are not kept open when one thread does not fit"""
        settings = random_walk_lib.series_settings(100, 8, 128)
        self.assertEqual(settings, (8, "z"))

    def test_take_step_dir_4(self):
        """
        Tests 4 directional step
        """
        step = random_walk_lib.take_step([0, 0], 4, black_list=[])
        self.assertTrue(
            step["position"] == [0, 0]  # Stay in place
            or step["position"] == [1, 0]  # North
            or step["position"] == [0, 1]  # East
            or step["position"] == [-1, 0]  # South
            or step["position"] == [0, -1],  # West
            f"Step outside of 4 directional bounds, {step}",
        )

    def test_take_step_dir_8(self):
        """
        Tests 8 directional step
        """
        step = random_walk_lib.take_step([0, 0], 8)
        self.assertTrue(
            step["position"] == [0, 0]
            or step["position"] == [1, 0]  # N
            or step["position"] == [0, 1]  # E
            or step["position"] == [-1, 0]  # S
            or step["position"] == [0, -1]  # W
            or step["position"] == [1, 1]  # NE
            or step["position"] == [-1, 1]  # SE
            or step["position"] == [-1, -1]  # SW
            or step["position"] == [1, -1],  # NW
            f"Step outside of 8 directional bounds, {step}",
        )

    def test_take_step_dir_4_blacklist(self):
        """
        Tests 4 directional step blacklist
        """
        step = random_walk_lib.take_step([0, 0], 4, black_list=[0, 1, 2])
        self.assertTrue(
            step["direction"] != 0  # Stay still
            and step["direction"] != 1  # North
            and step["direction"] != 2,  # East
            f"Used step from blacklist or outside of 4 directional bounds, {step}",
        )

    def test_walker_is_not_stuck(self):
        """
        Test if walker is stuck and should return False the walker is not stuck
        """
        tested_directions = [0, 1, 2]
        output = random_walk_lib.walker_is_stuck(tested_directions, 4)
        self.assertFalse(output)

    def test_walker_is_stuck(self):
        """
        Test if walker is stuck and should return True the walker is stuck
        """
        tested_directions = [0, 1, 2, 3]
        output = random_walk_lib.walker_is_stuck(tested_directions, 4)
        self.assertTrue(output)


if __name__ == "__main__":
    test()
