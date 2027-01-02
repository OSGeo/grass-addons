#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3.0 unit tests for ArcGIS Pro CIM (.lyrx) style interoperability."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from d_style_core import (  # noqa: E402
    StyleError,
    cim_lyrx_to_spec,
    qml_to_spec,
    raster_spec_to_256_colors,
    spec_to_cim_lyrx,
    spec_to_qml,
    write_arcgis_clr,
    write_envi_color_table,
)


class TestArcgisCim(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_raster_continuous_lyrx_structure_and_roundtrip(self):
        spec = {
            "name": "elevation",
            "raster": {
                "default_color": "#123456",
                "colors": [
                    {"value": 0, "color": "#000000"},
                    {"value": 100, "color": "#ff0000"},
                    {"value": 255, "color": "#0000ff"},
                ],
            },
        }
        path = os.path.join(self.dir, "elevation.lyrx")
        doc = spec_to_cim_lyrx(spec, path)
        self.assertEqual(doc["type"], "CIMLayerDocument")
        self.assertEqual(doc["version"], "3.2.0")
        layer = doc["layerDefinitions"][0]
        self.assertEqual(layer["type"], "CIMRasterLayer")
        colorizer = layer["colorizer"]
        self.assertEqual(colorizer["type"], "CIMRasterClassifyColorizer")
        self.assertEqual(colorizer["classificationField"], "Value")
        self.assertEqual(colorizer["breakCount"], 3)
        self.assertEqual(
            colorizer["classBreaks"][1]["color"]["values"], [255, 0, 0, 100]
        )
        self.assertEqual(colorizer["noDataColor"]["values"], [0x12, 0x34, 0x56, 100])
        back = cim_lyrx_to_spec(path)
        self.assertEqual(
            [c["color"] for c in back["raster"]["colors"]],
            ["#000000", "#ff0000", "#0000ff"],
        )
        self.assertEqual(
            [c["value"] for c in back["raster"]["colors"]], [0.0, 100.0, 255.0]
        )
        self.assertEqual(back["raster"]["default_color"], "#123456")
        # Bridge to existing QGIS / ENVI / ArcGIS pipelines
        qml = os.path.join(self.dir, "from_cim.qml")
        spec_to_qml(back, qml)
        self.assertEqual(
            [c["color"] for c in qml_to_spec(qml)["raster"]["colors"]],
            ["#000000", "#ff0000", "#0000ff"],
        )
        table = raster_spec_to_256_colors(back)
        write_envi_color_table(table, os.path.join(self.dir, "elev.hdr"))
        write_arcgis_clr(table, os.path.join(self.dir, "elev.clr"))

    def test_vector_simple_and_label(self):
        spec = {
            "name": "roads",
            "renderer": "single",
            "symbol": {"color": "#ff8800", "width": 2.5},
            "label": {"column": "ROAD_NAME"},
        }
        path = os.path.join(self.dir, "roads.lyrx")
        doc = spec_to_cim_lyrx(spec, path, geometry="line")
        layer = doc["layerDefinitions"][0]
        self.assertEqual(layer["type"], "CIMFeatureLayer")
        self.assertEqual(layer["renderer"]["type"], "CIMSimpleRenderer")
        stroke = layer["renderer"]["symbol"]["symbol"]["symbolLayers"][0]
        self.assertEqual(stroke["type"], "CIMSolidStroke")
        self.assertEqual(stroke["width"], 2.5)
        self.assertEqual(stroke["color"]["values"], [255, 136, 0, 100])
        self.assertEqual(layer["labelClasses"][0]["expression"], "$feature.ROAD_NAME")
        self.assertEqual(layer["labelClasses"][0]["expressionEngine"], "Arcade")
        back = cim_lyrx_to_spec(path)
        self.assertEqual(back["renderer"], "single")
        self.assertEqual(back["symbol"]["color"], "#ff8800")
        self.assertEqual(back["symbol"]["width"], 2.5)
        self.assertEqual(back["label"], {"column": "ROAD_NAME"})

    def test_vector_categorized_roundtrip(self):
        spec = {
            "name": "landuse",
            "renderer": "categorized",
            "attribute": "LANDUSE",
            "include_other": True,
            "other_label": "Other",
            "symbol": {"color": "#333333"},
            "categories": [
                {
                    "value": "forest",
                    "label": "Forest",
                    "symbol": {"fill_color": "#00aa00", "color": "#004400"},
                },
                {
                    "value": "water",
                    "label": "Water",
                    "symbol": {"fill_color": "#0088ff"},
                },
            ],
        }
        path = os.path.join(self.dir, "landuse.lyrx")
        doc = spec_to_cim_lyrx(spec, path)
        renderer = doc["layerDefinitions"][0]["renderer"]
        self.assertEqual(renderer["type"], "CIMUniqueValueRenderer")
        self.assertEqual(renderer["fields"], ["LANDUSE"])
        classes = renderer["groups"][0]["classes"]
        self.assertEqual(len(classes), 2)
        self.assertEqual(classes[0]["values"][0]["fieldValues"], ["forest"])
        self.assertEqual(classes[0]["label"], "Forest")
        back = cim_lyrx_to_spec(path)
        self.assertEqual(back["renderer"], "categorized")
        self.assertEqual(back["attribute"], "LANDUSE")
        self.assertEqual([c["value"] for c in back["categories"]], ["forest", "water"])
        self.assertEqual(
            [c["symbol"]["fill_color"] for c in back["categories"]],
            ["#00aa00", "#0088ff"],
        )
        self.assertTrue(back["include_other"])
        self.assertEqual(back["symbol"]["other_label"], "Other")

    def test_vector_graduated_roundtrip(self):
        spec = {
            "name": "density",
            "renderer": "graduated",
            "attribute": "POP",
            "ranges": [
                {
                    "min": 0,
                    "max": 100,
                    "label": "Low",
                    "symbol": {"fill_color": "#ffffcc"},
                },
                {
                    "min": 100,
                    "max": 500,
                    "label": "High",
                    "symbol": {"fill_color": "#800000"},
                },
                {
                    "min": 500,
                    "max": None,
                    "label": "Top",
                    "symbol": {"fill_color": "#440000"},
                },
            ],
        }
        path = os.path.join(self.dir, "density.lyrx")
        doc = spec_to_cim_lyrx(spec, path)
        renderer = doc["layerDefinitions"][0]["renderer"]
        self.assertEqual(renderer["type"], "CIMClassBreaksRenderer")
        self.assertEqual(renderer["minimumBreak"], 0.0)
        self.assertEqual([b["upperBound"] for b in renderer["breaks"]], [100.0, 500.0])
        self.assertTrue(renderer["useDefaultSymbol"])
        back = cim_lyrx_to_spec(path)
        self.assertEqual(back["renderer"], "graduated")
        self.assertEqual(back["attribute"], "POP")
        self.assertEqual(len(back["ranges"]), 3)
        self.assertEqual(back["ranges"][0]["min"], 0.0)
        self.assertIsNone(back["ranges"][-1]["max"])
        self.assertEqual(back["ranges"][-1]["symbol"]["fill_color"], "#440000")

    def test_unsupported_and_invalid_inputs(self):
        rule_spec = {
            "renderer": "rule-based",
            "rules": [{"expression": "POP > 100", "symbol": {"color": "#ff0000"}}],
        }
        with self.assertRaises(StyleError):
            spec_to_cim_lyrx(rule_spec, os.path.join(self.dir, "rules.lyrx"))
        with self.assertRaises(StyleError):
            cim_lyrx_to_spec({"type": "OtherDocument"})
        bad = {
            "type": "CIMLayerDocument",
            "layerDefinitions": [{"type": "UnknownLayer"}],
        }
        with self.assertRaises(StyleError):
            cim_lyrx_to_spec(bad)
        with self.assertRaises(StyleError):
            spec_to_cim_lyrx(
                {"raster": {"colors": [{"value": "abc", "color": "#ffffff"}]}},
                os.path.join(self.dir, "bad.lyrx"),
            )
        # Verify written .lyrx is valid UTF-8 JSON
        spec_to_cim_lyrx(
            {"name": "ok", "symbol": {"color": "#0000ff"}},
            os.path.join(self.dir, "ok.lyrx"),
        )
        with open(os.path.join(self.dir, "ok.lyrx"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["type"], "CIMLayerDocument")


class TestArcgisCimEdgeCases(unittest.TestCase):
    """3.0 hardening: CIM break ordering, unicode names and numeric colours."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_raster_breaks_sorted_and_duplicates_rejected(self):
        spec = {
            "raster": {
                "colors": [
                    {"value": 255, "color": "#0000ff"},
                    {"value": 0, "color": "#000000"},
                    {"value": 100, "color": "#ff0000"},
                ]
            }
        }
        path = os.path.join(self.dir, "sorted.lyrx")
        doc = spec_to_cim_lyrx(spec, path)
        self.assertEqual(
            [
                b["upperBound"]
                for b in doc["layerDefinitions"][0]["colorizer"]["classBreaks"]
            ],
            [0.0, 100.0, 255.0],
        )
        self.assertEqual(
            [c["color"] for c in cim_lyrx_to_spec(path)["raster"]["colors"]],
            ["#000000", "#ff0000", "#0000ff"],
        )
        dup = {
            "raster": {
                "colors": [
                    {"value": 10, "color": "#000000"},
                    {"value": 10, "color": "#ffffff"},
                ]
            }
        }
        with self.assertRaises(StyleError):
            spec_to_cim_lyrx(dup, os.path.join(self.dir, "dup.lyrx"))
        nan = {"raster": {"colors": [{"value": float("nan"), "color": "#000000"}]}}
        with self.assertRaises(StyleError):
            spec_to_cim_lyrx(nan, os.path.join(self.dir, "nan.lyrx"))

    def test_unicode_layer_name_roundtrip(self):
        spec = {
            "name": "土地利用_2026",
            "renderer": "single",
            "symbol": {"color": "#336699"},
        }
        path = os.path.join(self.dir, "landuse.lyrx")
        doc = spec_to_cim_lyrx(spec, path)
        self.assertEqual(doc["layerDefinitions"][0]["name"], "土地利用_2026")
        self.assertEqual(doc["layers"], [doc["layerDefinitions"][0]["uRI"]])
        back = cim_lyrx_to_spec(path)
        self.assertEqual(back["name"], "土地利用_2026")
        self.assertEqual(back["symbol"]["color"], "#336699")

    def test_label_where_roundtrip(self):
        spec = {
            "name": "towns",
            "renderer": "categorized",
            "attribute": "NAME",
            "categories": [{"value": "Raleigh", "symbol": {"fill_color": "#336699"}}],
            "label": {"column": "NAME", "where": "cat IN (15, 35, 5, 16)"},
        }
        path = os.path.join(self.dir, "towns.lyrx")
        doc = spec_to_cim_lyrx(spec, path)
        self.assertEqual(
            doc["layerDefinitions"][0]["labelClasses"][0]["description"],
            "d.style filter: cat IN (15, 35, 5, 16)",
        )
        back = cim_lyrx_to_spec(path)
        self.assertEqual(
            back["label"], {"column": "NAME", "where": "cat IN (15, 35, 5, 16)"}
        )

    def test_float_cim_rgb_channels(self):
        doc = {
            "type": "CIMLayerDocument",
            "layerDefinitions": [
                {
                    "type": "CIMFeatureLayer",
                    "name": "float colours",
                    "renderer": {
                        "type": "CIMSimpleRenderer",
                        "symbol": {
                            "type": "CIMSymbolReference",
                            "symbol": {
                                "type": "CIMPolygonSymbol",
                                "symbolLayers": [
                                    {
                                        "type": "CIMSolidFill",
                                        "color": {
                                            "type": "CIMRGBColor",
                                            "values": [255.0, 128.0, 0.0, 100.0],
                                        },
                                    }
                                ],
                            },
                        },
                    },
                }
            ],
        }
        back = cim_lyrx_to_spec(doc)
        self.assertEqual(back["symbol"]["fill_color"], "#ff8000")


if __name__ == "__main__":
    unittest.main(verbosity=2)
