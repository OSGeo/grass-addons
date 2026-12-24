"""End-to-end tests for v.cartogram.continuous on synthetic vector data."""

import csv

import pytest
import grass.script as gs
from grass.tools import Tools


@pytest.mark.parametrize("outside", ["preserve", "shrink"])
def test_cartogram_area_and_attributes(four_areas_session, tmp_path, outside):
    """The output keeps topology and attributes while equalizing area."""
    session = four_areas_session
    tools = Tools(session=session)
    out = "four_areas_cartogram_%s" % outside
    stats = tmp_path / ("stats_%s.csv" % outside)

    tools.v_cartogram_continuous(
        input="four_areas",
        column="POP",
        output=out,
        grid=128,
        tolerance=0.5,
        outside=outside,
        stats=str(stats),
    )

    info = gs.vector_info_topo(out, env=session.env)
    assert info["areas"] == 4
    assert info["centroids"] == 4
    assert info["boundaries"] >= 4

    attrs = gs.vector_db_select(out, columns="cat,POP", env=session.env)
    assert sorted(int(row[1]) for row in attrs["values"].values()) == [1, 2, 3, 4]

    with stats.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 4
    errs = [abs(float(row["relative_error_pct"])) for row in rows]
    assert max(errs) < 15.0
