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


if __name__ == "__main__":
    unittest.main()
