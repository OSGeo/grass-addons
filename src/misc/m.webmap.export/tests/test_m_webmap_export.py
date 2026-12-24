"""Unit tests for the m.webmap.export GRASS GIS addon.

Run with ``python m.webmap.export.py --test`` or ``python -m unittest discover tests``.
"""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "m.webmap.export.py"
SPEC = importlib.util.spec_from_file_location("m_webmap_export", MODULE_PATH)
MOD = importlib.util.module_from_spec(SPEC)
sys.modules["m_webmap_export"] = MOD
SPEC.loader.exec_module(MOD)


class TestColorRules(unittest.TestCase):
    def test_normalize_and_interpolate(self):
        raw = {
            "table": [
                {"value": 100, "color": "#0000FF"},
                {"value": 300, "color": "#FF0000"},
            ],
            "nv": "#FFFFFF",
        }
        rules = MOD.normalize_color_rules(raw)
        self.assertEqual(len(rules), 2)
        self.assertEqual(MOD.color_for_value(rules, 100), "#0000ff")
        self.assertEqual(MOD.color_for_value(rules, 300), "#ff0000")
        self.assertEqual(MOD.color_for_value(rules, 200), "#800080")
        self.assertEqual(MOD.color_for_value(rules, 50), "#0000ff")
        self.assertEqual(MOD.color_for_value(rules, 999), "#ff0000")

    def test_categorical_rules(self):
        rules = MOD.normalize_color_rules(
            [
                {"value": "forest", "color": "#00FF00"},
                {"value": "water", "color": "#0000FF"},
            ]
        )
        self.assertEqual(MOD.color_for_value(rules, "water"), "#0000ff")
        self.assertIsNone(MOD.color_for_value(rules, 12))

    def test_legend_generation(self):
        rules = MOD.normalize_color_rules(
            [
                {"value": 1, "color": "#111111"},
                {"value": 10, "color": "#eeeeee"},
            ]
        )
        legend = MOD.legend_from_rules(rules, "DEM", 0, 11)
        self.assertEqual(legend["type"], "gradient")
        self.assertEqual(legend["min"], "0")
        self.assertEqual(legend["max"], "11")


class TestReprojection(unittest.TestCase):
    def test_walk_coordinates(self):
        coords = [[[1, 2], [3, 4]], [[5, 6], [7, 8]]]
        out = MOD.walk_coordinates(coords, lambda x, y: (y, x))
        self.assertEqual(out, [[[2, 1], [4, 3]], [[6, 5], [8, 7]]])

    def test_reproject_geojson(self):
        data = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {},
                    "geometry": {"type": "Point", "coordinates": [1.0, 2.0]},
                }
            ],
        }
        out = MOD.reproject_geojson(data, lambda x, y: (x + 10, y + 20))
        self.assertEqual(out["features"][0]["geometry"]["coordinates"], [11.0, 22.0])
        self.assertEqual(data["features"][0]["geometry"]["coordinates"], [1.0, 2.0])

    def test_reproject_bounds(self):
        bounds = [[0.0, 0.0], [10.0, 10.0]]
        out = MOD.reproject_bounds(bounds, lambda x, y: (x - 1, y - 2))
        self.assertEqual(out, [[-2.0, -1.0], [8.0, 9.0]])


class TestWebMapGeneration(unittest.TestCase):
    def test_leaflet_and_openlayers_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            for engine in ("leaflet", "openlayers"):
                out_dir = Path(tmp) / engine
                index = MOD.generate_demo(out_dir, engine)
                self.assertTrue(index.exists())
                text = index.read_text(encoding="utf-8")
                self.assertIn("m.webmap.export", text)
                self.assertIn("stations", text)
                self.assertIn("legend-gradient", text)
                self.assertTrue((out_dir / "style.json").exists())
                self.assertTrue((out_dir / "README.md").exists())
                cfg = json.loads((out_dir / "style.json").read_text(encoding="utf-8"))
                self.assertEqual(cfg["engine"], engine)
                self.assertEqual(len(cfg["layers"]), 4)

    def test_external_data_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = {
                "title": "Test",
                "engine": "leaflet",
                "basemap": "osm",
                "embed": False,
            }
            layers = MOD.make_demo_layers()
            index = MOD.write_webmap(config, layers, tmp)
            self.assertTrue((Path(tmp) / "data" / "stations.geojson").exists())
            self.assertIn("data/stations.geojson", index.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
