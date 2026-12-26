"""End-to-end tests for v.hotspot on synthetic vector data."""

import csv
import math
import shutil

import pytest
import grass.script as gs
from grass.tools import Tools

RESULT_COLUMNS = [
    "z_score",
    "lag_z",
    "lisa_i",
    "lisa_z",
    "lisa_p",
    "lisa_cl",
    "gi_z",
    "gi_p",
    "gi_cl",
]


def test_hotspot_defaults_and_attributes(four_areas_session, tmp_path):
    session = four_areas_session
    tools = Tools(session=session)
    stats = tmp_path / "hotspot_stats.csv"
    global_csv = tmp_path / "global.csv"

    tools.v_hotspot(
        input="four_areas",
        column="POP",
        output="four_areas_hotspots",
        grid=128,
        permutations=199,
        seed=7,
        stats=str(stats),
        global_csv=str(global_csv),
    )

    info = gs.vector_info_topo("four_areas_hotspots", env=session.env)
    assert info["areas"] == 4
    assert info["centroids"] == 4

    attrs = gs.vector_db_select("four_areas_hotspots", env=session.env)
    cols = [c.lower() for c in attrs["columns"]]
    for name in ["pop"] + RESULT_COLUMNS:
        assert name in cols
    assert sorted(row[cols.index("pop")] for row in attrs["values"].values()) == [
        "1",
        "2",
        "3",
        "4",
    ]
    for row in attrs["values"].values():
        assert row[cols.index("lisa_cl")] in ("HH", "LL", "HL", "LH", "NS")
        assert row[cols.index("gi_cl")] in ("Hot", "Cold", "NS")

    with stats.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 4
    assert {int(row["cat"]) for row in rows} == {1, 2, 3, 4}

    with global_csv.open(newline="", encoding="utf-8") as fh:
        grow = next(csv.DictReader(fh))
    assert int(grow["n"]) == 4
    assert float(grow["expected_i"]) < float(grow["morans_i"]) <= 5.0
    assert int(grow["permutations"]) == 199


def test_hotspot_global_only(four_areas_session, tmp_path):
    session = four_areas_session
    global_csv = tmp_path / "global_only.csv"
    gs.run_command(
        "v.hotspot",
        flags="g",
        input="four_areas",
        column="POP",
        weight="knn",
        k=2,
        global_csv=str(global_csv),
        env=session.env,
    )
    with global_csv.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1
    assert rows[0]["weight"] == "knn"
    assert float(rows[0]["morans_i"]) == pytest.approx(0.0)
    assert float(rows[0]["expected_i"]) == pytest.approx(-1.0 / 3.0)


def test_hotspot_knn_mode(four_areas_session):
    session = four_areas_session
    tools = Tools(session=session)
    tools.v_hotspot(
        input="four_areas",
        column="POP",
        output="four_areas_knn",
        weight="knn",
        k=2,
        standardize="none",
        permutations=99,
        seed=7,
    )
    attrs = gs.vector_db_select("four_areas_knn", columns="cat,gi_cl", env=session.env)
    assert len(attrs["values"]) == 4


@pytest.mark.skipif(
    shutil.which("v.centerpoint") is None,
    reason="v.centerpoint add-on is not installed",
)
def test_hotspot_knn_centroid_modes(four_areas_session, tmp_path):
    session = four_areas_session
    for kind in ("geometric", "topological"):
        global_csv = tmp_path / ("global_%s.csv" % kind)
        gs.run_command(
            "v.hotspot",
            flags="g",
            input="four_areas",
            column="POP",
            weight="knn",
            k=2,
            centroid=kind,
            global_csv=str(global_csv),
            env=session.env,
        )
        with global_csv.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        assert len(rows) == 1
        assert math.isfinite(float(rows[0]["morans_i"]))
