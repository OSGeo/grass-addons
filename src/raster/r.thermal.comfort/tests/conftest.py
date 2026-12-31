"""Fixtures for the r.thermal.comfort tests."""

import os

import grass.script as gs
import pytest
from grass.tools import Tools

EXAMPLE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "examples")


@pytest.fixture(scope="module")
def comfort_session(tmp_path_factory):
    """Metric project with a synthetic urban block, land cover, and tree canopy."""
    project = tmp_path_factory.mktemp("r_thermal_comfort") / "project"
    gs.create_project(project, epsg="32633")
    with gs.setup.init(project, env=os.environ.copy()) as session:
        with Tools(session=session) as tools:
            tools.g_region(n=120, s=0, e=120, w=0, res=2)
            tools.r_in_ascii(
                input=os.path.join(EXAMPLE_DIR, "sample_dsm.asc"),
                output="city_dsm",
            )
            tools.r_in_ascii(
                input=os.path.join(EXAMPLE_DIR, "sample_landcover.asc"),
                output="lc",
            )
            tools.r_in_ascii(
                input=os.path.join(EXAMPLE_DIR, "sample_trees.asc"),
                output="new_trees",
            )
        yield session
