# SPDX-FileCopyrightText: 2026 GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later

"""Fixtures for the v.percolate tests."""

import os
from types import SimpleNamespace

import pytest

import grass.script as gs
from grass.tools import Tools

# Two pairs of close points, far from each other
POINTS = """\
1|1|1|a
2|2|1|b
3|50|50|c
4|51|50|d
"""


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    """Project with a point map that has a cat and a name column"""
    tmp_path = tmp_path_factory.mktemp("v_percolate")
    project = tmp_path / "project"
    gs.create_project(project)
    with gs.setup.init(project, env=os.environ.copy()) as grass_session:
        with Tools(session=grass_session) as tools:
            ascii_file = tmp_path / "points.txt"
            ascii_file.write_text(POINTS)
            tools.v_in_ascii(
                input=str(ascii_file),
                output="points",
                separator="pipe",
                cat=1,
                x=2,
                y=3,
                columns="cat integer, x double precision, y double precision, "
                "name varchar(10)",
            )
            yield SimpleNamespace(tools=tools, tmp_path=tmp_path)
