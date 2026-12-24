"""Shared fixtures for v.cartogram.continuous tests."""

import io
import os

import pytest
import grass.script as gs
from grass.tools import Tools

FOUR_AREAS_ASCII = """ORGANIZATION: GRASS Development Team
MAP NAME:     four_areas
VERTI:
B  5
 0 0
 2 0
 2 2
 0 2
 0 0
C  1 1
 1 1
 1 1
B  5
 2 0
 4 0
 4 2
 2 2
 2 0
C  1 1
 3 1
 1 2
B  5
 0 2
 2 2
 2 4
 0 4
 0 2
C  1 1
 1 3
 1 3
B  5
 2 2
 4 2
 4 4
 2 4
 2 2
C  1 1
 3 3
 1 4
"""


@pytest.fixture
def four_areas_session(tmp_path):
    """Active XY session containing four adjacent polygons with POP values 1-4."""
    project = tmp_path / "xy_test"
    gs.create_project(project)
    with gs.setup.init(project, env=os.environ.copy()) as session:
        with Tools(session=session) as tools:
            tools.g_region(n=4, s=0, e=4, w=0, res=0.1)
            tools.v_in_ascii(
                input=io.StringIO(FOUR_AREAS_ASCII),
                format="standard",
                output="four_areas",
            )
            tools.v_db_addtable(map="four_areas", columns="POP INTEGER", key="cat")
            for cat, pop in [(1, 1), (2, 2), (3, 3), (4, 4)]:
                tools.v_db_update(
                    map="four_areas",
                    column="POP",
                    value=pop,
                    where="cat=%d" % cat,
                )
            yield session
