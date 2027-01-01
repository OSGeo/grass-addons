"""Tests for the flood extent produced by r.hazard.flood."""

import os

import pytest

import grass.script as gs
from grass.tools import Tools


@pytest.mark.parametrize(
    ("elevation", "expected_cells"),
    [
        ("100 * col()", 0),
        ("100 * min(col(), 12)", 17 * 28),
        ("100 * min(col(), 26)", 0),
    ],
)
def test_flood_extent(tmp_path, elevation, expected_cells):
    """Keep only above-threshold patches of at least one square kilometer."""
    project = tmp_path / "project"
    gs.create_project(project, epsg="32617")
    with gs.setup.init(project, env=os.environ.copy()) as session:
        with Tools(session=session) as tools:
            tools.g_region(n=3000, s=0, w=500000, e=503000, res=100)
            tools.r_mapcalc(expression=f"dem = {elevation}")
            tools.r_hazard_flood(map="dem", flood="flood", mti="mti")

            # Slope calculation leaves a one-cell border. The flat patches
            # span 17 or 3 interior columns, and 100 cells make up one km².
            assert tools.r_univar(map="mti", format="json")["n"] == 28 * 28
            assert tools.r_univar(map="flood", format="json")["n"] == expected_cells
