"""Tests for CSV columns which overlap with generated vector attributes."""

import os

import pytest

import grass.script as gs
from grass.tools import Tools


@pytest.fixture
def tools(tmp_path):
    """Import geographic coordinates into a projected map."""
    project = tmp_path / "project"
    gs.create_project(project, epsg="3857")
    with gs.setup.init(project, env=os.environ.copy()) as session:
        with Tools(session=session) as tools:
            yield tools


def test_source_and_projected_coordinates(tools, tmp_path):
    """Keep input values and types even when a suffix is already taken."""
    source = tmp_path / "points.csv"
    source.write_text("cat,x,y,cat_1\nsite,1,2,42\n", encoding="utf-8")
    tools.v_in_csv(
        input=source, output="points", longitude="x", latitude="y", int_columns="cat_1"
    )

    row = tools.v_db_select(map="points", format="json")["records"][0]
    assert row["cat"] == 1
    assert row["cat_1"] == 42
    assert row["cat_2"] == "site"
    assert row["x_1"] == 1
    assert row["y_1"] == 2
    extent = tools.v_info(map="points", flags="g", format="json")
    assert row["X"] == pytest.approx(extent["east"])
    assert row["Y"] == pytest.approx(extent["north"])
    assert row["X"] == pytest.approx(111319.49)
    assert row["Y"] == pytest.approx(222684.21)


@pytest.mark.parametrize(
    ("header", "column"),
    [("X", "X_1"), ("Y", "Y_1"), ("Cat", "Cat_1"), ("site", "site")],
)
def test_single_attribute(tools, tmp_path, header, column):
    """Keep attributes even when only one of the coordinate names occurs."""
    source = tmp_path / "points.csv"
    source.write_text(f"lon,lat,{header}\n1,2,park\n3,4\n", encoding="utf-8")
    tools.v_in_csv(input=source, output="points", longitude="lon", latitude="lat")
    rows = tools.v_db_select(map="points", format="json")["records"]
    assert [row[column] for row in rows] == ["park", None]
