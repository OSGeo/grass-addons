#!/usr/bin/env python3
"""Regression tests for robustness defects found by the full-suite probe."""

import importlib.util
import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import d_style_core as core  # noqa: E402


def _module_script(name):
    """Locate <name>/<name>.py in workspace or official src/<category> layout."""
    base = ROOT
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
    return os.path.join(ROOT, name, name + ".py")


class TestRobustness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="dstyle_robust_")

    def path(self, name):
        return os.path.join(self.tmp, name)

    def test_clamp_byte_rejects_non_finite(self):
        for val in (float("inf"), float("-inf"), float("nan")):
            with self.assertRaises(core.StyleError):
                core._clamp_byte(val)
        self.assertEqual(core._clamp_byte(300), 255)
        self.assertEqual(core._clamp_byte(-10), 0)

    def test_malformed_style_documents_raise_style_error(self):
        empty = self.path("empty.xml")
        open(empty, "w").close()
        broken = self.path("broken.xml")
        with open(broken, "w") as fh:
            fh.write("<qgis><broken>")
        for fn in (core.qml_to_spec, core.sld_to_spec):
            for path in (empty, broken):
                with self.assertRaises(core.StyleError):
                    fn(path)
        for path in (empty, broken):
            with self.assertRaises(core.StyleError):
                core.cim_lyrx_to_spec(path)
        with self.assertRaises(core.StyleError):
            core.cim_lyrx_to_spec([])

    def test_legend_entries_and_palette_guard(self):
        entries = core.legend_entries(None)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["label"], "Layer")
        for n in ("7", 1.5, -1, True):
            with self.assertRaises(core.StyleError):
                core.generate_palette(n=n)
        self.assertEqual(len(core.generate_palette(n=0)), len(core.PALETTES["viridis"]))
        self.assertEqual(len(core.generate_palette(n=3)), 3)

    def test_ramp_color_at_tolerates_malformed_stops(self):
        self.assertEqual(core._ramp_color_at(None, 0.5), (0, 0, 0))
        self.assertEqual(core._ramp_color_at([(0, "#000000")], 0.5), (0, 0, 0))
        self.assertEqual(
            core._ramp_color_at([{"value": "bad", "color": "#ff0000"}], 0.5),
            (255, 0, 0),
        )
        stops = [{"value": 0, "color": "#000000"}, {"value": 10, "color": "#ffffff"}]
        self.assertEqual(core._ramp_color_at(stops, float("nan")), (0, 0, 0))
        self.assertEqual(core._ramp_color_at(stops, 2.0), (255, 255, 255))

    def test_expression_engine_rejects_non_finite_and_bad_arity(self):
        expr = {"pop": 100, "name": "town"}
        for bad in (
            "pop > nan",
            "pop > inf",
            "pop > Infinity",
            "round(pop, 2, mode='x')",
            "round(pop, 1, 2, 3)",
            "like(name)",
        ):
            with self.assertRaises(core.ExpressionError):
                core.to_sql(bad)
            with self.assertRaises(core.ExpressionError):
                core.eval_expr(bad, expr)
        self.assertEqual(core.eval_expr("round(pop, 1)", expr), 100)
        self.assertEqual(core.to_sql("like(name, 'to%')"), "(\"name\" LIKE 'to%')")

    def test_expression_function_errors_are_controlled(self):
        for bad in (
            "int('abc')",
            "abs('abc')",
            "round('x')",
            "float('nan')",
            "float('inf')",
            "round(1, 'x')",
        ):
            with self.assertRaises(core.ExpressionError):
                core.eval_expr(bad, {})
        self.assertEqual(core.eval_expr("int('42')", {}), 42)

    def test_non_finite_numeric_quote_rejected(self):
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(core.ExpressionError):
                core._sql_quote(value)

    def test_sql_and_python_semantics_match(self):
        import sqlite3

        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        row = {"name": "ABC", "pop": 2.5, "num": "12"}
        conn.execute("CREATE TABLE t (name TEXT, pop REAL, num TEXT)")
        conn.execute("INSERT INTO t VALUES (:name, :pop, :num)", row)
        expressions = (
            "like(name, 'a%')",
            "like(name, 'A%')",
            "round(pop)",
            "round(pop, 1)",
            "str(num)",
            "int(num)",
            "float(num)",
            "lower(name) = 'abc'",
            "pop > 2 AND name LIKE 'a%'",
        )

        def norm(value):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
            return value

        for expr in expressions:
            sql = core.to_sql(expr)
            db = conn.execute("SELECT (%s) FROM t" % sql).fetchone()[0]
            self.assertEqual(norm(db), norm(core.eval_expr(expr, row)), expr)

    def test_fit_render_region_uses_temp_region(self):
        calls = []

        class FakeGS:
            def region(self):
                return {"n": 10.0, "s": 0.0, "e": 10.0, "w": 0.0}

            def use_temp_region(self):
                calls.append("use")

            def del_temp_region(self):
                calls.append("del")

            def run_command(self, *args, **kwargs):
                calls.append("run")

            def warning(self, msg):
                pass

        os.environ["GRASS_RENDER_FILE"] = self.path("canvas.png")
        os.environ["GRASS_RENDER_WIDTH"] = "100"
        os.environ["GRASS_RENDER_HEIGHT"] = "80"
        try:
            self.assertTrue(core.fit_render_region(FakeGS()))
        finally:
            os.environ.pop("GRASS_RENDER_FILE", None)
            os.environ.pop("GRASS_RENDER_WIDTH", None)
            os.environ.pop("GRASS_RENDER_HEIGHT", None)
        core._restore_temp_region(FakeGS())
        self.assertEqual(calls, ["use", "run", "del"])

    def test_30_edge_functions_raise_style_error(self):
        cases = [
            lambda: core.write_envi_color_table(None, self.path("x.hdr")),
            lambda: core.arcgis_clr_to_spec([(float("nan"), 1, 2, 3)]),
            lambda: core.parse_grass_colr(self.path("missing_colr")),
            lambda: core.spec_to_cim_lyrx(
                {"raster": {"colors": [{"value": 1, "color": "#ff0000"}]}},
                self.path("missing_dir/out.lyrx"),
            ),
        ]
        for fn in cases:
            with self.assertRaises(core.StyleError):
                fn()

    def test_save_spec_wraps_os_error(self):
        with self.assertRaises(core.StyleError):
            core.save_spec({"name": "x", "symbol": {}}, self.path("missing/x.json"))

    def test_module_entrypoints_tolerate_partial_flags(self):
        modules = [
            "d.style.rules",
            "d.style.raster",
            "d.style.label",
            "d.style.symbol",
            "d.style.qml",
            "d.legend.auto",
            "r.colors.palette",
            "d.style.envi",
            "d.style.arcgis",
        ]
        for name in modules:
            path = _module_script(name)
            src = open(path, encoding="utf-8").read()
            opts = {m.group(1): "" for m in re.finditer(r"#\s*%\s*key:\s*(\w+)", src)}
            spec = importlib.util.spec_from_file_location(name.replace(".", "_"), path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            orig = getattr(mod.core, "parse_args", None)
            mod.core.parse_args = lambda gs, o=opts: (dict(o), {})
            try:
                try:
                    mod.main()
                except KeyError as exc:
                    self.fail(
                        "%s.main() raised KeyError on missing flags: %s" % (name, exc)
                    )
                except (
                    core.StyleError,
                    SystemExit,
                    AttributeError,
                    OSError,
                    ValueError,
                ):
                    # Expected when required options are empty; only KeyError is a defect.
                    pass
            finally:
                mod.core.parse_args = orig


if __name__ == "__main__":
    unittest.main(verbosity=2)
