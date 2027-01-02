#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3.0 unit tests for ENVI / ArcGIS colour-table interoperability."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from d_style_core import (  # noqa: E402
    PALETTES,
    StyleError,
    arcgis_clr_to_spec,
    envi_color_table_to_spec,
    qml_to_spec,
    raster_spec_to_256_colors,
    read_arcgis_clr,
    read_envi_color_table,
    spec_to_qml,
    write_arcgis_clr,
    write_envi_class_lookup,
    write_envi_color_table,
    write_envi_gui_color_table,
)


def _module_script(name):
    """Locate <name>/<name>.py in workspace or official src/<category> layout."""
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for _ in range(4):
        for cand in (
            os.path.join(base, name, name + ".py"),
            os.path.join(base, "display", name, name + ".py"),
            os.path.join(base, "raster", name, name + ".py"),
        ):
            if os.path.isfile(cand):
                return cand
        parent = os.path.dirname(base)
        if parent == base:
            break
        base = parent
    return os.path.join(base, name, name + ".py")


class TestEnviArcgisColorTables(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_continuous_spec_sampling(self):
        spec = {
            "raster": {
                "colors": [
                    {"value": 0, "color": "#000000"},
                    {"value": 100, "color": "#ff0000"},
                    {"value": 255, "color": "#0000ff"},
                ]
            }
        }
        table = raster_spec_to_256_colors(spec)
        self.assertEqual(len(table), 256)
        self.assertEqual(table[0], "#000000")
        self.assertEqual(table[100], "#ff0000")
        self.assertEqual(table[255], "#0000ff")
        self.assertEqual(table[50], "#800000")

    def test_categorical_spec_sampling_with_default(self):
        spec = {
            "raster": {
                "categorical": True,
                "default_color": "#112233",
                "colors": [
                    {"value": 1, "color": "#ff0000"},
                    {"value": 3, "color": "#00ff00"},
                ],
            }
        }
        table = raster_spec_to_256_colors(spec)
        self.assertEqual(table[0], "#112233")
        self.assertEqual(table[1], "#ff0000")
        self.assertEqual(table[2], "#112233")
        self.assertEqual(table[3], "#00ff00")

    def test_envi_color_table_roundtrip(self):
        colors = PALETTES["viridis"][:7] * 36 + PALETTES["viridis"][:4]
        self.assertEqual(len(colors), 256)
        path = os.path.join(self.dir, "sample.hdr")
        write_envi_color_table(colors, path)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("color table = {", text)
        self.assertEqual(len(read_envi_color_table(text)), 256)
        self.assertEqual(read_envi_color_table(path), colors)
        # Verify planar R/G/B ordering explicitly
        nums = [int(x) for x in text.split("{")[1].split("}")[0].split(",")]
        self.assertEqual(len(nums), 768)
        self.assertEqual(nums[0], int(colors[0][1:3], 16))
        self.assertEqual(nums[256], int(colors[0][3:5], 16))
        self.assertEqual(nums[512], int(colors[0][5:7], 16))

    def test_envi_gui_color_table_interleaved(self):
        """ENVI 5.6 GUI reads color table as interleaved RGB triples."""
        colors = PALETTES["viridis"][:7] * 36 + PALETTES["viridis"][:4]
        path = os.path.join(self.dir, "sample_gui.hdr")
        write_envi_gui_color_table(colors, path)
        text = open(path, encoding="utf-8").read()
        nums = [int(x) for x in text.split("{")[1].split("}")[0].split(",")]
        self.assertEqual(len(nums), 768)
        self.assertEqual(
            nums[:3],
            [
                int(colors[0][1:3], 16),
                int(colors[0][3:5], 16),
                int(colors[0][5:7], 16),
            ],
        )
        self.assertEqual(
            nums[765:768],
            [
                int(colors[255][1:3], 16),
                int(colors[255][3:5], 16),
                int(colors[255][5:7], 16),
            ],
        )
        self.assertEqual(read_envi_color_table(path, order="interleaved"), colors)
        with self.assertRaises(StyleError):
            write_envi_gui_color_table(["#ff0000"], path)
        with self.assertRaises(StyleError):
            read_envi_color_table(path, order="bogus")

    def test_envi_class_lookup_roundtrip(self):
        colors = ["#ff0000", "#00ff00", "#0000ff"]
        path = os.path.join(self.dir, "landuse.hdr")
        write_envi_class_lookup(colors, path, labels=["Urban", "Forest", "Water"])
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("class lookup = {255, 0, 0, 0, 255, 0, 0, 0, 255}", text)
        self.assertIn("class names = {Urban, Forest, Water}", text)
        self.assertEqual(read_envi_color_table(path), colors)

    def test_arcgis_clr_roundtrip(self):
        colors = ["#ff0000", "#00ff00", "#0000ff"]
        path = os.path.join(self.dir, "landuse.clr")
        write_arcgis_clr(colors, path, start=1)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertEqual(text, "1 255 0 0\n2 0 255 0\n3 0 0 255\n")
        self.assertEqual(
            read_arcgis_clr(path), {1: "#ff0000", 2: "#00ff00", 3: "#0000ff"}
        )

    def test_arcgis_clr_non_consecutive_values(self):
        path = os.path.join(self.dir, "sparse.clr")
        write_arcgis_clr(["#ff0000", "#0000ff"], path, values=[0, 21])
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "0 255 0 0\n21 0 0 255\n")
        self.assertEqual(read_arcgis_clr(path), {0: "#ff0000", 21: "#0000ff"})
        with self.assertRaises(StyleError):
            write_arcgis_clr(["#ff0000"], path, values=[1, 2])

    def test_spec_bridge_and_qml_compatibility(self):
        colors = ["#ff0000", "#00ff00", "#0000ff"]
        clr_path = os.path.join(self.dir, "classes.clr")
        write_arcgis_clr(colors, clr_path, start=1)
        spec = arcgis_clr_to_spec(read_arcgis_clr(clr_path))
        qml_path = os.path.join(self.dir, "classes.qml")
        spec_to_qml(spec, qml_path)
        roundtrip = qml_to_spec(qml_path)
        self.assertEqual([c["color"] for c in roundtrip["raster"]["colors"]], colors)

        envi_spec = (
            envi_color_table_to_spec(
                read_envi_color_table(os.path.join(self.dir, "sample.hdr"))
            )
            if os.path.exists(os.path.join(self.dir, "sample.hdr"))
            else None
        )
        if envi_spec is not None:
            self.assertEqual(len(envi_spec["raster"]["colors"]), 256)

    def test_invalid_inputs(self):
        with self.assertRaises(StyleError):
            write_envi_color_table(["#000000"], os.path.join(self.dir, "bad.hdr"))
        with self.assertRaises(StyleError):
            read_envi_color_table("no colour field here")
        with self.assertRaises(StyleError):
            read_envi_color_table("color table = {0, 1, 2}")
        with self.assertRaises(StyleError):
            read_arcgis_clr("1 255 0 300")
        with self.assertRaises(StyleError):
            write_arcgis_clr([], os.path.join(self.dir, "empty.clr"))


class TestEnviModule(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util

        path = _module_script("d.style.envi")
        spec = importlib.util.spec_from_file_location("d_style_envi_mod", path)
        cls.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.mod)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_colr_continuous_and_grey(self):
        path = os.path.join(self.dir, "colr")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("% 0 255\n0:0 180:255\n180:255 360:0\n")
        spec, entries = self.mod._parse_colr(path)
        self.assertEqual(len(spec["raster"]["colors"]), 3)
        self.assertEqual(spec["raster"]["colors"][0]["color"], "#000000")
        self.assertEqual(spec["raster"]["colors"][1]["color"], "#ffffff")
        self.assertEqual(entries[1][0], 180.0)

    def test_detect_format(self):
        self.assertEqual(self.mod._detect_format("auto", "a.hdr"), "envi_color_table")
        self.assertEqual(self.mod._detect_format("auto", "a.clr"), "arcgis_clr")
        self.assertEqual(self.mod._detect_format("auto", "a.json"), "style")
        self.assertEqual(
            self.mod._detect_format("envi_class_lookup", "a.hdr"),
            "envi_class_lookup",
        )
        with self.assertRaises(StyleError):
            self.mod._detect_format("auto", "a.txt")

    def test_discrete_input_preserves_pixel_values(self):
        path = os.path.join(self.dir, "classes.clr")
        write_arcgis_clr(["#ff0000", "#00ff00"], path, start=10)
        spec, entries = self.mod._spec_from_input(path)
        self.assertEqual(entries, [(10, "#ff0000"), (11, "#00ff00")])
        self.assertEqual(self.mod._discrete_colors(spec, entries), entries)


class TestEnviArcgisEdgeCases(unittest.TestCase):
    """3.0 hardening: categorical fidelity, BOM tolerance and pixel-value preservation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_envi_class_lookup_to_spec_stays_categorical(self):
        colors = ["#ff0000", "#00ff00", "#0000ff"]
        path = os.path.join(self.dir, "classes.hdr")
        write_envi_class_lookup(colors, path, labels=["Urban", "Forest", "Water"])
        spec = envi_color_table_to_spec(read_envi_color_table(path))
        self.assertTrue(spec["raster"]["categorical"])
        table = raster_spec_to_256_colors(spec)
        self.assertEqual(table[:3], colors)
        self.assertEqual(table[3], "#000000")

    def test_envi_color_table_to_spec_continuous_by_default(self):
        colors = PALETTES["viridis"][:7] * 36 + PALETTES["viridis"][:4]
        path = os.path.join(self.dir, "ramp.hdr")
        write_envi_color_table(colors, path)
        spec = envi_color_table_to_spec(read_envi_color_table(path))
        self.assertFalse(spec["raster"]["categorical"])
        self.assertEqual(raster_spec_to_256_colors(spec), colors)

    def test_envi_header_kind(self):
        from d_style_core import envi_header_kind

        ramp = os.path.join(self.dir, "ramp.hdr")
        lookup = os.path.join(self.dir, "lookup.hdr")
        write_envi_color_table(
            PALETTES["viridis"][:7] * 36 + PALETTES["viridis"][:4], ramp
        )
        write_envi_class_lookup(["#ff0000", "#00ff00"], lookup)
        self.assertEqual(envi_header_kind(ramp), "color_table")
        self.assertEqual(envi_header_kind(lookup), "class_lookup")
        self.assertIsNone(envi_header_kind("ENVI\nsamples = 256"))

    def test_bom_tolerant_reads(self):
        clr = os.path.join(self.dir, "bom.clr")
        with open(clr, "w", encoding="utf-8-sig") as fh:
            fh.write("1 255 0 0\n2 0 255 0\n")
        self.assertEqual(read_arcgis_clr(clr), {1: "#ff0000", 2: "#00ff00"})
        hdr = os.path.join(self.dir, "bom.hdr")
        with open(hdr, "w", encoding="utf-8-sig") as fh:
            fh.write("class lookup = {255, 0, 0, 0, 255, 0}\n")
        self.assertEqual(read_envi_color_table(hdr), ["#ff0000", "#00ff00"])

    def test_parse_grass_colr_default_nv_and_float(self):
        from d_style_core import parse_grass_colr

        path = os.path.join(self.dir, "colr")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("% 0 255\ndefault:17:34:51\nnv:0:0:0\n")
            fh.write("-1.5:255:0:0 0.5:0:255:0 10.0:0\n")
        spec, entries = parse_grass_colr(path)
        self.assertEqual(spec["raster"]["default_color"], "#112233")
        self.assertEqual(entries[0][0], -1.5)
        self.assertEqual(entries[-1], (10.0, "#000000"))

    def test_discrete_color_entries(self):
        from d_style_core import discrete_color_entries

        self.assertEqual(
            discrete_color_entries({}, [(10, "#ff0000"), (11, "#00ff00")]),
            [(10, "#ff0000"), (11, "#00ff00")],
        )
        cat_spec = {
            "raster": {
                "categorical": True,
                "colors": [
                    {"value": 3, "color": "red"},
                    {"value": 1, "color": "blue"},
                ],
            }
        }
        self.assertEqual(
            discrete_color_entries(cat_spec),
            [(1, "#0000ff"), (3, "#ff0000")],
        )
        cont_spec = {"raster": {"colors": [{"value": 0, "color": "#000000"}]}}
        self.assertIsNone(discrete_color_entries(cont_spec))

    def _load_module(self, name, folder):
        import importlib.util

        path = _module_script(folder)
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_envi_module_class_lookup_labels_and_pixels(self):
        import unittest.mock as mock

        mod = self._load_module("d_style_envi_edges", "d.style.envi")
        spec = {
            "raster": {
                "categorical": True,
                "colors": [
                    {"value": 2, "label": "Forest", "color": "#00ff00"},
                    {"value": 5, "label": "Water", "color": "#0000ff"},
                ],
            }
        }
        src = os.path.join(self.dir, "cat.json")
        core_mod = sys.modules["d_style_core"]
        core_mod.save_spec(spec, src)
        out = os.path.join(self.dir, "cat.hdr")
        fake_gs = mock.Mock()
        with mock.patch.object(
            core_mod,
            "parse_args",
            return_value=(
                {"map": "", "input": src, "output": out, "format": "envi_class_lookup"},
                {"p": True},
            ),
        ), mock.patch.object(mod, "gs", fake_gs):
            mod.main()
        with open(out, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("class lookup = {0, 255, 0, 0, 0, 255}", text)
        self.assertIn("class names = {Forest, Water}", text)
        messages = [str(c.args[0]) for c in fake_gs.message.call_args_list]
        self.assertIn("2: #00ff00", messages)
        self.assertIn("5: #0000ff", messages)

    def test_arcgis_module_clr_preserves_discrete_pixels(self):
        import unittest.mock as mock

        mod = self._load_module("d_style_arcgis_edges", "d.style.arcgis")
        src = os.path.join(self.dir, "in.clr")
        dst = os.path.join(self.dir, "out.clr")
        write_arcgis_clr(["#ff0000", "#00ff00"], src, values=[2, 21])
        core_mod = sys.modules["d_style_core"]
        with mock.patch.object(
            core_mod,
            "parse_args",
            return_value=(
                {
                    "map": "",
                    "input": src,
                    "output": dst,
                    "format": "auto",
                    "geometry": "polygon",
                },
                {"p": False},
            ),
        ), mock.patch.object(mod, "gs", mock.Mock()):
            mod.main()
        self.assertEqual(read_arcgis_clr(dst), {2: "#ff0000", 21: "#00ff00"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
