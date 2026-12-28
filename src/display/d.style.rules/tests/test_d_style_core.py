#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Core unit tests for d_style_core (no GRASS session required).

Compatible with both pytest and ``python3 -m unittest``.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
CORE_DIR = next(
    (
        d
        for d in (os.path.dirname(HERE), os.path.dirname(os.path.dirname(HERE)))
        if os.path.isfile(os.path.join(d, "d_style_core.py"))
    ),
    os.path.dirname(HERE),
)
sys.path.insert(0, CORE_DIR)
import d_style_core as core  # noqa: E402


class TestStyleCore(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="dstyle_test_")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _spec(self, renderer="categorized"):
        return {
            "version": "1.0",
            "name": "Test style",
            "renderer": renderer,
            "attribute": "landuse",
            "symbol": {"color": "#4d4d4d", "width": 0.3},
            "categories": [
                {
                    "value": "forest",
                    "label": "Forest",
                    "symbol": {"fill_color": "#2b8c3e"},
                },
                {
                    "value": "water",
                    "label": "Water",
                    "symbol": {"fill_color": "#1c7ed6"},
                },
            ],
        }

    def test_parse_hex_color(self):
        self.assertEqual(core.parse_color("#ff0000"), "#ff0000")
        self.assertEqual(core.to_grass_color("#ff0000"), "255:0:0")
        self.assertEqual(core.to_grass_color("00ff00"), "0:255:0")

    def test_validate_spec(self):
        core.validate_spec(self._spec())

    def test_validate_rejects_empty_categories(self):
        spec = self._spec()
        spec["categories"] = []
        with self.assertRaises(core.StyleError):
            core.validate_spec(spec)

    def test_compile_vector_rules(self):
        commands = core.compile_vector(self._spec(), map_name="landuse")
        self.assertGreaterEqual(len(commands), 2)
        for cmd in commands:
            self.assertEqual(cmd["module"], "d.vect")
            self.assertEqual(cmd["args"]["map"], "landuse")

    def test_safe_expression_to_sql(self):
        sql = core.to_sql("concat(name, ' (', zip, ')')")
        self.assertIn("||", sql)
        self.assertIn("name", sql)

    def test_dangerous_expression_rejected(self):
        with self.assertRaises(core.StyleError):
            core.to_sql("__import__('os').system('echo bad')")

    def test_opacity_preblend(self):
        color = core.mix_with_white("#000000", 0.5)
        self.assertEqual(color, "#808080")
        self.assertEqual(core.to_grass_color(color), "128:128:128")

    def test_legend_entries(self):
        entries = core.legend_entries(self._spec())
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["label"], "Forest")

    def test_legend_to_psmap(self):
        text = core.legend_to_psmap(core.legend_entries(self._spec()), "Land use")
        self.assertIn("rectangle", text)
        self.assertIn("text", text)

    def test_generate_palette(self):
        colors = core.generate_palette(name="viridis", n=7)
        self.assertEqual(len(colors), 7)
        for c in colors:
            self.assertTrue(c.startswith("#") and len(c) == 7)

    def test_qml_and_sld_roundtrip(self):
        spec = self._spec()
        qml = os.path.join(self.tmpdir, "style.qml")
        sld = os.path.join(self.tmpdir, "style.sld")
        restored_json = os.path.join(self.tmpdir, "restored.json")
        core.spec_to_qml(spec, qml)
        core.spec_to_sld(spec, sld)
        back = core.qml_to_spec(qml)
        self.assertEqual(back["renderer"], spec["renderer"])
        core.save_spec(back, restored_json)
        with open(restored_json, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["renderer"], spec["renderer"])

    def test_named_grass_colors(self):
        self.assertEqual(core.hex_to_rgb("white"), (255, 255, 255))
        self.assertEqual(core.nearest_grass_color("white"), "white")
        self.assertEqual(core.mix_with_white("white", 0.5), "#ffffff")

    def test_raster_symbol_fill_color_consistency(self):
        spec = {
            "version": "1.0",
            "name": "Landcover",
            "renderer": "single",
            "raster": {
                "colors": [
                    {"value": 1, "symbol": {"fill_color": "#123456"}, "label": "One"}
                ]
            },
        }
        self.assertEqual(core.compile_raster(spec, "dummy")["rules"][0][1], "#123456")
        self.assertEqual(core.legend_entries(spec)[0]["color"], "#123456")
        qml = os.path.join(self.tmpdir, "raster.qml")
        sld = os.path.join(self.tmpdir, "raster.sld")
        core.spec_to_qml(spec, qml)
        core.spec_to_sld(spec, sld)
        self.assertIn("#123456", open(qml, encoding="utf-8").read())
        self.assertIn("#123456", open(sld, encoding="utf-8").read())

    def test_categorical_legend_class_names(self):
        spec = {
            "version": "1.0",
            "name": "Landcover",
            "renderer": "single",
            "raster": {
                "categorical": True,
                "default_color": "#d9e2e8",
                "colors": [{"value": 1, "color": "#b2182b", "label": "Built"}],
            },
        }
        entries = core.legend_entries(spec, ["1\tBuilt", "2\tWater"])
        self.assertEqual([e["label"] for e in entries], ["Built", "Water"])
        self.assertEqual([e["color"] for e in entries], ["#b2182b", "#d9e2e8"])

    def test_where_sql(self):
        sql = core.to_sql("pop > 100 AND class == 'road'")
        self.assertIn('"pop" > 100', sql)
        self.assertIn("\"class\" = 'road'", sql)
        self.assertIn("IN (", core.to_sql("class IN ('a', 'b')"))
        self.assertIn("IS NULL", core.to_sql("name IS NULL"))
        self.assertIn("LIKE", core.to_sql("name LIKE 'A%'"))
        self.assertIn("||", core.to_sql("concat(name, ' - ', pop)"))
        self.assertIn("\"class\" = 'motorway'", core.to_sql("class = 'motorway'"))

    def test_rejects_unsafe_code(self):
        for expr in (
            "__import__('os').system('echo hi')",
            "open('/etc/passwd')",
            "lambda x: x",
            "eval('1+1')",
        ):
            with self.assertRaises(core.ExpressionError):
                core.to_sql(expr)

    def test_eval_expr(self):
        row = {"name": "Springfield", "pop": 1200}
        self.assertEqual(
            core.eval_expr("concat(name, ' (', pop, ')')", row), "Springfield (1200)"
        )
        self.assertEqual(core.eval_expr("lower(name) + '!'", row), "springfield!")
        self.assertTrue(core.eval_expr("pop > 1000 AND name LIKE 'Spring%'", row))

    def test_raster_qml_default_color_out_of_range(self):
        """GRASS default/nv colour must clip QGIS ramp instead of clamping."""
        spec = {
            "version": "1.0",
            "name": "NDVI",
            "renderer": "single",
            "raster": {
                "colors": [
                    {"value": -1, "color": "#051852"},
                    {"value": 0, "color": "#ffffff"},
                    {"value": 1, "color": "#000000"},
                ],
                "default_color": "#ffffff",
            },
        }
        fd, out = tempfile.mkstemp(suffix=".qml")
        os.close(fd)
        try:
            core.spec_to_qml(spec, out)
            root = ET.parse(out).getroot()
            rr = root.find("./pipe/rasterrenderer")
            cs = rr.find("./rastershader/colorrampshader")
            self.assertEqual(rr.get("nodataColor"), "#ffffff")
            self.assertEqual(cs.get("clip"), "1")
            back = core.qml_to_spec(out)
            self.assertEqual(back["raster"]["default_color"], "#ffffff")
            self.assertEqual(
                [c["value"] for c in back["raster"]["colors"]], [-1, 0, 1]
            )
            # Without a default colour, keep the legacy clamping behaviour.
            spec["raster"].pop("default_color")
            core.spec_to_qml(spec, out)
            root = ET.parse(out).getroot()
            rr = root.find("./pipe/rasterrenderer")
            cs = rr.find("./rastershader/colorrampshader")
            self.assertEqual(rr.get("nodataColor"), "")
            self.assertEqual(cs.get("clip"), "0")
        finally:
            os.remove(out)

    def test_color_rules_default_color(self):
        fd, path = tempfile.mkstemp(suffix=".rules")
        os.close(fd)
        try:
            core.write_color_rules(
                [(1, "#112233", "Forest")], path, default_color="#eeeeee"
            )
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("1 17:34:51 # Forest", text)
            self.assertIn("default 238:238:238", text)
        finally:
            os.remove(path)

    def test_compile_raster_default_color(self):
        spec = {
            "version": "1.0",
            "renderer": "single",
            "raster": {
                "colors": [{"value": 1, "color": "#2d6a4f"}],
                "default_color": "#eeeeee",
            },
        }
        result = core.compile_raster(spec, "landuse")
        self.assertEqual(result["default_color"], "#eeeeee")
        self.assertEqual(len(result["rules"]), 1)
        # Opacity must also be applied to the default fill.
        faded = core.compile_raster(spec, "landuse", opacity=0.5)
        self.assertNotEqual(faded["default_color"], "#eeeeee")

    def test_width_unit_mm_converted_to_pixels(self):
        # GRASS PNG driver draws even-pixel steps; snap to nearest drawable step
        # so millimetre strokes keep QGIS-equivalent visual thickness.
        cmds = core.compile_vector(
            {
                "renderer": "rule-based",
                "rules": [
                    {
                        "expression": "a == 1",
                        "label": "road",
                        "symbol": {
                            "color": "#8c2d04",
                            "width": 0.585,
                            "width_unit": "mm",
                        },
                    }
                ],
            },
            "roads",
            dpi=150.0,
        )
        self.assertAlmostEqual(cmds[0]["args"]["width"], 4.0, places=3)
        cases = [
            (0.22, 1.0),
            (0.26325, 2.0),
            (0.315, 2.0),
            (0.35, 2.0),
            (0.585, 4.0),
            (0.9, 6.0),
        ]
        for mm, expected in cases:
            got = core._dvect_mm_to_pixels(mm, 150.0)
            self.assertEqual(got, expected, "mm=%s -> %s" % (mm, got))
        px = core.compile_vector(
            {"renderer": "single", "symbol": {"color": "#8c2d04", "width": 1.3}},
            "roads",
            dpi=150.0,
        )
        self.assertAlmostEqual(px[0]["args"]["width"], 1.3)

    def test_categorized_include_other(self):
        spec = {
            "version": "1.0",
            "renderer": "categorized",
            "attribute": "NAME",
            "symbol": {
                "fill_color": "#e6ebf1",
                "color": "#ffffff",
                "other_label": "Other ZIP areas",
            },
            "include_other": True,
            "categories": [
                {
                    "value": "RALEIGH",
                    "label": "Raleigh",
                    "symbol": {"fill_color": "#d73027"},
                },
                {"value": "CARY", "label": "Cary", "symbol": {"fill_color": "#4575b4"}},
            ],
        }
        cmds = core.compile_vector(spec, "nc_zipcodes")
        self.assertEqual(len(cmds), 3)
        # The complement must be drawn first so category fills paint over it.
        self.assertIn("!= 'RALEIGH'", cmds[0]["args"]["where"])
        self.assertIn("!= 'CARY'", cmds[0]["args"]["where"])
        self.assertIn('"NAME" IS NULL', cmds[0]["args"]["where"])
        self.assertEqual(cmds[0]["args"]["fill_color"], "230:235:241")
        entries = core.legend_entries(spec)
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[-1]["label"], "Other ZIP areas")

    def test_expand_categorical_rules_numeric_dedup(self):
        expanded = core.expand_categorical_rules(
            [(1.0, "#b2182b", "Built")],
            "#d9e2e8",
            ["1\tBuilt", "01\tBuilt", "2\tWater"],
        )
        self.assertEqual([r[0] for r in expanded], [1.0, 2])
        self.assertEqual(expanded[1][1], "#d9e2e8")

    def test_sld_standard_fill_element(self):
        sld = (
            '<StyledLayerDescriptor xmlns="http://www.opengis.net/sld" '
            'xmlns:ogc="http://www.opengis.net/ogc" version="1.0.0">'
            "<NamedLayer><UserStyle><FeatureTypeStyle><Rule>"
            "<Title>Standard fill</Title>"
            '<PolygonSymbolizer><Fill><CssParameter name="fill">'
            "#123456</CssParameter></Fill>"
            '<Stroke><CssParameter name="stroke">#abcdef</CssParameter></Stroke>'
            "</PolygonSymbolizer></Rule></FeatureTypeStyle></UserStyle></NamedLayer>"
            "</StyledLayerDescriptor>"
        )
        fd, path = tempfile.mkstemp(suffix=".sld")
        os.close(fd)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(sld)
            spec = core.sld_to_spec(path)
            self.assertEqual(spec["rules"][0]["symbol"]["fill_color"], "#123456")
            self.assertEqual(spec["rules"][0]["symbol"]["color"], "#abcdef")
        finally:
            os.remove(path)

    def test_ramp_legend_sorted_stops(self):
        spec = {
            "version": "1.0",
            "name": "Elevation",
            "renderer": "single",
            "raster": {
                "legend_style": "ramp",
                "colors": [
                    {"value": 200, "color": "#b56576", "label": "200 m"},
                    {"value": 40, "color": "#2d6a4f", "label": "40 m"},
                ],
            },
        }
        stops = core.legend_entries(spec)[0]["stops"]
        self.assertEqual([s["value"] for s in stops], [40, 200])
        self.assertEqual(stops[-1]["label"], "200 m")

    def test_categorical_legend_from_r_category(self):
        spec = {
            "version": "1.0",
            "name": "Landcover",
            "renderer": "single",
            "raster": {
                "categorical": True,
                "default_color": "#d9e2e8",
                "colors": [
                    {
                        "value": 1,
                        "color": "#b2182b",
                        "label": "High-intensity developed",
                    }
                ],
            },
        }
        lines = [
            "1\tHigh Intensity Developed",
            "2\tLow Intensity Developed",
            "6\tRiverine/Estuarine Herbaceous",
            "10\tMixed Hardwoods",
        ]
        entries = core.legend_entries(spec, lines)
        self.assertEqual(
            [e["label"] for e in entries],
            [
                "High-intensity developed",
                "Low Intensity Developed",
                "Riverine/Estuarine Herbaceous",
                "Mixed Hardwoods",
            ],
        )
        self.assertEqual([e["value"] for e in entries], [1, 2, 6, 10])
        self.assertEqual([e["color"] for e in entries[1:]], ["#d9e2e8"] * 3)
        merged = core.legend_entries_merged(
            [
                spec,
                {
                    "version": "1.0",
                    "name": "Roads",
                    "renderer": "rule-based",
                    "rules": [
                        {
                            "label": "Major roads",
                            "expression": "1=1",
                            "symbol": {"color": "#404040", "width": 0.5},
                        }
                    ],
                },
            ],
            lines,
        )
        self.assertEqual(merged[0]["label"], "High-intensity developed")
        self.assertIn("Major roads", [e["label"] for e in merged])
        self.assertEqual(core.raster_category_labels("", None), {})

    def test_qml_categorized_empty_value_becomes_complement(self):
        qml = (
            '<qgis version="3.18.0"><renderer-v2 type="categorizedSymbol" attr="NAME">'
            "<symbols>"
            '<symbol name="0" type="fill"><layer class="SimpleFill" pass="0">'
            '<prop k="color" v="215,48,39,255"/></layer></symbol>'
            '<symbol name="1" type="fill"><layer class="SimpleFill" pass="0">'
            '<prop k="color" v="230,235,241,255"/></layer></symbol>'
            "</symbols><categories>"
            '<category symbol="0" value="RALEIGH" label="Raleigh"/>'
            '<category symbol="1" value="" label="Other ZIP areas"/>'
            "</categories></renderer-v2></qgis>"
        )
        fd, path = tempfile.mkstemp(suffix=".qml")
        os.close(fd)
        fd2, back = tempfile.mkstemp(suffix=".qml")
        os.close(fd2)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(qml)
            spec = core.qml_to_spec(path)
            self.assertTrue(spec.get("include_other"))
            self.assertEqual(len(spec["categories"]), 1)
            self.assertEqual(spec["symbol"]["other_label"], "Other ZIP areas")
            self.assertEqual(spec["symbol"]["fill_color"], "#e6ebf1")
            cmds = core.compile_vector(spec, "nc_zipcodes", dry_run=True)
            self.assertIn("IS NULL", cmds[0]["args"]["where"])
            self.assertNotIn("= ''", cmds[0]["args"]["where"])
            core.spec_to_qml(spec, back)
            spec2 = core.qml_to_spec(back)
            self.assertEqual(spec2["symbol"]["other_label"], "Other ZIP areas")
            self.assertEqual(spec2["symbol"]["fill_color"], "#e6ebf1")
        finally:
            os.remove(path)
            os.remove(back)


if __name__ == "__main__":
    unittest.main(verbosity=2)


if __name__ == "__main__":
    unittest.main()
