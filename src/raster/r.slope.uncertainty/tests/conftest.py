"""Fixtures for the r.slope.uncertainty tests.

Tests bootstrap their own temporary GRASS project so that they can be run
directly with pytest without an existing GRASS session (as in CI):

    pytest --verbose tests
"""

import os
from types import SimpleNamespace

import pytest

import grass.script as gs


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    """A temporary projected GRASS project with synthetic DEMs."""
    project = tmp_path_factory.mktemp("r_slope_uncertainty") / "project"
    gs.create_project(project, epsg="32633")
    with gs.setup.init(project) as grass_session:
        # GRASS 8.4 SessionHandle has no .env attribute; 8.5+ exposes it.
        env = getattr(grass_session, "env", os.environ.copy())
        gs.run_command("g.region", n=100, s=0, e=100, w=0, res=1, env=env)
        gs.mapcalc("slu_plane = 0.1 * x() + 0.05 * y()", env=env)
        gs.mapcalc("slu_flat = 100.0", env=env)
        gs.mapcalc(
            "slu_hole = if(row() > 20 && row() < 80 && col() > 20 && col() < 80, "
            "null(), slu_plane)",
            env=env,
        )
        gs.run_command(
            "r.slope.aspect",
            elevation="slu_plane",
            slope="slu_det",
            format="degrees",
            precision="DCELL",
            flags="a",
            quiet=True,
            env=env,
        )
        yield SimpleNamespace(env=env)
