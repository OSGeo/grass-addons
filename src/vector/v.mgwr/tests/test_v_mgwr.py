"""Tests for v.mgwr"""

import os

import pytest

import grass.script as gs
from grass.tools import Tools

pytest.importorskip("mgwr")

NPOINTS = 80


@pytest.fixture
def session(tmp_path):
    """Session with random points which have the y, x1 and x2 columns"""
    project = tmp_path / "project"
    gs.create_project(project)
    with gs.setup.init(project, env=os.environ.copy()) as session:
        tools = Tools(session=session)
        tools.g_region(n=1000, s=0, e=1000, w=0, res=1)
        tools.v_random(output="points", npoints=NPOINTS, seed=42)
        tools.v_db_addtable(
            map="points",
            columns="y double precision, x1 double precision, x2 double precision",
        )
        tools.db_execute(
            sql=(
                "UPDATE points SET "
                "x1 = (cat % 10), "
                "x2 = ((cat * 7) % 10), "
                "y = 0.5 * (cat % 10) - 0.3 * ((cat * 7) % 10) "
                "+ ((cat * 13) % 5)"
            ),
        )
        yield session


def test_mgwr_results(session):
    tools = Tools(session=session)
    diagnostics = tools.v_mgwr(
        flags="z",
        input="points",
        dependent_column="y",
        independent_columns="x1,x2",
        output="output",
        nprocs=2,
        format="json",
    ).json
    assert diagnostics["model"] == "mgwr"
    assert len(diagnostics["bandwidths"]) == 3
    assert diagnostics["rss"] is not None

    output_columns = gs.vector_columns("output", env=session.env)
    assert {
        "mgwr_yhat",
        "mgwr_resid",
        "coef_intercept",
        "coef_se_intercept",
        "coef_t_intercept",
        "coef_x1",
        "coef_se_x1",
        "coef_t_x1",
        "coef_x2",
        "coef_se_x2",
        "coef_t_x2",
    }.issubset(output_columns)

    input_columns = gs.vector_columns("points", env=session.env)
    assert "mgwr_yhat" not in input_columns
    assert "coef_x1" not in input_columns

    rows = tools.v_db_select(
        map="output",
        columns="y,mgwr_yhat,mgwr_resid,coef_x1,coef_se_x1",
        format="json",
    )["records"]
    assert len(rows) == NPOINTS

    for row in rows:
        assert row["y"] == pytest.approx(row["mgwr_yhat"] + row["mgwr_resid"], abs=1e-6)
        assert row["coef_x1"] is not None
        assert row["coef_se_x1"] is not None
