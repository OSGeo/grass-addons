"""Pytest unit tests for d.plot.html (no GRASS session required).

Run from the addon directory: pytest tests/
"""

import base64
import importlib.machinery
import importlib.util
import json
import math
import os
import re
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SOURCE = os.path.join(ROOT, "d.plot.html.py")
LOADER = importlib.machinery.SourceFileLoader("d_plot_html", SOURCE)
SPEC = importlib.util.spec_from_loader("d_plot_html", LOADER)
MOD = importlib.util.module_from_spec(SPEC)
LOADER.exec_module(MOD)


def sample_rows():
    return [
        {"v": float(i), "g": "A" if i % 2 else "B", "w": float(i * 2 + 1)}
        for i in range(10)
    ]


def test_percentile_and_boxplot():
    assert MOD.percentile([1, 2, 3, 4, 5], 50) == 3.0
    st = MOD.boxplot_stats([1, 2, 3, 4, 5, 100])
    assert st["n"] == 6
    assert math.isclose(st["q1"], 2.25)
    assert math.isclose(st["median"], 3.5)
    assert math.isclose(st["q3"], 4.75)
    assert st["outliers"] == 1
    assert math.isclose(
        st["stddev"],
        math.sqrt(sum((v - st["mean"]) ** 2 for v in [1, 2, 3, 4, 5, 100]) / 6),
    )


def test_histogram_and_ols():
    h = MOD.histogram_stats([0, 1, 2, 3, 4, 5, 5], bins=5)
    assert h["counts"] == [1, 1, 1, 1, 3]
    assert sum(h["counts"]) == 7
    fit = MOD.ols_trendline([1, 2, 3, 4], [3, 5, 7, 9])
    assert math.isclose(fit["slope"], 2.0)
    assert math.isclose(fit["intercept"], 1.0)
    assert math.isclose(fit["r2"], 1.0)


def test_weighted_raster_values_and_specs():
    rows = [{"value": 1.0, "count": 2}, {"value": 3.0, "count": 3}]
    vals = MOD.expand_weighted_values(rows, "value")
    assert vals == [1.0, 1.0, 3.0, 3.0, 3.0]
    specs = MOD.build_chart_specs(
        ["histogram", "boxplot"], "value", None, None, vals, rows, bins=2
    )
    summary = MOD.compute_summary(specs, rows)
    assert summary[0]["metrics"]["n"] == 5
    assert summary[1]["metrics"]["mean"] == 2.2


def test_raster_category_and_zonal_parsing():
    assert MOD._raster_category_value({"category": 7}) == 7.0
    assert MOD._raster_category_value({"range": {"from": 10.0, "to": 20.0}}) == 15.0
    rows = MOD._parse_key_value_blocks(
        "zone=1;\nn=600\nmean=355.1\nzone=2;\nn=650\nmean=605.1\n"
    )
    assert len(rows) == 2
    assert rows[0]["zone"] == "1"
    assert rows[1]["mean"] == "605.1"


def test_grouped_scatter_and_temporal_specs():
    rows = sample_rows()
    specs = MOD.build_chart_specs(
        ["scatter"], "v", "w", "g", MOD.numeric_values(rows, "v"), rows
    )
    assert specs[0]["groupField"] == "g"
    trows = [
        {"start": "2020-01-01", "mean": 10.0},
        {"start": "2021-01-01", "mean": 20.0},
    ]
    tspecs = MOD.build_chart_specs(
        ["line", "boxplot"],
        "start",
        "mean",
        None,
        [10.0, 20.0],
        trows,
        value_field="mean",
    )
    assert tspecs[0]["xField"] == "start"
    assert tspecs[1]["field"] == "mean"


def test_embedded_self_contained_html():
    js = zlib.decompress(base64.b64decode(MOD.PLOTLY_JS_B64)).decode("utf-8")
    assert "plotly.js" in js
    rows = sample_rows()
    specs = MOD.build_chart_specs(
        ["histogram", "boxplot"],
        "v",
        None,
        None,
        MOD.numeric_values(rows, "v"),
        rows,
        bins=5,
    )
    summary = MOD.compute_summary(specs, rows)
    meta = {
        "title": "测试 <标题>",
        "source": "towns",
        "source_kind": "vector",
        "cross_filter": True,
        "legend_filter": True,
        "sampled": False,
        "total_records": len(rows),
        "width": 820,
        "height": 460,
        "theme": "plotly_white",
    }
    page = MOD.build_html(rows, specs, summary, meta, js, MOD.HTML_TEMPLATE)
    assert "__PAYLOAD__" not in page
    assert "__PLOTLY_JS__" not in page
    assert "&lt;标题&gt;" in page
    m = re.search(r"const PAYLOAD = (\{.*?\});\nconst SUMMARY", page, re.DOTALL)
    assert m is not None
    payload = json.loads(m.group(1))
    assert len(payload["rows"]) == 10
    assert len(payload["specs"]) == 2
