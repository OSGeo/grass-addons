"""Tests for v.mgwr.

The tests run inside a GRASS GIS session. They are skipped automatically when
the ``mgwr`` package is not available.
"""

import json

import pytest

import grass.script as gs

pytest.importorskip("mgwr")

POINTS = "test_v_mgwr_points"
OUTPUT = "test_v_mgwr_output"


def _columns(name):
    output = gs.read_command("v.info", flags="c", map=name)
    return {
        line.split("|", 1)[1].strip() for line in output.splitlines() if "|" in line
    }


@pytest.fixture
def model_data():
    for name in (POINTS, OUTPUT):
        if gs.find_file(name, element="vector")["file"]:
            gs.run_command("g.remove", flags="f", type="vector", name=name, quiet=True)

    gs.use_temp_region()
    gs.run_command("g.region", n=1000, s=0, e=1000, w=0, res=1)
    gs.run_command("v.random", output=POINTS, npoints=80, seed=42, overwrite=True)
    gs.run_command(
        "v.db.addtable",
        map=POINTS,
        columns="y double precision, x1 double precision, x2 double precision",
    )
    gs.run_command(
        "db.execute",
        sql=(
            f"UPDATE {POINTS} SET "
            "x1 = (cat % 10), "
            "x2 = ((cat * 7) % 10), "
            "y = 0.5 * (cat % 10) - 0.3 * ((cat * 7) % 10) "
            "+ ((cat * 13) % 5)"
        ),
    )

    yield POINTS, OUTPUT

    for name in (POINTS, OUTPUT):
        if gs.find_file(name, element="vector")["file"]:
            gs.run_command("g.remove", flags="f", type="vector", name=name, quiet=True)
    gs.del_temp_region()


def test_mgwr_results(model_data):
    points, output = model_data

    stdout = gs.read_command(
        "v.mgwr",
        flags="zj",
        input=points,
        dependent_column="y",
        independent_columns="x1,x2",
        output=output,
        nprocs="2",
    )
    diagnostics = json.loads(stdout)
    assert diagnostics["model"] == "mgwr"
    assert len(diagnostics["bandwidths"]) == 3
    assert diagnostics["rss"] is not None

    output_columns = _columns(output)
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

    input_columns = _columns(points)
    assert "mgwr_yhat" not in input_columns
    assert "coef_x1" not in input_columns

    rows = gs.read_command(
        "v.db.select",
        flags="c",
        map=output,
        columns="y,mgwr_yhat,mgwr_resid,coef_x1,coef_se_x1",
        separator="comma",
    ).splitlines()
    assert len(rows) == 80

    for row in rows:
        y, yhat, resid, coef, se = (float(value) for value in row.split(","))
        assert abs(y - (yhat + resid)) < 1e-6
        assert coef == coef  # not NaN
        assert se == se  # not NaN
