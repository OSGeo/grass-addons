"""Fixtures for the v.stream.profiler tests."""

import os
from types import SimpleNamespace

import pytest

import grass.script as gs
from grass.experimental import TemporaryMapsetSession
from grass.tools import Tools

# Stream 1 flows into stream 2. They have a different number of points.
STREAMS = """\
L 3 1
 10 90
 20 80
 30 70
 1 1
L 4 1
 30 70
 40 60
 50 50
 60 40
 1 2
"""


@pytest.fixture(scope="module")
def module_session(tmp_path_factory):
    """Project with two connected streams and an elevation raster."""
    tmp_path = tmp_path_factory.mktemp("v_stream_profiler")
    project = tmp_path / "project"
    streams = tmp_path / "streams.txt"
    streams.write_text(STREAMS)
    gs.create_project(project)
    with gs.setup.init(project, env=os.environ.copy()) as session:
        with Tools(session=session) as tools:
            tools.g_region(n=100, s=0, e=100, w=0, res=1)
            tools.v_in_ascii(
                input=streams, output="streams", format="standard", flags="n"
            )
            tools.v_db_addtable(map="streams", columns="tostream integer")
            tools.v_db_update(map="streams", column="tostream", value=2, where="cat=1")
            tools.v_db_update(map="streams", column="tostream", value=0, where="cat=2")
            tools.r_mapcalc(expression="elevation = double(y())")
        yield session


@pytest.fixture
def profiler(module_session):
    """Isolated per-test mapset with the region of the test data."""
    with TemporaryMapsetSession(env=module_session.env) as session:
        with Tools(session=session) as tools:
            tools.g_region(raster="elevation")
            yield SimpleNamespace(tools=tools)
