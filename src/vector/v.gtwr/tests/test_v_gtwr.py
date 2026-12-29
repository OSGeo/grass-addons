"""Tests for v.gtwr"""

import os

import grass.script as gs
import pytest
from grass.tools import Tools

NPOINTS = 60


@pytest.fixture
def session(tmp_path):
    """Session with random points and a time-varying attribute table."""
    project = tmp_path / "project"
    gs.create_project(project)
    with gs.setup.init(project, env=os.environ.copy()) as session:
        tools = Tools(session=session)
        tools.g_region(n=1000, s=0, e=1000, w=0, res=1)
        tools.v_random(output="points", npoints=NPOINTS, seed=42)
        tools.v_db_addtable(
            map="points",
            columns=(
                "y double precision, x1 double precision, "
                "x2 double precision, period integer"
            ),
        )
        tools.db_execute(
            sql=(
                "UPDATE points SET "
                "x1 = (cat % 10), "
                "x2 = ((cat * 7) % 10), "
                "period = (cat % 6), "
                "y = (1.0 + 0.5 * (cat % 6)) * (cat % 10) "
                "- 0.3 * ((cat * 7) % 10) + ((cat * 13) % 5)"
            )
        )
        yield session


def test_gtwr_fixed_bandwidth(session):
    tools = Tools(session=session)
    diagnostics = tools.v_gtwr(
        input="points",
        dependent_column="y",
        independent_columns="x1,x2",
        time_column="period",
        bandwidth=400.0,
        ratio=50.0,
        output="gtwr_fixed",
        format="json",
    ).json
    assert diagnostics["model"] == "gtwr"
    assert diagnostics["n"] == NPOINTS
    assert diagnostics["bandwidth"] == pytest.approx(400.0)
    assert diagnostics["ratio"] == pytest.approx(50.0)
    assert diagnostics["rss"] > 0
    assert diagnostics["tr_s"] > 0
    assert diagnostics["r2"] > 0.5

    output_columns = gs.vector_columns("gtwr_fixed", env=session.env)
    assert {
        "gtwr_yhat",
        "gtwr_resid",
        "gtwr_b_intercept",
        "gtwr_b_se_intercept",
        "gtwr_b_t_intercept",
        "gtwr_b_x1",
        "gtwr_b_se_x1",
        "gtwr_b_t_x1",
        "gtwr_b_x2",
        "gtwr_b_se_x2",
        "gtwr_b_t_x2",
    }.issubset(output_columns)
    input_columns = gs.vector_columns("points", env=session.env)
    assert "gtwr_yhat" not in input_columns
    assert "gtwr_b_x1" not in input_columns

    rows = tools.v_db_select(
        map="gtwr_fixed",
        columns="y,gtwr_yhat,gtwr_resid,gtwr_b_x1",
        format="json",
    )["records"]
    assert len(rows) == NPOINTS
    for row in rows:
        assert row["y"] == pytest.approx(row["gtwr_yhat"] + row["gtwr_resid"], abs=1e-6)
        assert row["gtwr_b_x1"] is not None


@pytest.mark.timeout(300)
def test_gtwr_estimated_bandwidth(session):
    tools = Tools(session=session)
    diagnostics = tools.v_gtwr(
        input="points",
        dependent_column="y",
        independent_columns="x1,x2",
        time_column="period",
        criterion="cv",
        output="gtwr_auto",
        format="json",
    ).json
    assert diagnostics["bandwidth"] > 0
    assert diagnostics["ratio"] >= 0
    assert diagnostics["cv"] > 0
    assert diagnostics["aicc"] > 0


@pytest.mark.timeout(300)
def test_gtwr_standardized_adaptive(session):
    tools = Tools(session=session)
    diagnostics = tools.v_gtwr(
        flags="z",
        input="points",
        dependent_column="y",
        independent_columns="x1,x2",
        time_column="period",
        adaptive=25,
        criterion="aicc",
        output="gtwr_adaptive",
        format="json",
    ).json
    assert diagnostics["adaptive"] is True
    assert diagnostics["bandwidth"] == 25
    assert diagnostics["rss"] > 0
    rows = tools.v_db_select(
        map="gtwr_adaptive",
        columns="y,gtwr_yhat,gtwr_resid",
        format="json",
    )["records"]
    assert len(rows) == NPOINTS
    for row in rows:
        assert row["y"] == pytest.approx(row["gtwr_yhat"] + row["gtwr_resid"], abs=1e-6)
