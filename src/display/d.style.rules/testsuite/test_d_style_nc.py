#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gunittest suite for the d.style add-on suite using the NC sample dataset.

Run after installing all seven modules with g.extension:

    python3 -m grass.gunittest.main --location nc_spm --mapset user1 \
        --testsuite src/display/d.style.rules/testsuite
"""

import json
import os
import shutil
import tempfile

from grass.gunittest.case import TestCase
from grass.gunittest.main import test


class TestDStyleNC(TestCase):
    """End-to-end checks for every module of the d.style suite on NC data."""

    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.mkdtemp(prefix="dstyle_gunittest_")
        cls.spec_vector = os.path.join(cls.tmpdir, "vector.style.json")
        cls.spec_raster = os.path.join(cls.tmpdir, "raster.style.json")
        cls.compiled = os.path.join(cls.tmpdir, "compiled.json")
        cls.sld = os.path.join(cls.tmpdir, "elevation.sld")
        cls.qml = os.path.join(cls.tmpdir, "elevation.qml")
        cls.rules = os.path.join(cls.tmpdir, "elevation.rules")
        cls.symbols = os.path.join(cls.tmpdir, "symbols.json")
        cls.legend = os.path.join(cls.tmpdir, "legend.psmap")
        cls.palette = os.path.join(cls.tmpdir, "palette.html")
        cls.from_qml = os.path.join(cls.tmpdir, "from_qml.json")
        cls.from_sld = os.path.join(cls.tmpdir, "from_sld.sld")

        with open(cls.spec_vector, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "version": "1.0",
                    "name": "NC zipcodes",
                    "renderer": "categorized",
                    "attribute": "ZIPCODE",
                    "symbol": {"color": "#4d4d4d", "width": 0.3},
                    "categories": [
                        {
                            "value": "27511",
                            "label": "Cary",
                            "symbol": {"fill_color": "#2b8c3e"},
                        },
                        {
                            "value": "27601",
                            "label": "Raleigh",
                            "symbol": {"fill_color": "#1c7ed6"},
                        },
                    ],
                    "legend": {"title": "Zip codes"},
                },
                fh,
            )
        with open(cls.spec_raster, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "version": "1.0",
                    "name": "NC elevation",
                    "renderer": "single",
                    "raster": {
                        "colors": [
                            {"value": 0, "color": "#f0f9e8"},
                            {"value": 100, "color": "#41ab5d"},
                            {"value": 150, "color": "#a50f15"},
                        ]
                    },
                },
                fh,
            )

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def test_d_style_rules_compile(self):
        """d.style.rules compiles categorized rules into native d.vect calls."""
        self.assertModule(
            "d.style.rules",
            map="zipcodes_wake",
            style=self.spec_vector,
            flags="n",
            output=self.compiled,
            overwrite=True,
        )
        with open(self.compiled, encoding="utf-8") as fh:
            commands = json.load(fh)
        self.assertGreater(len(commands), 0)
        self.assertEqual(commands[0]["module"], "d.vect")

    def test_d_style_raster_exports(self):
        """d.style.raster exports SLD, QML and r.colors rules."""
        self.assertModule(
            "d.style.raster",
            map="elevation",
            style=self.spec_raster,
            flags="n",
            output_sld=self.sld,
            output_qml=self.qml,
            output_rules=self.rules,
            overwrite=True,
        )
        for path in (self.sld, self.qml, self.rules):
            self.assertTrue(os.path.isfile(path) and os.path.getsize(path) > 0, path)

    def test_d_style_label_expression(self):
        """d.style.label safely compiles an expression label."""
        self.assertModule(
            "d.style.label",
            map="zipcodes_wake",
            expression="concat(NAME, ' (', ZIPCODE, ')')",
            flags="n",
        )

    def test_d_style_symbol_catalogue(self):
        """d.style.symbol scans native GRASS symbols."""
        self.assertModule("d.style.symbol", output=self.symbols, overwrite=True)
        with open(self.symbols, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertGreater(data["count"], 0)

    def test_d_style_qml_roundtrip(self):
        """d.style.qml converts spec -> QML and spec -> SLD without loss."""
        qml_path = os.path.join(self.tmpdir, "vector.qml")
        self.assertModule(
            "d.style.qml",
            input=self.spec_vector,
            output=qml_path,
            direction="style2qml",
            overwrite=True,
        )
        self.assertModule(
            "d.style.qml",
            input=qml_path,
            output=self.from_qml,
            direction="qml2style",
            overwrite=True,
        )
        self.assertModule(
            "d.style.qml",
            input=self.from_qml,
            output=self.from_sld,
            direction="style2sld",
            overwrite=True,
        )
        self.assertTrue(
            os.path.isfile(self.from_sld) and os.path.getsize(self.from_sld) > 0
        )

    def test_d_legend_auto_psmap(self):
        """d.legend.auto emits a valid ps.map custom legend block."""
        self.assertModule(
            "d.legend.auto",
            style=self.spec_vector,
            format="psmap",
            output=self.legend,
            overwrite=True,
        )
        with open(self.legend, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("rectangle", text)
        self.assertIn("text", text)

    def test_r_colors_palette(self):
        """r.colors.palette exports an HTML preview."""
        self.assertModule(
            "r.colors.palette",
            palette="colorblind",
            n=7,
            output=self.palette,
            overwrite=True,
        )
        self.assertTrue(
            os.path.isfile(self.palette) and os.path.getsize(self.palette) > 0
        )


if __name__ == "__main__":
    test()
