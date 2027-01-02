#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
############################################################################
#
# MODULE:       d_style_core
# AUTHOR(S):    Xu Jian (徐健), Gannan Normal University (赣南师范大学)
#               Advisor: Wang Dehui (王德辉)
# PURPOSE:      Shared core library for the d.style add-on suite
# COPYRIGHT:    (C) 2026 Xu Jian
# SPDX-FileCopyrightText: 2026 Xu Jian
# SPDX-License-Identifier: GPL-2.0-or-later
#
# This program is free software under the GNU General Public
# License (>=v2). Read the file COPYING that comes with GRASS
# for details.
#
#############################################################################
#
"""
d.style.core - shared style specification engine for the GRASS GIS d.style
add-on suite.

This module is pure Python 3 standard library on purpose: it must work even
outside a running GRASS session (for style authoring, conversion, testing) and
be importable from every add-on in the suite.

Key concepts
------------
A *style specification* is a JSON document (YAML is accepted when PyYAML is
installed) describing how to render one map layer:

  {
    "version": "1.0",
    "name": "Land use",
    "renderer": "categorized",         # single | categorized | graduated | rule-based
    "attribute": "landuse",            # required for categorized / graduated
    "symbol": {"fill_color": "...", "color": "...", "width": 0.5, "size": 5},
    "categories": [{"value": "forest", "label": "Forest", "symbol": {...}}],
    "ranges": [{"min": 0, "max": 100, "label": "0-100", "symbol": {...}}],
    "rules": [{"expression": "pop > 1000", "label": "Large", "symbol": {...},
               "min_scale": 10000, "max_scale": 1000000, "else": false}],
    "label": {"expression": "concat(name, '\\n', pop)", "priority_field": "rank",
              "where": "pop > 500", "min_scale": 0, "max_scale": 50000},
    "legend": {"title": "Land use"}
  }

The compiler turns this declarative specification into calls to GRASS' own
display modules (d.vect / d.rast / r.colors / v.label.sa / d.labels), i.e. it
never reimplements rendering.
"""

import ast
import atexit
import copy
import json
import keyword
import math
import os
import re
import xml.etree.ElementTree as ET

SPEC_VERSION = "1.0"
RENDERERS = ("single", "categorized", "graduated", "rule-based")

# Exact parameter names accepted by GRASS 8.6 d.vect (verified against manual)
DVECT_PARAMS = frozenset(
    (
        "map",
        "layer",
        "display",
        "type",
        "cats",
        "where",
        "color",
        "fill_color",
        "rgb_column",
        "zcolor",
        "width",
        "width_column",
        "width_scale",
        "icon",
        "size",
        "size_column",
        "rotation_column",
        "icon_area",
        "icon_line",
        "legend_label",
        "label_layer",
        "attribute_column",
        "label_color",
        "label_bgcolor",
        "label_bcolor",
        "label_size",
        "font",
        "encoding",
        "xref",
        "yref",
        "minreg",
        "maxreg",
    )
)
SYMBOL_KEYS = (
    "color",
    "fill_color",
    "rgb_column",
    "zcolor",
    "width",
    "width_column",
    "width_scale",
    "icon",
    "size",
    "size_column",
    "rotation_column",
    "icon_area",
    "icon_line",
    "legend_label",
    "label_layer",
    "attribute_column",
    "label_color",
    "label_bgcolor",
    "label_bcolor",
    "label_size",
    "font",
    "encoding",
    "display",
    "type",
    "where",
    "cats",
    "width_unit",
    "other_label",
)

# Named colours accepted by v.label.sa (GRASS 8.6)
GRASS_LABEL_COLORS = {
    "aqua": (0, 255, 255),
    "black": (0, 0, 0),
    "blue": (0, 0, 255),
    "brown": (165, 42, 42),
    "cyan": (0, 255, 255),
    "gray": (128, 128, 128),
    "green": (0, 128, 0),
    "grey": (128, 128, 128),
    "indigo": (75, 0, 130),
    "magenta": (255, 0, 255),
    "orange": (255, 165, 0),
    "purple": (128, 0, 128),
    "red": (255, 0, 0),
    "violet": (238, 130, 238),
    "white": (255, 255, 255),
    "yellow": (255, 255, 0),
}


class StyleError(Exception):
    """Raised when a style specification is invalid or unsupported."""


class ExpressionError(StyleError):
    """Raised when an expression falls outside the safe subset."""


# ---------------------------------------------------------------------------
# GRASS session helpers: parser diagnostics, headless PNG compositing, region
# ---------------------------------------------------------------------------


def parse_args(gs):
    """Call grass.script.parser() with an actionable diagnostic on failure.

    On Windows, launching g.parser.exe from a restricted sandbox or without
    GISBASE/bin on PATH can fail with WinError 87 / file-not-found. Report the
    real cause instead of a bare traceback.
    """
    try:
        return gs.parser()
    except OSError as exc:
        raise RuntimeError(
            "Failed to start GRASS 'g.parser' (%s). Run the module inside a "
            "real GRASS GIS session, or launch it with "
            "'grass --exec python <module.py> ...'; on Windows make sure "
            "GISBASE/bin and GISBASE/lib are on PATH." % exc
        )


def headless_render_file():
    """Return the active headless PNG render target, if any."""
    path = os.environ.get("GRASS_RENDER_FILE")
    return path or None


def reset_headless_render():
    """Start a clean headless PNG canvas before the first draw.

    GRASS' immediate PNG driver reads an existing GRASS_RENDER_FILE when
    GRASS_RENDER_FILE_READ=TRUE is inherited from the environment, which would
    silently composite new rules onto a stale image from a previous run.
    An explicit GRASS_RENDER_FILE_READ=TRUE with an existing render file means
    the caller is deliberately overlaying onto a map drawn by another module,
    so that canvas is preserved.
    """
    path = headless_render_file()
    if not path:
        return
    if os.environ.get(
        "GRASS_RENDER_FILE_READ", ""
    ).upper() == "TRUE" and os.path.isfile(path):
        return
    os.environ["GRASS_RENDER_FILE_READ"] = "FALSE"
    if os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


def enable_headless_overlay():
    """Keep previously drawn layers when drawing subsequent rules in PNG mode."""
    if headless_render_file():
        os.environ["GRASS_RENDER_FILE_READ"] = "TRUE"


def render_canvas_size():
    """Return the active headless PNG canvas size as (width, height), or None."""
    if not headless_render_file():
        return None
    try:
        w = int(os.environ.get("GRASS_RENDER_WIDTH", "0"))
        h = int(os.environ.get("GRASS_RENDER_HEIGHT", "0"))
    except ValueError:
        return None
    if w > 0 and h > 0:
        return w, h
    return None


def render_dpi(gs=None):
    """Effective DPI of the headless PNG canvas.

    GRASS' ``d.vect width=`` is in pixels while QGIS' ``line_width`` is in
    millimetres, so a style expressed in ``mm`` needs the canvas DPI to render
    with the same physical thickness.  The map extent cannot be used to infer
    DPI: GRASS' PNG driver scales pixels to geographic units, not to physical
    paper inches.  Use GRASS_RENDER_DPI when set (QGIS' layout export uses
    150 dpi by default), otherwise 150.
    """
    try:
        dpi = float(os.environ.get("GRASS_RENDER_DPI", "0"))
        if dpi > 0:
            return dpi
    except ValueError:
        pass
    return 150.0


def fit_render_region(gs):
    """Match the computational region's aspect ratio to the headless PNG canvas.

    GRASS' PNG driver preserves geographic aspect ratio and centres the map,
    leaving blank margins when the region and canvas ratios differ (e.g. a
    near-square map on a 1400x1000 canvas leaves 144 px white bars on both
    sides). Trimming the longer axis symmetrically around the region centre
    makes the map fill the canvas without distortion and without expanding
    beyond the map's original extent.

    Only active in headless PNG mode and only when explicitly requested with
    the -f flag; interactive sessions are never modified implicitly. Returns
    True when the region was adjusted.
    """
    size = render_canvas_size()
    if not size:
        return False
    try:
        reg = gs.region()
        n, s, e, w = (float(reg[k]) for k in ("n", "s", "e", "w"))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    h_map, w_map = n - s, e - w
    if h_map <= 0 or w_map <= 0:
        return False
    target = float(size[0]) / float(size[1])
    current = w_map / h_map
    if abs(current - target) < 1e-4:
        return False
    if current < target:
        # Region is too tall for the canvas: trim north/south.
        new_h = w_map / target
        centre = (n + s) / 2.0
        n, s = centre + new_h / 2.0, centre - new_h / 2.0
    else:
        # Region is too wide for the canvas: trim east/west.
        new_w = h_map * target
        centre = (e + w) / 2.0
        e, w = centre + new_w / 2.0, centre - new_w / 2.0
    try:
        gs.use_temp_region()
        gs.run_command("g.region", n=n, s=s, e=e, w=w, quiet=True)
    except Exception as exc:
        gs.warning("Could not fit region to canvas aspect: %s" % exc)
        _restore_temp_region(gs)
        return False
    # Restore the session's computational region when this process exits so
    # -f never leaks a modified region into interactive or parallel sessions.
    atexit.register(_restore_temp_region, gs)
    return True


def _restore_temp_region(gs):
    """Undo a temporary region created by fit_render_region()."""
    try:
        gs.del_temp_region()
    except Exception:
        pass


def region_extent_warning(kind, map_name, gs):
    """Warn when the current computational region clips a map's extent.

    A region smaller than the map (e.g. after ``g.region raster=small -a``)
    produces blank or partially clipped vector/raster PNGs. This diagnostic
    has no side effects and never changes the user's region.
    """
    module = {"vector": "v.info", "raster": "r.info"}.get(kind)
    if not module:
        return False
    try:
        reg = gs.region()
        info = gs.parse_command(module, map=map_name, flags="g", quiet=True)
        bounds = {
            "n": float(info["north"]),
            "s": float(info["south"]),
            "e": float(info["east"]),
            "w": float(info["west"]),
        }
    except (KeyError, TypeError, ValueError, AttributeError, OSError):
        return False
    cur = {k: float(reg[k]) for k in ("n", "s", "e", "w") if k in reg}
    if len(cur) != 4:
        return False
    clipped = (
        cur["n"] < bounds["n"] - 1e-6
        or cur["s"] > bounds["s"] + 1e-6
        or cur["e"] < bounds["e"] - 1e-6
        or cur["w"] > bounds["w"] + 1e-6
    )
    if clipped:
        gs.warning(
            "Current region clips <%s> (map: S=%g N=%g W=%g E=%g; region: "
            "S=%g N=%g W=%g E=%g). Consider 'g.region %s=%s -a' before rendering."
            % (
                map_name,
                bounds["s"],
                bounds["n"],
                bounds["w"],
                bounds["e"],
                cur["s"],
                cur["n"],
                cur["w"],
                cur["e"],
                kind,
                map_name,
            )
        )
    return clipped


def label_file_candidates(name, gs=None):
    """Return candidate paths for a GRASS paint-label file, newest layout first."""
    name = name or "d.style_labels"
    candidates = []
    if gs is not None:
        try:
            env = gs.gisenv()
            mapset = os.path.join(env["GISDBASE"], env["LOCATION_NAME"], env["MAPSET"])
            candidates.extend(
                [
                    os.path.join(mapset, "paint", "labels", name),  # GRASS 8.6
                    os.path.join(mapset, "paint", name),  # older layouts
                    os.path.join(mapset, name),
                ]
            )
        except (KeyError, TypeError, AttributeError):
            pass
    candidates.append(name)
    if not os.path.isabs(name):
        candidates.append(os.path.abspath(name))
    seen = set()
    out = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def label_file_size(name, gs=None):
    """Return the size of the first existing paint-label file, or None."""
    for path in label_file_candidates(name, gs):
        if os.path.isfile(path):
            return os.path.getsize(path)
    return None


# ---------------------------------------------------------------------------
# Specification loading / validation
# ---------------------------------------------------------------------------


def load_spec(path):
    """Load a JSON (or YAML, if PyYAML is available) style specification."""
    if not os.path.isfile(path):
        raise StyleError("Style file not found: %s" % path)
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    if path.lower().endswith((".yaml", ".yml")):
        try:
            import yaml
        except ImportError:
            raise StyleError("YAML styles require PyYAML; use .json instead")
        spec = yaml.safe_load(text)
    else:
        try:
            spec = json.loads(text)
        except ValueError as exc:
            raise StyleError("Invalid JSON in %s: %s" % (path, exc))
    if not isinstance(spec, dict):
        raise StyleError("Style specification must be a mapping/object")
    validate_spec(spec)
    return spec


def save_spec(spec, path):
    """Write a style specification to JSON."""
    validate_spec(spec)
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    except OSError as exc:
        raise StyleError("Cannot write style specification to %r: %s" % (path, exc))


def validate_spec(spec):
    """Validate a style specification; raise StyleError on problems."""
    if not isinstance(spec, dict):
        raise StyleError("Style specification must be a mapping/object")
    version = str(spec.get("version", SPEC_VERSION))
    if version.split(".", maxsplit=1)[0] != SPEC_VERSION.split(".", maxsplit=1)[0]:
        raise StyleError("Unsupported style version: %s" % version)
    renderer = spec.get("renderer", "single")
    if renderer not in RENDERERS:
        raise StyleError(
            "Unknown renderer '%s'; expected one of %s"
            % (renderer, ", ".join(RENDERERS))
        )
    if renderer in ("categorized", "graduated") and not spec.get("attribute"):
        raise StyleError("Renderer '%s' requires an 'attribute' field" % renderer)
    if renderer == "categorized" and not isinstance(spec.get("categories"), list):
        raise StyleError("Renderer 'categorized' requires a 'categories' list")
    if renderer == "categorized" and not spec["categories"]:
        raise StyleError("Renderer 'categorized' requires at least one category")
    if renderer == "graduated" and not isinstance(spec.get("ranges"), list):
        raise StyleError("Renderer 'graduated' requires a 'ranges' list")
    if renderer == "graduated" and not spec["ranges"]:
        raise StyleError("Renderer 'graduated' requires at least one range")
    if renderer == "rule-based" and not isinstance(spec.get("rules"), list):
        raise StyleError("Renderer 'rule-based' requires a 'rules' list")
    if renderer == "rule-based" and not spec["rules"]:
        raise StyleError("Renderer 'rule-based' requires at least one rule")
    for key in ("symbol", "label", "legend", "raster"):
        if key in spec and not isinstance(spec[key], dict):
            raise StyleError("'%s' must be a mapping/object" % key)
    if "symbol" in spec:
        for sym in _iter_symbols(spec):
            check_symbol(sym)
    if "label" in spec and "expression" in spec["label"]:
        to_sql(spec["label"]["expression"])
    if renderer == "rule-based":
        for rule in spec["rules"]:
            if not rule.get("else") and rule.get("expression"):
                to_sql(rule["expression"])
    return True


def check_symbol(symbol):
    """Check that a symbol mapping contains only known keys."""
    if not isinstance(symbol, dict):
        raise StyleError("Symbol must be a mapping/object")
    unknown = set(symbol) - set(SYMBOL_KEYS)
    if unknown:
        raise StyleError("Unknown symbol keys: %s" % ", ".join(sorted(unknown)))
    return True


def _iter_symbols(spec):
    """Yield every symbol mapping present in a specification."""
    if isinstance(spec.get("symbol"), dict):
        yield spec["symbol"]
    for item in spec.get("categories", []) or []:
        if isinstance(item.get("symbol"), dict):
            yield item["symbol"]
    for item in spec.get("ranges", []) or []:
        if isinstance(item.get("symbol"), dict):
            yield item["symbol"]
    for item in spec.get("rules", []) or []:
        if isinstance(item.get("symbol"), dict):
            yield item["symbol"]


# ---------------------------------------------------------------------------
# Safe expression engine (AST whitelist -> SQLite WHERE, and AST evaluator)
# ---------------------------------------------------------------------------

_SQL_OPS = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.Mod: "%",
    ast.Eq: "=",
    ast.NotEq: "!=",
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.And: "AND",
    ast.Or: "OR",
}
_SQL_FUNCS = {
    "lower": "LOWER",
    "upper": "UPPER",
    "length": "LENGTH",
    "abs": "ABS",
    "round": "ROUND",
    "coalesce": "COALESCE",
}
_CAST_TYPES = {"str": "TEXT", "int": "INTEGER", "float": "REAL"}


def _finite_float(value):
    """Convert to a finite float, matching SQLite's numeric literal policy."""
    result = float(value)
    if not math.isfinite(result):
        raise ExpressionError("Non-finite numeric value: %r" % (value,))
    return result


def _sqlite_round(value, digits=0):
    """Round half away from zero, matching SQLite ROUND() semantics."""
    if value is None:
        return None
    number = _finite_float(value)
    try:
        places = int(digits)
    except (TypeError, ValueError) as exc:
        raise ExpressionError("ROUND digits must be an integer: %s" % exc)
    if not -30 <= places <= 30:
        raise ExpressionError("ROUND digits out of range: %r" % (digits,))
    factor = 10.0**places
    scaled = number * factor
    if not math.isfinite(scaled):
        raise ExpressionError("ROUND overflow: %r" % (value,))
    rounded = (
        math.floor(scaled + 0.5) if scaled >= 0 else math.ceil(scaled - 0.5)
    ) / factor
    return int(rounded) if places == 0 else rounded


_PY_FUNCS = {
    "lower": lambda s: str(s).lower() if s is not None else "",
    "upper": lambda s: str(s).upper() if s is not None else "",
    "length": lambda s: len(str(s)) if s is not None else 0,
    "abs": abs,
    "round": _sqlite_round,
    "coalesce": lambda *args: next((a for a in args if a is not None), None),
    "str": lambda v: "" if v is None else str(v),
    "int": lambda v: int(v) if v is not None else 0,
    "float": lambda v: _finite_float(v) if v is not None else 0.0,
    "concat": lambda *args: "".join("" if a is None else str(a) for a in args),
    "like": lambda s, p: bool(
        re.match(
            "^" + re.escape(str(p)).replace("%", ".*").replace("_", ".") + "$",
            "" if s is None else str(s),
            re.IGNORECASE,
        )
    ),
}


def _sql_quote(value):
    """Quote a literal for SQLite."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ExpressionError("Non-finite numeric literal: %r" % (value,))
        return repr(value)
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _sql_ident(name):
    """Quote an attribute/column name for SQLite."""
    return '"' + str(name).replace('"', '""') + '"'


# (min positional args, max positional args) for whitelisted functions
_FUNC_ARITY = {
    "lower": (1, 1),
    "upper": (1, 1),
    "length": (1, 1),
    "abs": (1, 1),
    "round": (1, 2),
    "coalesce": (1, None),
    "concat": (0, None),
    "like": (2, 2),
    "str": (1, 1),
    "int": (1, 1),
    "float": (1, 1),
}


def _check_call_arity(fname, args, keywords):
    """Validate whitelisted function calls before SQL/eval translation."""
    if keywords:
        raise ExpressionError("Keyword arguments are not supported in expressions")
    low = fname.lower()
    if low not in _FUNC_ARITY:
        raise ExpressionError("Unsupported function '%s'" % fname)
    minimum, maximum = _FUNC_ARITY[low]
    count = len(args)
    if count < minimum or (maximum is not None and count > maximum):
        raise ExpressionError(
            "Function '%s' expects %s arguments, got %d"
            % (
                fname,
                (
                    "%d" % maximum
                    if minimum == maximum
                    else "%d-%s" % (minimum, maximum)
                ),
                count,
            )
        )


_PY_KEYWORDS = set(keyword.kwlist) | {"match", "case"}
_SQL_WORDS = {"AND": "and", "OR": "or", "NOT": "not", "IN": "in", "IS": "is"}
_LIKE_RE = re.compile(
    r"([A-Za-z_][A-Za-z0-9_]*)\s+LIKE\s+('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\")",
    re.IGNORECASE,
)
_TOKEN_RE = re.compile(r"('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\")|([A-Za-z_][A-Za-z0-9_]*)")


def _field_name(ident):
    """Restore an identifier escaped because it is a Python keyword."""
    return ident[6:] if ident.startswith("__fld_") else ident


def _normalize_expression(expr):
    """Accept QGIS/SQL-style boolean expressions in the Python AST subset."""
    # LIKE 'pattern' -> like(field, 'pattern')
    expr = _LIKE_RE.sub(r"like(\1, \2)", str(expr))
    out = []
    last = 0
    for m in _TOKEN_RE.finditer(expr):
        chunk = expr[last : m.start()]
        out.append(re.sub(r"(?<![<>!=])=(?!=)", "==", chunk))
        lit, ident = m.group(1), m.group(2)
        if lit:
            out.append(lit)
        else:
            upper = ident.upper()
            if upper in _SQL_WORDS:
                out.append(_SQL_WORDS[upper])
            elif upper == "NULL":
                out.append("None")
            elif upper in ("NAN", "INF", "INFINITY"):
                raise ExpressionError(
                    "Non-finite numeric literal '%s' is not supported" % ident
                )
            elif ident in _PY_KEYWORDS:
                out.append("__fld_" + ident)
            else:
                out.append(ident)
        last = m.end()
    out.append(re.sub(r"(?<![<>!=])=(?!=)", "==", expr[last:]))
    return "".join(out)


def _parse_expression(expr):
    """Parse an expression with a safe AST subset."""
    try:
        return ast.parse(_normalize_expression(expr).strip(), mode="eval").body
    except SyntaxError as exc:
        raise ExpressionError("Cannot parse expression '%s': %s" % (expr, exc))


def _concat_sql(args):
    """Translate concat(a, b, ...) into SQLite string concatenation."""
    parts = []
    for arg in args:
        parts.append("COALESCE(CAST(%s AS TEXT), '')" % _node_to_sql(arg))
    return "(" + " || ".join(parts) + ")" if parts else "''"


def _const_value(node):
    """Return (is_constant, value) across Python 3.6 - 3.14 AST dialects."""
    if hasattr(ast, "Constant") and isinstance(node, ast.Constant):
        return True, node.value
    # Python 3.6/3.7 emit dedicated constant node types; check them only when
    # ast.Constant is absent to avoid DeprecationWarning on Python 3.8+.
    if not hasattr(ast, "Constant"):
        if isinstance(node, ast.Str):
            return True, node.s
        if isinstance(node, ast.Num):
            return True, node.n
        if isinstance(node, ast.NameConstant):
            return True, node.value
    return False, None


def _node_to_sql(node):
    """Translate one AST node into a SQLite expression."""
    is_const, value = _const_value(node)
    if is_const:
        return _sql_quote(value)
    if isinstance(node, ast.Name):
        return _sql_ident(_field_name(node.id))
    if isinstance(node, ast.BinOp) and type(node.op) in _SQL_OPS:
        return "(%s %s %s)" % (
            _node_to_sql(node.left),
            _SQL_OPS[type(node.op)],
            _node_to_sql(node.right),
        )
    if isinstance(node, ast.UnaryOp) and isinstance(
        node.op, (ast.Not, ast.USub, ast.UAdd)
    ):
        op = (
            "NOT "
            if isinstance(node.op, ast.Not)
            else ("-" if isinstance(node.op, ast.USub) else "+")
        )
        return "(%s%s)" % (op, _node_to_sql(node.operand))
    if isinstance(node, ast.BoolOp) and type(node.op) in _SQL_OPS:
        return (
            "("
            + (" %s " % _SQL_OPS[type(node.op)]).join(
                _node_to_sql(v) for v in node.values
            )
            + ")"
        )
    if isinstance(node, ast.Compare):
        left = _node_to_sql(node.left)
        clauses = []
        for op, comp in zip(node.ops, node.comparators):
            if isinstance(op, (ast.In, ast.NotIn)):
                if not isinstance(comp, (ast.List, ast.Tuple, ast.Set)):
                    raise ExpressionError("IN requires a literal list")
                items = ", ".join(_node_to_sql(e) for e in comp.elts)
                clauses.append(
                    "%s %sIN (%s)"
                    % (left, "NOT " if isinstance(op, ast.NotIn) else "", items)
                )
                left = _node_to_sql(comp)
            elif isinstance(op, (ast.Is, ast.IsNot)):
                is_const, val = _const_value(comp)
                if not (is_const and val is None):
                    raise ExpressionError("Only IS NULL / IS NOT NULL are supported")
                clauses.append(
                    "%s IS %sNULL" % (left, "NOT " if isinstance(op, ast.IsNot) else "")
                )
                left = "NULL"
            elif type(op) in _SQL_OPS:
                clauses.append(
                    "%s %s %s" % (left, _SQL_OPS[type(op)], _node_to_sql(comp))
                )
                left = _node_to_sql(comp)
            else:
                raise ExpressionError(
                    "Unsupported comparison operator: %s" % type(op).__name__
                )
        return "(" + " AND ".join(clauses) + ")"
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ExpressionError("Only plain function calls are allowed")
        fname = node.func.id.lower()
        _check_call_arity(fname, node.args, node.keywords)
        if fname == "concat":
            return _concat_sql(node.args)
        if fname in _CAST_TYPES:
            return "CAST(%s AS %s)" % (
                _node_to_sql(node.args[0]),
                _CAST_TYPES[fname],
            )
        if fname == "like":
            return "(%s LIKE %s)" % (
                _node_to_sql(node.args[0]),
                _node_to_sql(node.args[1]),
            )
        if fname in _SQL_FUNCS:
            return "%s(%s)" % (
                _SQL_FUNCS[fname],
                ", ".join(_node_to_sql(a) for a in node.args),
            )
        raise ExpressionError("Unsupported function '%s'" % fname)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return "(" + ", ".join(_node_to_sql(e) for e in node.elts) + ")"
    raise ExpressionError("Unsupported expression element: %s" % type(node).__name__)


def to_sql(expr):
    """Convert a safe expression to a SQLite WHERE fragment."""
    if expr is None or str(expr).strip() == "":
        return None
    return _node_to_sql(_parse_expression(str(expr)))


def _node_eval(node, row, tolerant=False):
    """Evaluate a safe AST node against an attribute row."""
    is_const, value = _const_value(node)
    if is_const:
        return value
    if isinstance(node, ast.Name):
        field = _field_name(node.id)
        if field not in row:
            if tolerant:
                return None
            raise ExpressionError("Unknown attribute: %s" % field)
        return row[field]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        # '+' is string concat when either operand is a string
        l, r = _node_eval(node.left, row), _node_eval(node.right, row)
        if isinstance(l, str) or isinstance(r, str):
            return ("" if l is None else str(l)) + ("" if r is None else str(r))
        return (l or 0) + (r or 0)
    if isinstance(node, ast.BinOp) and type(node.op) in _SQL_OPS:
        l, r = _node_eval(node.left, row), _node_eval(node.right, row)
        if l is None or r is None:
            return None
        try:
            if isinstance(node.op, ast.Sub):
                return l - r
            if isinstance(node.op, ast.Mult):
                return l * r
            if isinstance(node.op, ast.Div):
                return l / r
            if isinstance(node.op, ast.Mod):
                return l % r
        except (TypeError, ZeroDivisionError) as exc:
            raise ExpressionError("Arithmetic error: %s" % exc)
    if isinstance(node, ast.UnaryOp):
        v = _node_eval(node.operand, row)
        if isinstance(node.op, ast.Not):
            return not v
        if isinstance(node.op, ast.USub):
            return -v
        if isinstance(node.op, ast.UAdd):
            return +v
    if isinstance(node, ast.BoolOp):
        values = [_node_eval(v, row) for v in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.Compare):
        left = _node_eval(node.left, row)
        results = []
        for op, comp in zip(node.ops, node.comparators):
            right = _node_eval(comp, row)
            if isinstance(op, (ast.Is, ast.IsNot)):
                res = (left is None) if isinstance(op, ast.Is) else (left is not None)
            elif isinstance(op, ast.In):
                res = left in right
            elif isinstance(op, ast.NotIn):
                res = left not in right
            elif isinstance(op, ast.Eq):
                res = left == right
            elif isinstance(op, ast.NotEq):
                res = left != right
            elif isinstance(op, ast.Lt):
                res = left < right
            elif isinstance(op, ast.LtE):
                res = left <= right
            elif isinstance(op, ast.Gt):
                res = left > right
            elif isinstance(op, ast.GtE):
                res = left >= right
            else:
                raise ExpressionError("Unsupported comparison operator")
            results.append(res)
            left = right
        return all(results)
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ExpressionError("Unsupported function in expression")
        fname = node.func.id.lower()
        _check_call_arity(fname, node.args, node.keywords)
        if fname not in _PY_FUNCS:
            raise ExpressionError("Unsupported function in expression")
        # coalesce() tolerates missing attributes, matching SQL semantics
        args = [_node_eval(a, row, tolerant=(fname == "coalesce")) for a in node.args]
        try:
            return _PY_FUNCS[fname](*args)
        except ExpressionError:
            raise
        except (TypeError, ValueError, OverflowError, ArithmeticError) as exc:
            raise ExpressionError("Function '%s' failed: %s" % (fname, exc))
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [_node_eval(e, row) for e in node.elts]
    raise ExpressionError("Unsupported expression element: %s" % type(node).__name__)


def eval_expr(expr, row):
    """Evaluate a safe expression against a dict of attribute values."""
    if expr is None or str(expr).strip() == "":
        return ""
    return _node_eval(_parse_expression(str(expr)), row)


# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------


def parse_color(value, default="#000000"):
    """Normalise a colour string to #rrggbb or GRASS 'r:g:b'."""
    if value is None:
        return default
    s = str(value).strip()
    if re.match(r"^#?[0-9a-fA-F]{6}$", s):
        return "#" + s.lstrip("#").lower()
    if re.match(r"^#[0-9a-fA-F]{3}$", s):
        return "#" + "".join(c * 2 for c in s[1:]).lower()
    m = re.match(
        r"^(\d{1,3})\s*[,:]\s*(\d{1,3})\s*[,:]\s*(\d{1,3})(?:\s*[,:]\s*\d{1,3})?$", s
    )
    if m:
        return "#%02x%02x%02x" % tuple(min(255, int(x)) for x in m.groups())
    if s.lower() == "none":
        return "none"
    return s


def hex_to_rgb(value):
    s = parse_color(value)
    if s == "none" or not s:
        return (0, 0, 0)
    # GRASS named colours (e.g. "white", "black", "red") are valid style
    # values and must not crash RGB interpolation or opacity pre-blending.
    named = GRASS_LABEL_COLORS.get(str(s).lower())
    if named is not None:
        return named
    if re.match(r"^#[0-9a-fA-F]{6}$", s):
        return tuple(int(s[i : i + 2], 16) for i in (1, 3, 5))
    return (0, 0, 0)


def mix_with_white(value, opacity=0.5):
    """Approximate transparency pre-blended onto white (d.vect has no opacity)."""
    r, g, b = hex_to_rgb(value)
    o = max(0.0, min(1.0, float(opacity)))
    return "#%02x%02x%02x" % tuple(int(round(255 - (255 - c) * o)) for c in (r, g, b))


def to_grass_color(value):
    """Convert a colour to GRASS 'R:G:B' notation (or 'none'), fully supported."""
    s = parse_color(value)
    if s == "none":
        return "none"
    if re.match(r"^#[0-9a-fA-F]{6}$", s):
        r, g, b = hex_to_rgb(s)
        return "%d:%d:%d" % (r, g, b)
    return s


def nearest_grass_color(value):
    """Map a colour to the nearest named colour accepted by v.label.sa."""
    target = hex_to_rgb(value)
    return min(
        GRASS_LABEL_COLORS,
        key=lambda n: sum((a - b) ** 2 for a, b in zip(GRASS_LABEL_COLORS[n], target)),
    )


# ---------------------------------------------------------------------------
# Compilation: vector rules -> d.vect command sequence
# ---------------------------------------------------------------------------


def _merge_symbol(base, extra):
    out = dict(base or {})
    out.update(extra or {})
    return out


def _dvect_mm_to_pixels(width_mm, dpi):
    """Convert a QGIS millimetre stroke width to effective d.vect pixels.

    GRASS' PNG driver renders thick lines in even-pixel steps (1, 2, 4, 6 ...),
    while QGIS anti-aliases a millimetre width at the canvas DPI.  Plain
    ``mm * dpi / 25.4`` truncation makes GRASS strokes visibly thinner (e.g.
    0.26325 mm at 150 dpi = 1.56 px -> 1 px in GRASS).  Selecting the nearest
    drawable step keeps the rendered thickness consistent across both engines
    without altering the style specification.
    """
    px = float(width_mm) * float(dpi) / 25.4
    steps = [1.0] + [2.0 * k for k in range(1, int(px / 2) + 3)]
    return min(steps, key=lambda s: (abs(s - px), s))


def _symbol_to_dvect(
    symbol, map_name, layer=1, extra_where=None, extra_cats=None, dpi=None
):
    """Map one symbol dict to d.vect arguments (GRASS 8.6 parameter names).

    ``width`` is in pixels for d.vect.  When a symbol carries
    ``width_unit: "mm"`` (the same unit QGIS uses for line_width), it is
    converted with the active canvas DPI and snapped to the nearest drawable
    GRASS pixel step so a shared style has the same visual line weight in
    GRASS and QGIS.
    """
    sym = symbol or {}
    args = {"map": map_name, "layer": layer}
    for key in ("color", "fill_color", "label_color", "label_bgcolor", "label_bcolor"):
        if key in sym and sym[key]:
            args[key] = to_grass_color(sym[key])
    if sym.get("width") is not None:
        width = float(sym["width"])
        if str(sym.get("width_unit", "px")).lower() == "mm":
            width = _dvect_mm_to_pixels(width, dpi if dpi is not None else render_dpi())
        args["width"] = max(0.01, width)
    color_keys = (
        "width_scale",
        "size",
        "icon",
        "icon_area",
        "icon_line",
        "legend_label",
        "label_layer",
        "attribute_column",
        "label_size",
        "font",
        "encoding",
        "display",
        "type",
        "zcolor",
    )
    for key in color_keys:
        if key in sym and sym[key] is not None:
            args[key] = sym[key]
    for key in ("rgb_column", "width_column", "size_column", "rotation_column"):
        if key in sym and sym[key]:
            args[key] = sym[key]
    assert set(args).issubset(DVECT_PARAMS), "Generated unknown d.vect parameter"
    filters = []
    if extra_where:
        filters.append("(%s)" % extra_where)
    if sym.get("where"):
        filters.append("(%s)" % to_sql(sym["where"]))
    if filters:
        args["where"] = " AND ".join(filters)
    cats = []
    if extra_cats:
        cats.append(str(extra_cats))
    if sym.get("cats"):
        cats.append(str(sym["cats"]))
    if cats:
        args["cats"] = ",".join(cats)
    return args


def _category_where(attribute, value):
    """Build a SQLite WHERE for one categorized value."""
    if value is None or str(value).upper() == "NULL":
        return "%s IS NULL" % _sql_ident(attribute)
    return "%s = %s" % (_sql_ident(attribute), _sql_quote(value))


def _range_where(attribute, low, high, min_inclusive=True, max_inclusive=False):
    parts = []
    if low is not None:
        parts.append(
            "%s %s %s"
            % (_sql_ident(attribute), ">=" if min_inclusive else ">", _sql_quote(low))
        )
    if high is not None:
        parts.append(
            "%s %s %s"
            % (_sql_ident(attribute), "<=" if max_inclusive else "<", _sql_quote(high))
        )
    return " AND ".join(parts) if parts else "1=1"


def compile_vector(
    spec,
    map_name,
    layer=1,
    where=None,
    cats=None,
    scale=None,
    opacity=None,
    dry_run=False,
    run=None,
    dpi=None,
):
    """Compile a vector style spec into d.vect command dictionaries.

    Returns a list of dicts: {"module": "d.vect", "args": {...}, "label": ...}
    If `run` is a callable (e.g. grass.script.run_command), commands are also
    executed in order.
    """
    validate_spec(spec)
    renderer = spec.get("renderer", "single")
    base = spec.get("symbol", {})
    extra_where = to_sql(where) if where else None
    commands = []

    def add(symbol, label="", item_where=None, item_cats=None):
        merged_where = None
        parts = [p for p in (extra_where, item_where) if p]
        if parts:
            merged_where = " AND ".join("(%s)" % p for p in parts)
        sym = _merge_symbol(base, symbol)
        if opacity is not None:
            for key in (
                "color",
                "fill_color",
                "label_color",
                "label_bgcolor",
                "label_bcolor",
            ):
                if key in sym and sym[key] and sym[key] != "none":
                    sym[key] = mix_with_white(sym[key], opacity)
        args = _symbol_to_dvect(
            sym,
            map_name,
            layer=layer,
            extra_where=merged_where,
            extra_cats=item_cats or cats,
            dpi=dpi,
        )
        commands.append({"module": "d.vect", "args": args, "label": label})

    if renderer == "single":
        add({}, spec.get("name", "single symbol"))

    elif renderer == "categorized":
        attr = spec["attribute"]
        ident = _sql_ident(attr)
        if spec.get("include_other"):
            # QGIS' categorized renderer has an explicit "all other values"
            # class; without this complement rule unmatched features (e.g.
            # the 22 non-town ZIP areas) render as transparent in GRASS.
            # Draw the complement FIRST as a base fill: d.vect draws opaque
            # polygons, so drawing it last would paint over every category.
            others = ["%s IS NULL" % ident]
            for item in spec["categories"]:
                val = item.get("value")
                if val is not None and str(val).upper() != "NULL":
                    others.append("%s != %s" % (ident, _sql_quote(val)))
            other_label = base.get("other_label") or spec.get("other_label") or "Other"
            add({}, other_label, " OR ".join(others))
        for item in spec["categories"]:
            add(
                item.get("symbol"),
                item.get("label", str(item.get("value"))),
                _category_where(attr, item.get("value")),
            )

    elif renderer == "graduated":
        attr = spec["attribute"]
        inc_min = bool(spec.get("min_inclusive", True))
        inc_max = bool(spec.get("max_inclusive", False))
        for item in spec["ranges"]:
            add(
                item.get("symbol"),
                item.get("label", ""),
                _range_where(attr, item.get("min"), item.get("max"), inc_min, inc_max),
            )

    elif renderer == "rule-based":
        else_item = None
        active_rules = []
        for item in spec["rules"]:
            if item.get("else"):
                else_item = item
                continue
            expr = item.get("expression")
            if not expr:
                continue
            if scale is not None:
                lo = item.get("min_scale")
                hi = item.get("max_scale")
                if lo is not None and scale < float(lo):
                    continue
                if hi is not None and scale > float(hi):
                    continue
            active_rules.append(item)
            add(item.get("symbol"), item.get("label", expr or ""), to_sql(expr))
        if else_item is not None:
            # Exclude features matched by earlier rules so the else branch
            # behaves like QGIS' rule renderer.
            exclusions = []
            for item in active_rules:
                sql = to_sql(item.get("expression"))
                if sql:
                    exclusions.append("NOT (%s)" % sql)
            else_where = " AND ".join(exclusions) if exclusions else None
            add(else_item.get("symbol"), else_item.get("label", "else"), else_where)

    if run is not None and not dry_run:
        for cmd in commands:
            run(cmd["module"], **cmd["args"])
    return commands


# ---------------------------------------------------------------------------
# Compilation: raster style -> r.colors rules + d.rast command
# ---------------------------------------------------------------------------


def _color_rule_key(value):
    """Canonical de-duplication key for r.colors rule values."""
    try:
        return ("num", float(value))
    except (TypeError, ValueError):
        return ("str", str(value))


def _raster_color(item):
    """Resolve a colour for one raster colour entry consistently.

    ``compile_raster`` accepts either ``color`` or ``symbol.fill_color``;
    legend and QML/SLD exporters must use the exact same resolution.
    """
    sym = (item or {}).get("symbol") or {}
    return parse_color(
        sym.get("fill_color")
        or sym.get("color")
        or (item or {}).get("color")
        or "#000000"
    )


def _category_value(raw):
    """Normalise a category value from ``r.category`` for lookup/de-duplication."""
    try:
        num = float(raw)
        return int(num) if num.is_integer() else num
    except (TypeError, ValueError):
        return str(raw).strip()


def _category_labels(categories):
    """Parse ``r.category`` lines or a dict into ``{value: label}``."""
    if not categories:
        return {}
    if isinstance(categories, dict):
        return {_category_value(k): str(v or "") for k, v in categories.items()}
    labels = {}
    for line in categories:
        parts = str(line).strip().split("\t")
        if not parts or not parts[0].strip():
            continue
        labels[_category_value(parts[0])] = parts[1].strip() if len(parts) > 1 else ""
    return labels


def raster_category_labels(map_name, gs=None):
    """Read the ``value<TAB>label`` categories of a raster via ``r.category``."""
    if not map_name or gs is None:
        return {}
    try:
        text = gs.read_command("r.category", map=map_name, quiet=True)
    except Exception as exc:
        gs.warning("Could not read category labels of <%s>: %s" % (map_name, exc))
        return {}
    return _category_labels((text or "").splitlines())


def expand_categorical_rules(rules, default_color, categories):
    """Explicitly assign ``default_color`` to every unmapped class value.

    GRASS' ``r.colors`` applies ``default`` only outside the min/max range of
    the rules file; values lying between defined stops are linearly
    interpolated.  For categorical rasters (e.g. nc_landuse with 15 classes
    where only 9 are styled) this paints unmapped classes with interpolated
    colours instead of ``default_color``.  Emitting an explicit rule per
    category from ``r.category`` reproduces QGIS' paletted renderer.
    """
    if not default_color or not rules:
        return list(rules)
    known = set(_color_rule_key(v) for v, _, _ in rules)
    out = list(rules)
    for raw in categories or []:
        value = str(raw).strip().split("\t")[0].strip()
        if not value:
            continue
        try:
            num = float(value)
            value = int(num) if num.is_integer() else num
        except ValueError:
            pass
        key = _color_rule_key(value)
        if key in known:
            continue
        known.add(key)
        out.append((value, parse_color(default_color), ""))
    # r.colors requires rules in ascending value order; otherwise intermediate
    # values are interpolated against the wrong neighbours.
    keyed = []
    for value, color, label in out:
        try:
            keyed.append((float(value), value, color, label))
        except (TypeError, ValueError):
            keyed.append((float("inf"), value, color, label))
    keyed.sort(key=lambda row: row[0])
    return [(v, c, l) for _, v, c, l in keyed]


def compile_raster(spec, map_name, opacity=None, dry_run=False, run=None, gs=None):
    """Compile a raster style spec into colour rules and d.rast command(s).

    Set ``raster.categorical: true`` for discrete class rasters so unmapped
    categories get ``default_color`` instead of interpolated ramp colours
    (requires ``gs`` to query ``r.category``).
    """
    validate_spec(spec)
    raster = spec.get("raster", {})
    entries = raster.get("colors") or spec.get("ranges") or []
    rules = []
    for item in entries:
        value = item.get("value")
        if value is None:
            value = item.get("min")
        if value is None:
            continue
        rules.append((value, _raster_color(item), item.get("label", "")))
    if not rules and isinstance(spec.get("symbol"), dict):
        c = parse_color(spec["symbol"].get("fill_color") or spec["symbol"].get("color"))
        rules.append((0, c, spec.get("name", "")))

    if opacity is not None:
        rules = [(v, mix_with_white(c, opacity), l) for v, c, l in rules]
    default_color = raster.get("default_color") or spec.get("default_color")
    if default_color:
        default_color = parse_color(default_color)
        if opacity is not None:
            default_color = mix_with_white(default_color, opacity)
    if raster.get("categorical") and default_color and gs is not None:
        try:
            text = gs.read_command("r.category", map=map_name, quiet=True)
            cats = [ln for ln in text.splitlines() if ln.strip()]
        except Exception as exc:
            gs.warning("Could not read category labels of <%s>: %s" % (map_name, exc))
            cats = []
        rules = expand_categorical_rules(rules, default_color, cats)
    commands = [
        {"module": "d.rast", "args": {"map": map_name}, "label": spec.get("name", "")}
    ]
    if run is not None and not dry_run:
        for cmd in commands:
            run(cmd["module"], **cmd["args"])
    return {"rules": rules, "commands": commands, "default_color": default_color}


def write_color_rules(rules, path, default_color=None):
    """Write an r.colors-compatible rules file: value R:G:B [label].

    An optional ``default_color`` emits a ``default R:G:B`` rule so unlisted
    raster categories (e.g. the 11 unmapped classes in nc_landuse) get a
    predictable fill instead of GRASS's built-in grey ramp.
    """
    ordered = []
    for value, color, label in rules:
        try:
            ordered.append((float(value), value, color, label))
        except (TypeError, ValueError):
            ordered.append((float("inf"), value, color, label))
    ordered.sort(key=lambda row: row[0])
    with open(path, "w", encoding="utf-8") as fh:
        for _, value, color, label in ordered:
            line = "%s %s" % (value, to_grass_color(color))
            if label:
                line += " # %s" % label
            fh.write(line + "\n")
        if default_color:
            fh.write("default %s\n" % to_grass_color(parse_color(default_color)))
    return path


# ---------------------------------------------------------------------------
# Compilation: label spec -> expression column + v.label.sa / d.labels
# ---------------------------------------------------------------------------


def apply_label_style(path, spec):
    """Inject label colour / background / border into a GRASS paint-label file.

    GRASS 8.6's v.label and v.label.sa do not always forward their colour
    options into the generated paint-label file (or overwrite them with
    defaults). Normalising the block-style file in place makes the style
    specification authoritative for both placement strategies.
    """
    label = (spec or {}).get("label", {})
    override = {}
    for key in ("color", "background", "border", "hcolor"):
        val = label.get(key)
        if val:
            override[key] = (
                "none" if str(val).lower() == "none" else nearest_grass_color(val)
            )
    for key in ("opaque", "hwidth"):
        if label.get(key) is not None:
            override[key] = label[key]
    if not override or not path or not os.path.isfile(path):
        return path
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    lines = []
    for line in text.splitlines():
        matched = False
        for key, value in override.items():
            if line.startswith(key + ":"):
                lines.append("%s: %s" % (key, value))
                matched = True
                break
        if not matched:
            lines.append(line)
    # Add any override keys missing from every block (e.g. opaque=).
    present = set(line.split(":", 1)[0].strip() for line in lines if ":" in line)
    missing = [k for k in override if k not in present]
    if missing:
        out = []
        for line in lines:
            out.append(line)
            if not line.strip():
                for key in missing:
                    out.append("%s: %s" % (key, override[key]))
        lines = out
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def label_size_map_units(size_px, gs):
    """Convert a desired pixel label height to v.label.sa map units.

    v.label.sa's ``size`` is expressed in map units, which makes it hard to
    pick a legible font size on regional datasets. Using the active headless
    canvas height (or a 80 px reference when no canvas is present) gives a
    predictable on-screen size.
    """
    try:
        reg = gs.region()
        height = float(reg["n"]) - float(reg["s"])
    except (KeyError, TypeError, ValueError, AttributeError):
        height = 0.0
    if height <= 0:
        return float(size_px) * 100.0
    canvas = render_canvas_size()
    canvas_h = float(canvas[1]) if canvas else 80.0
    return float(size_px) * height / canvas_h


def compile_label(
    spec,
    map_name,
    column=None,
    expression=None,
    where=None,
    scale=None,
    font=None,
    labels=None,
    size=None,
    dry_run=False,
    run=None,
):
    """Compile a label specification into GRASS labelling commands.

    v.label.sa (GRASS 8.6) has no where/priority parameter and requires font=,
    so conditional display is handled by generating NULL label text via SQL
    CASE WHEN in d.style.label.py, and colour must be a GRASS named colour.
    Text colour, halo/background, border and opaque box are forwarded to
    v.label.sa so labels stay legible on dark polygon fills.
    """
    label = spec.get("label", {}) if isinstance(spec, dict) else {}
    expr = expression or label.get("expression")
    sql_expr = to_sql(expr) if expr else None
    cond = where or label.get("where")
    cond_sql = to_sql(cond) if cond else None
    if scale is not None:
        lo = label.get("min_scale")
        hi = label.get("max_scale")
        if (lo is not None and scale < float(lo)) or (
            hi is not None and scale > float(hi)
        ):
            return {
                "expression": expr,
                "sql_expression": sql_expr,
                "column": column,
                "where": cond_sql,
                "commands": [],
            }
    label_file = labels or "d.style_labels"
    lab_args = {
        "map": map_name,
        "column": column or "",
        "labels": label_file,
        "font": font or label.get("font") or "romans",
    }
    if size is not None:
        lab_args["size"] = size
    for src in ("color", "background", "border", "hcolor"):
        val = label.get(src)
        if val:
            lab_args[src] = (
                "none" if str(val).lower() == "none" else nearest_grass_color(val)
            )
    for src in ("opaque", "hwidth"):
        if label.get(src) is not None:
            lab_args[src] = label[src]
    commands = [
        {"module": "v.label.sa", "args": lab_args, "label": "label placement"},
        {"module": "d.labels", "args": {"labels": label_file}, "label": "draw labels"},
    ]
    if run is not None and not dry_run:
        for cmd in commands:
            run(cmd["module"], **cmd["args"])
    return {
        "expression": expr,
        "sql_expression": sql_expr,
        "column": column,
        "where": cond_sql,
        "commands": commands,
    }


# ---------------------------------------------------------------------------
# Legend entries derived from the active style
# ---------------------------------------------------------------------------


def legend_entries(spec, categories=None):
    """Derive legend entries (label, colour, symbol) from a style spec.

    Raster colour ramps take precedence over the vector renderer so that a
    ``renderer: single`` raster specification still exposes every colour stop
    to d.legend.auto (instead of collapsing to one generic entry).

    For ``raster.categorical`` specs, ``categories`` (from ``r.category`` via
    :func:`raster_category_labels`) supplies the real class names of unmapped
    values, so each category gets its own named legend row with
    ``default_color`` instead of a single generic "Other" row.
    """
    cat_labels = _category_labels(categories)
    spec = spec or {}
    renderer = spec.get("renderer", "single")
    base = spec.get("symbol", {})
    out = []
    raster = spec.get("raster") or {}
    raster_colors = raster.get("colors")
    if raster_colors:
        if str(raster.get("legend_style", "")).lower() == "ramp":
            # Continuous ramps (e.g. elevation) are interpolated by r.colors;
            # show a continuous gradient bar with end labels like QGIS.
            stops = []
            for item in raster_colors:
                value = item.get("value")
                if value is None:
                    value = item.get("min")
                stops.append(
                    {
                        "value": value,
                        "color": _raster_color(item),
                        "label": item.get("label", ""),
                    }
                )
            stops.sort(key=lambda s: _color_rule_key(s["value"]))
            return [
                {
                    "kind": "ramp",
                    "label": spec.get("name", ""),
                    "color": stops[0]["color"],
                    "stops": stops,
                    "symbol": {},
                }
            ]
        styled = set()
        for item in raster_colors:
            value = item.get("value")
            if value is None:
                value = item.get("min")
            styled.add(_color_rule_key(_category_value(value)))
            label = item.get("label")
            if not label:
                label = cat_labels.get(_category_value(value)) or (
                    str(value) if value is not None else "Other"
                )
            out.append(
                {
                    "label": label,
                    "color": _raster_color(item),
                    "value": value,
                    "symbol": {},
                    "kind": "fill",
                }
            )
        default_color = raster.get("default_color") or spec.get("default_color")
        if default_color and raster.get("categorical") and cat_labels:
            for key, cat_label in sorted(
                cat_labels.items(), key=lambda kv: _color_rule_key(kv[0])
            ):
                if _color_rule_key(key) in styled:
                    continue
                styled.add(_color_rule_key(key))
                out.append(
                    {
                        "label": cat_label or "Other (%s)" % key,
                        "color": parse_color(default_color),
                        "value": key,
                        "symbol": {},
                        "kind": "fill",
                    }
                )
        elif default_color:
            out.append(
                {
                    "label": "Other",
                    "color": parse_color(default_color),
                    "value": None,
                    "symbol": {},
                    "kind": "fill",
                }
            )
        out.sort(key=lambda e: _color_rule_key(_category_value(e.get("value"))))
        return out
    if renderer == "single":
        out.append(
            {
                "label": spec.get("name", "Layer"),
                "color": parse_color(
                    base.get("fill_color") or base.get("color", "#000000")
                ),
                "symbol": base,
                "kind": "fill",
            }
        )
    elif renderer == "categorized":
        for item in spec["categories"]:
            sym = _merge_symbol(base, item.get("symbol"))
            out.append(
                {
                    "label": item.get("label", str(item.get("value"))),
                    "color": parse_color(
                        sym.get("fill_color") or sym.get("color", "#000000")
                    ),
                    "symbol": sym,
                    "kind": "fill",
                }
            )
        if spec.get("include_other"):
            other_label = base.get("other_label") or spec.get("other_label") or "Other"
            out.append(
                {
                    "label": other_label,
                    "color": parse_color(
                        base.get("fill_color") or base.get("color", "#000000")
                    ),
                    "symbol": base,
                    "kind": "fill",
                }
            )
    elif renderer == "graduated":
        for item in spec["ranges"]:
            sym = _merge_symbol(base, item.get("symbol"))
            label = item.get("label") or "%s - %s" % (item.get("min"), item.get("max"))
            out.append(
                {
                    "label": label,
                    "color": parse_color(
                        sym.get("fill_color") or sym.get("color", "#000000")
                    ),
                    "symbol": sym,
                    "kind": "fill",
                }
            )
    elif renderer == "rule-based":
        for item in spec["rules"]:
            sym = _merge_symbol(base, item.get("symbol"))
            is_line = not sym.get("fill_color") and (
                "width" in sym or "line_color" in sym
            )
            out.append(
                {
                    "label": item.get("label", item.get("expression", "else")),
                    "color": parse_color(
                        sym.get("fill_color") or sym.get("color", "#000000")
                    ),
                    "symbol": sym,
                    "kind": "line" if is_line else "fill",
                }
            )
    return out


def legend_entries_merged(specs, categories=None):
    """Merge legend entries of a main style and optional overlay styles.

    The main style may declare ``legend.subgroup`` (a string or list of
    strings) for bold subgroup headings beneath the legend title, mirroring
    QGIS' layer / band headings.  Each additional style contributes a group
    heading (its legend.title or name) followed by its own entries.
    ``categories`` applies to the first (main) raster style.
    """
    out = []
    for idx, spec in enumerate(specs or []):
        if idx > 0:
            group = (spec.get("legend") or {}).get("title") or spec.get("name")
            if group:
                out.append(
                    {"kind": "group", "label": group, "color": "#000000", "symbol": {}}
                )
        else:
            subgroup = (spec.get("legend") or {}).get("subgroup")
            if subgroup:
                labels = subgroup if isinstance(subgroup, (list, tuple)) else [subgroup]
                for label in labels:
                    if label:
                        out.append(
                            {
                                "kind": "subgroup",
                                "label": str(label),
                                "color": "#000000",
                                "symbol": {},
                            }
                        )
        out.extend(legend_entries(spec, categories if idx == 0 else None))
    return out


def legend_to_psmap(entries, title="Legend"):
    """Render derived legend entries as a valid ps.map custom legend block.

    GRASS 8.6 ps.map has no 'legend' instruction; custom legends are built
    from 'rectangle' (colour swatches) and 'text' (title and labels).
    """
    lines = ["text 2%% 5%% %s" % title, "  fontsize 14", "  end"]
    y = 8.0
    for entry in entries:
        label = str(entry["label"]).replace("\n", " ")
        if entry.get("kind") in ("group", "subgroup"):
            lines.extend(
                [
                    "text 2%% %g%% %s" % (y, label),
                    "  fontsize 12",
                    "  end",
                ]
            )
            y += 2.5
            continue
        color = parse_color(entry["color"])
        lines.extend(
            [
                "rectangle 2%% %g%% 4%% %g%%" % (y, y + 1.5),
                "  fcolor %s" % color,
                "  color 0:0:0",
                "  end",
                "text 5%% %g%% %s" % (y, label),
                "  fontsize 10",
                "  end",
            ]
        )
        y += 2.5
    return "\n".join(lines) + "\n"


def _png_font(size, bold=False):
    """Load a readable TrueType font for PNG legend annotations."""
    from PIL import ImageFont

    candidates = (
        (
            r"C:/Windows/Fonts/msyhbd.ttc",
            r"C:/Windows/Fonts/arialbd.ttf",
            r"C:/Windows/Fonts/msyh.ttc",
            r"C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        )
        if bold
        else (
            r"C:/Windows/Fonts/msyh.ttc",
            r"C:/Windows/Fonts/arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        )
    )
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _png_anchor(position, box_w, box_h, width, height, margin):
    """Resolve a named corner or (x%, y%) tuple into top-left pixel coordinates."""
    corners = {
        "upper_left": (margin, margin),
        "upper_right": (width - box_w - margin, margin),
        "lower_left": (margin, height - box_h - margin),
        "lower_right": (width - box_w - margin, height - box_h - margin),
    }
    if isinstance(position, str) and position in corners:
        x, y = corners[position]
    elif isinstance(position, (tuple, list)) and len(position) == 2:
        x = width * float(position[0]) / 100.0
        y = height * float(position[1]) / 100.0
    else:
        x, y = corners["upper_right"]
    return (
        int(max(margin, min(x, width - box_w - margin))),
        int(max(margin, min(y, height - box_h - margin))),
    )


def _ramp_color_at(stops, frac):
    """Interpolate a vertical gradient bar colour from ramp stops."""
    stops = stops if isinstance(stops, (list, tuple)) else []
    parsed = []
    for s in stops:
        if not isinstance(s, dict) or s.get("value") is None:
            continue
        try:
            parsed.append((float(s["value"]), s))
        except (TypeError, ValueError):
            continue
    parsed.sort(key=lambda pair: pair[0])
    ordered = [s for _v, s in parsed]
    if not ordered:
        first = stops[0] if stops and isinstance(stops[0], dict) else None
        if first and first.get("color"):
            try:
                return hex_to_rgb(first["color"])
            except StyleError:
                pass
        return (0, 0, 0)
    lo, hi = parsed[0][0], parsed[-1][0]
    try:
        frac = float(frac)
        if not math.isfinite(frac):
            frac = 0.0
    except (TypeError, ValueError):
        frac = 0.0
    target = lo + (hi - lo) * frac
    if target <= lo:
        return hex_to_rgb(ordered[0]["color"])
    if target >= hi:
        return hex_to_rgb(ordered[-1]["color"])
    for a, b in zip(ordered, ordered[1:]):
        va, vb = float(a["value"]), float(b["value"])
        if va <= target <= vb and vb > va:
            t = (target - va) / (vb - va)
            ca, cb = hex_to_rgb(a["color"]), hex_to_rgb(b["color"])
            return tuple(int(round(ca[i] + (cb[i] - ca[i]) * t)) for i in range(3))
    return hex_to_rgb(ordered[-1]["color"])


def draw_legend_on_png(
    path,
    entries,
    title="Legend",
    position="upper_right",
    map_title=None,
    scalebar=None,
    north=False,
    scalebar_title="",
    dpi=None,
):
    """Draw legend, title banner, scale bar and north arrow on a headless PNG.

    GRASS' PNG driver has no native cartographic legend overlay for d.* modules.
    This helper annotates the finished PNG canvas directly (using PIL, which is
    bundled with the GRASS Python environment) so a rendered map is self-
    explanatory. ``entries`` is the list returned by :func:`legend_entries`.

    ``scalebar`` may be ``{"distance": 5000, "map_width": 21000, "unit": "m"}``
    (distance and map_width in map units, rendered across the canvas width).
    ``north`` may be False, True (lower_right) or a corner name.
    """
    from PIL import Image, ImageDraw

    im = Image.open(path).convert("RGBA")
    width, height = im.size
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    margin = max(12, int(width * 0.018))
    f_title = _png_font(max(18, int(width * 0.020)), bold=True)
    f_head = _png_font(max(15, int(width * 0.016)), bold=True)
    f_sub = _png_font(max(13, int(width * 0.0145)), bold=True)
    f_body = _png_font(max(13, int(width * 0.0135)))
    f_small = _png_font(max(11, int(width * 0.011)))

    # Full-bleed opaque banner: QGIS' layout banner has no margins or
    # transparency (translucent banners let dark map fills bleed through).
    top_offset = 0
    if map_title:
        banner_h = int(height * 0.064)
        d.rectangle([0, 0, width, banner_h], fill=(27, 42, 65, 255))
        d.text(
            (int(width * 0.025), int(banner_h * 0.20)),
            str(map_title),
            font=f_title,
            fill=(255, 255, 255, 255),
        )
        top_offset = banner_h

    # Legend card supporting fill swatches, line strokes, group headings and
    # continuous colour ramps (matching QGIS' multi-layer print layout legend).
    entries = list(entries or [])
    dpi = dpi if dpi is not None else render_dpi()
    if entries:
        pad = int(width * 0.012)
        swatch_w = max(18, int(width * 0.018))
        swatch_h = max(14, int(width * 0.014))
        row_h = max(swatch_h + 10, int(height * 0.031))
        gap = int(width * 0.008)
        group_h = max(18, int(height * 0.026))
        ramp_h = max(swatch_h * 3, int(height * 0.075))

        def _entry_height(entry):
            kind = entry.get("kind", "fill")
            if kind == "group":
                return group_h
            if kind == "subgroup":
                return max(15, int(group_h * 0.85))
            if kind == "ramp":
                return ramp_h - 8
            return row_h

        max_label = 0
        for entry in entries:
            label = str(entry.get("label", ""))
            kind = entry.get("kind")
            font = (
                f_head if kind == "group" else (f_sub if kind == "subgroup" else f_body)
            )
            box = d.textbbox((0, 0), label, font=font)
            max_label = max(max_label, box[2] - box[0])
        title_box = d.textbbox((0, 0), str(title), font=f_head)
        box_w = min(
            int(width * 0.46),
            max(max_label, title_box[2] - title_box[0]) + swatch_w + gap * 3 + pad * 2,
        )
        box_h = pad * 2 + int(height * 0.030) + sum(_entry_height(e) for e in entries)
        # Many categorical classes (e.g. 15 land-cover types): compress row
        # spacing and body font so the legend card never overflows the canvas.
        avail_h = height - top_offset - 2 * margin
        if box_h > avail_h and box_h > 0:
            scale = max(0.45, float(avail_h) / box_h)
            row_h = max(12, int(row_h * scale))
            group_h = max(13, int(group_h * scale))
            ramp_h = max(24, int(ramp_h * scale))
            f_body = _png_font(max(10, int(f_body.size * scale)))
            box_h = min(
                avail_h,
                pad * 2 + int(height * 0.030) + sum(_entry_height(e) for e in entries),
            )
        x, y = _png_anchor(position, box_w, box_h, width, height, margin)
        y = max(y, top_offset + margin if top_offset else margin)
        d.rectangle(
            [x, y, x + box_w, y + box_h],
            fill=(255, 255, 255, 246),
            outline=(199, 210, 224, 255),
            width=1,
        )
        d.text(
            (x + pad, y + pad * 0.75), str(title), font=f_head, fill=(27, 42, 65, 255)
        )
        line_y = y + pad + int(height * 0.028)
        for entry in entries:
            kind = entry.get("kind", "fill")
            sym = entry.get("symbol") or {}
            rgb = hex_to_rgb(parse_color(entry.get("color", "#000000")))
            label = str(entry.get("label", ""))
            if kind in ("group", "subgroup"):
                font = f_head if kind == "group" else f_sub
                d.text((x + pad, line_y + 2), label, font=font, fill=(27, 42, 65, 255))
                line_y += _entry_height(entry)
                continue
            if kind == "ramp":
                stops = sorted(
                    [
                        s
                        for s in (entry.get("stops") or [])
                        if s.get("value") is not None
                    ],
                    key=lambda s: _color_rule_key(s["value"]),
                )
                ramp_w = max(20, int(swatch_w * 1.1))
                dh = _entry_height(entry)
                if stops:
                    for row in range(dh):
                        frac = 1.0 - row / max(1, dh - 1)
                        c = _ramp_color_at(stops, frac)
                        d.line(
                            [(x + pad, line_y + row), (x + pad + ramp_w, line_y + row)],
                            fill=c + (255,),
                        )
                    d.rectangle(
                        [x + pad, line_y, x + pad + ramp_w, line_y + dh],
                        outline=(60, 70, 85, 220),
                        width=1,
                    )
                    tx = x + pad + ramp_w + gap
                    top, bottom = stops[-1], stops[0]
                    if top.get("label"):
                        d.text(
                            (tx, line_y),
                            str(top["label"]),
                            font=f_body,
                            fill=(30, 42, 58, 255),
                        )
                    if bottom.get("label"):
                        bb = d.textbbox((0, 0), str(bottom["label"]), font=f_body)
                        d.text(
                            (tx, line_y + dh - (bb[3] - bb[1]) - 2),
                            str(bottom["label"]),
                            font=f_body,
                            fill=(30, 42, 58, 255),
                        )
                line_y += dh
                continue
            if kind == "line":
                lw = float(sym.get("width", 1.0))
                if str(sym.get("width_unit", "px")).lower() == "mm":
                    lw = lw * dpi / 25.4
                lw = max(2, int(round(lw)))
                ly = line_y + row_h // 2
                d.line(
                    [(x + pad, ly), (x + pad + swatch_w, ly)],
                    fill=rgb + (255,),
                    width=lw,
                )
            else:
                sx, sy = x + pad, line_y + (row_h - swatch_h) // 2
                d.rectangle(
                    [sx, sy, sx + swatch_w, sy + swatch_h],
                    fill=rgb + (255,),
                    outline=(60, 70, 85, 220),
                    width=1,
                )
            if len(label) > 48:
                label = label[:47] + "…"
            d.text(
                (x + pad + swatch_w + gap, line_y + (row_h - f_body.size) // 2 - 2),
                label,
                font=f_body,
                fill=(30, 42, 58, 255),
            )
            line_y += row_h

    # Four-segment scale bar with quartile ticks (QGIS layout style).
    if scalebar and isinstance(scalebar, dict):
        distance = float(scalebar.get("distance", 0))
        map_width = float(scalebar.get("map_width", 0))
        unit = str(scalebar.get("unit", "m"))
        if distance > 0 and map_width > 0:
            bar_w = max(60, int(width * distance / map_width))
            bar_h = max(7, int(height * 0.009))
            sb_w = max(bar_w + 60, int(width * 0.14))
            title_h = int(height * 0.024) if scalebar_title else 0
            sb_h = title_h + bar_h + int(height * 0.030)
            sx, sy = _png_anchor(
                scalebar.get("at", "lower_left"), sb_w, sb_h, width, height, margin
            )
            d.rectangle([sx, sy, sx + sb_w, sy + sb_h], fill=(255, 255, 255, 240))
            if scalebar_title:
                d.text(
                    (sx + 4, sy + 2),
                    str(scalebar_title),
                    font=f_small,
                    fill=(27, 42, 65, 255),
                )
            by = sy + title_h + 2
            seg = bar_w // 4
            for k in range(4):
                d.rectangle(
                    [sx + k * seg, by, sx + (k + 1) * seg, by + bar_h],
                    fill=(27, 42, 65, 255) if k % 2 == 0 else (255, 255, 255, 255),
                    outline=(27, 42, 65, 255),
                    width=1,
                )
            for k in range(5):
                val = distance * k / 4.0
                txt = format(int(round(val)), ",") if val >= 1000 else "%g" % val
                if k == 4:
                    txt += " " + unit
                tw = d.textbbox((0, 0), txt, font=f_small)[2]
                if k == 4:
                    tx = sx + sb_w - tw - 4
                else:
                    tx = sx + int(bar_w * k / 4.0) - tw // 2
                d.text(
                    (max(sx - 4, min(tx, sx + sb_w - tw - 2)), by + bar_h + 2),
                    txt,
                    font=f_small,
                    fill=(27, 42, 65, 255),
                )

    # Hollow double-outline north arrow (QGIS NorthArrow_04 style).
    if north:
        corner = north if isinstance(north, str) else "lower_right"
        na_w, na_h = max(42, int(width * 0.045)), max(58, int(height * 0.08))
        nx, ny = _png_anchor(corner, na_w, na_h, width, height, margin)
        cx = nx + na_w // 2
        tip = ny + int(na_h * 0.06)
        waist = ny + int(na_h * 0.50)
        bottom = ny + int(na_h * 0.96)
        half = na_w // 2 - 2
        outer = [
            (cx, tip),
            (cx + half, bottom),
            (cx, waist + int(na_h * 0.16)),
            (cx - half, bottom),
        ]
        d.polygon(outer, fill=(255, 255, 255, 255))
        d.line(outer + [outer[0]], fill=(27, 42, 65, 255), width=2)
        d.line(
            [(cx, tip + int(na_h * 0.16)), (cx, waist)], fill=(27, 42, 65, 255), width=1
        )

    out = Image.alpha_composite(im, overlay).convert("RGB")
    out.save(path, "PNG", optimize=True)
    return path


# ---------------------------------------------------------------------------
# QGIS QML <-> d.style specification
# ---------------------------------------------------------------------------


def _qml_color(props, key, default="#000000"):
    val = props.get(key)
    if not val:
        return default
    parts = [p.strip() for p in str(val).split(",")]
    if len(parts) >= 3:
        try:
            return "#%02x%02x%02x" % tuple(min(255, int(float(p))) for p in parts[:3])
        except ValueError:
            return default
    return parse_color(val, default)


def _qml_symbol(symbol_el):
    """Extract a d.style symbol dict from a QGIS <symbol> element."""
    sym = {}
    for layer in symbol_el.findall("layer"):
        props = {}
        for prop in layer.findall("prop"):
            props[prop.get("k")] = prop.get("v")
        cls = layer.get("class", "")
        if "fill_color" not in sym and "color" in props:
            sym["fill_color" if "Fill" in cls else "color"] = _qml_color(props, "color")
        if "color" in props and "Fill" not in cls:
            sym["color"] = _qml_color(props, "color")
        if "line_color" in props:
            sym["color"] = _qml_color(props, "line_color")
        if "outline_color" in props:
            sym["color"] = _qml_color(props, "outline_color")
        if "outline_width" in props or "line_width" in props:
            try:
                sym["width"] = float(
                    props.get("outline_width", props.get("line_width"))
                )
                unit = props.get("outline_width_unit", props.get("line_width_unit"))
                if unit == "MM":
                    sym["width_unit"] = "mm"
            except (ValueError, TypeError):
                pass
        if "size" in props:
            try:
                sym["size"] = float(props["size"])
            except ValueError:
                pass
        if "name" in props:
            sym["icon"] = props["name"]
    return sym


def qml_to_spec(path):
    """Convert a QGIS QML layer style file into a d.style specification."""
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError) as exc:
        raise StyleError("Invalid QML file %r: %s" % (path, exc))
    root = tree.getroot()
    # QGIS raster layer styles store <colorramp> or <colorPalette> inside <pipe>.
    ramp = (
        root
        if root.tag == "colorramp"
        else root.find("colorramp") or root.find("./pipe/rasterrenderer/colorramp")
    )
    palette = root.find("./pipe/rasterrenderer/colorPalette")
    if ramp is not None:
        stops = ramp.findall("./stops/color")
        colors = []
        for i, st in enumerate(stops):
            pos = float(st.get("pos", i / float(max(1, len(stops) - 1))))
            raw = st.get("dstyle_value")
            if raw is not None:
                try:
                    num = float(raw)
                    value = int(num) if num.is_integer() else num
                except ValueError:
                    value = raw
            else:
                value = round(pos * 100.0, 6)
            entry = {"value": value, "color": st.get("name", "#000000")}
            label = st.get("dstyle_label") or st.get("label")
            if label:
                entry["label"] = label
            colors.append(entry)
        spec = {
            "version": SPEC_VERSION,
            "name": os.path.splitext(os.path.basename(path))[0],
            "renderer": "single",
            "raster": {"colors": colors},
        }
        default_color = _qml_raster_default_color(root)
        if default_color:
            spec["raster"]["default_color"] = default_color
        validate_spec(spec)
        return spec
    if palette is not None:
        colors = []
        for i, pe in enumerate(palette.findall("paletteEntry")):
            try:
                val = float(pe.get("value", i))
                val = int(val) if val.is_integer() else val
            except (TypeError, ValueError):
                val = pe.get("value", i)
            entry = {"value": val, "color": pe.get("color", "#000000")}
            if pe.get("label"):
                entry["label"] = pe.get("label")
            colors.append(entry)
        spec = {
            "version": SPEC_VERSION,
            "name": os.path.splitext(os.path.basename(path))[0],
            "renderer": "single",
            "raster": {"categorical": True, "colors": colors},
        }
        validate_spec(spec)
        return spec
    shader = root.find("./pipe/rasterrenderer/rastershader/colorrampshader")
    if shader is not None:
        # Native QGIS singleband pseudocolor QML stores its stops as <item>
        # elements inside <rastershader>/<colorrampshader>, not <colorramp>.
        colors = []
        for i, it in enumerate(shader.findall("item")):
            try:
                num = float(it.get("value", i))
                value = int(num) if num.is_integer() else num
            except (TypeError, ValueError):
                value = it.get("value", i)
            entry = {"value": value, "color": it.get("color", "#000000")}
            if it.get("label"):
                entry["label"] = it.get("label")
            colors.append(entry)
        spec = {
            "version": SPEC_VERSION,
            "name": os.path.splitext(os.path.basename(path))[0],
            "renderer": "single",
            "raster": {"colors": colors},
        }
        default_color = _qml_raster_default_color(root)
        if default_color:
            spec["raster"]["default_color"] = default_color
        validate_spec(spec)
        return spec
    renderer = root.find("renderer-v2")
    if renderer is None:
        raise StyleError("No <renderer-v2> or <colorramp> element found in QML")
    rtype = renderer.get("type", "singleSymbol")
    symbols = {}
    for sym_el in renderer.findall("./symbols/symbol"):
        symbols[sym_el.get("name")] = _qml_symbol(sym_el)
    spec = {
        "version": SPEC_VERSION,
        "name": os.path.splitext(os.path.basename(path))[0],
    }
    if rtype == "categorizedSymbol":
        spec["renderer"] = "categorized"
        spec["attribute"] = renderer.get("attr")
        cats = []
        other = None
        for cat in renderer.findall("./categories/category"):
            sym = symbols.get(cat.get("symbol"), {})
            if cat.get("value") in (None, ""):
                # QGIS stores the "all other values" class with an empty value,
                # matching NULL/unmatched features.  GRASS SQLite does not
                # match NULL with `= ''`, so representing it as a plain
                # category leaves those polygons unfilled.  Emit it as the
                # complement base symbol instead (inverse of spec_to_qml).
                other = {"label": cat.get("label", "Other"), "symbol": sym}
            else:
                cats.append(
                    {
                        "value": cat.get("value"),
                        "label": cat.get("label"),
                        "symbol": sym,
                    }
                )
        spec["categories"] = cats
        if other is not None:
            spec["include_other"] = True
            base = dict(spec.get("symbol") or {})
            base.update(other["symbol"])
            base["other_label"] = other["label"]
            spec["symbol"] = base
    elif rtype == "graduatedSymbol":
        spec["renderer"] = "graduated"
        spec["attribute"] = renderer.get("attr")
        ranges = []
        for rng in renderer.findall("./ranges/range"):
            ranges.append(
                {
                    "min": rng.get("lower"),
                    "max": rng.get("upper"),
                    "label": rng.get("label"),
                    "symbol": symbols.get(rng.get("symbol"), {}),
                }
            )
        spec["ranges"] = ranges
    elif rtype == "RuleRenderer":
        spec["renderer"] = "rule-based"
        rules = []
        for rule in renderer.findall("./rules/rule"):
            rules.append(
                {
                    "expression": _dstyle_rule_expression(rule.get("filter")),
                    "label": rule.get("label"),
                    "symbol": symbols.get(rule.get("symbol"), {}),
                }
            )
        spec["rules"] = rules
    elif rtype == "singleSymbol":
        spec["renderer"] = "single"
        first = next(iter(symbols.values()), {})
        spec["symbol"] = first
    else:
        raise StyleError("Unsupported QML renderer type: %s" % rtype)
    labeling = root.find("labeling")
    if labeling is not None:
        ts = labeling.find("./settings/text-style")
        field = labeling.find("./fieldName")
        expr = (
            field.get("expr")
            if field is not None and field.get("expr")
            else (ts.get("fieldName") if ts is not None else None)
        )
        label = _qml_label_spec(expr, ts)
        if label:
            spec["label"] = label
    validate_spec(spec)
    return spec


def _qml_label_spec(expr, ts):
    """Translate a QGIS labeling fieldName into d.style label settings."""
    label = {}
    if expr:
        # QGIS saves conditional labels as
        # CASE WHEN <cond> THEN "COL" ELSE NULL END; d.style keeps the
        # column and the predicate separately so the SQL compiler can
        # convert <cond> safely.
        m = re.match(
            r"^\s*CASE\s+WHEN\s+(.*?)\s+THEN\s+\"?([A-Za-z_][A-Za-z0-9_]*)"
            r"\"?\s+ELSE\s+NULL\s+END\s*$",
            expr,
            re.IGNORECASE | re.DOTALL,
        )
        if m:
            label["column"] = m.group(2)
            label["where"] = re.sub(
                r'"([A-Za-z_][A-Za-z0-9_]*)"', r"\1", m.group(1)
            ).strip()
        else:
            m2 = re.match(r'^\s*"?([A-Za-z_][A-Za-z0-9_]*)"?\s*$', expr)
            if m2:
                label["column"] = m2.group(1)
            else:
                label["expression"] = expr
    if ts is not None:
        if ts.get("textColor"):
            label["color"] = _qml_color({"c": ts.get("textColor")}, "c")
        if ts.get("fontSize") and ts.get("fontSizeUnit", "Pixel") == "Pixel":
            try:
                label["size_px"] = float(ts.get("fontSize"))
            except ValueError:
                pass
        bg = ts.find("background")
        if bg is not None and bg.get("shapeDraw") in ("1", "true"):
            label["background"] = _qml_color(
                {"bg": bg.get("shapeFillColor", "#ffffff")}, "bg"
            )
            label["border"] = _qml_color(
                {"bd": bg.get("shapeBorderColor", "#4a5568")}, "bd"
            )
            label["opaque"] = "yes"
    return label


def _xml_color(hex_color):
    c = parse_color(hex_color)
    if c == "none":
        return "0,0,0,0"
    r, g, b = hex_to_rgb(c)
    return "%d,%d,%d,255" % (r, g, b)


def _xml_hex(hex_color):
    c = parse_color(hex_color)
    if c == "none":
        return "#000000"
    r, g, b = hex_to_rgb(c)
    return "#%02x%02x%02x" % (r, g, b)


def _qml_raster_default_color(root):
    """Read the GRASS-style out-of-range default colour from a QML raster pipe.

    QGIS applies nodataColor to values outside the ramp only when clip="1";
    otherwise out-of-range values are clamped to the nearest ramp endpoint.
    """
    rr = root.find("./pipe/rasterrenderer")
    if rr is None:
        return None
    shader = rr.find("./rastershader/colorrampshader")
    if shader is None or shader.get("clip") != "1":
        return None
    color = rr.get("nodataColor") or ""
    if not color or color.lower() == "none":
        return None
    try:
        return _xml_hex(color)
    except (ValueError, StyleError):
        return None


def _dstyle_rule_expression(expr):
    """Normalize OGR-style '=' comparisons in QML rule filters to Python '=='.

    Inverse of _qgis_rule_filter(); ignores quoted literals and !/</> operators.
    """
    s = str(expr or "")
    out = []
    quote = None
    i = 0
    while i < len(s):
        ch = s[i]
        if quote:
            out.append(ch)
            if ch == quote and (i == 0 or s[i - 1] != "\\"):
                quote = None
            i += 1
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
        elif (
            ch == "="
            and (i == 0 or s[i - 1] not in "=!<>")
            and (i + 1 >= len(s) or s[i + 1] != "=")
        ):
            out.append("==")
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _qgis_rule_filter(expr):
    """Normalize '==' to '=' for QGIS 3.18 RuleRenderer filter attributes.

    QGIS 3.18's QgsRuleBasedRenderer parses the rule "filter" attribute with
    OGR-style SQL comparison ('='), not the QGIS expression engine ('==').
    Emitting '==' loads without error but silently matches zero features.
    Only comparisons outside quoted string literals are rewritten.
    """
    s = str(expr)
    out = []
    quote = None
    i = 0
    while i < len(s):
        ch = s[i]
        if quote:
            out.append(ch)
            if ch == quote and (i == 0 or s[i - 1] != "\\"):
                quote = None
            i += 1
        elif ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
        elif ch == "=" and i + 1 < len(s) and s[i + 1] == "=":
            out.append("=")
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def spec_to_qml(spec, path):
    """Convert a d.style specification into a loadable QGIS layer style file.

    Vector styles emit a single <renderer-v2> with exactly one container for
    categories / ranges / rules (QGIS ignores repeated containers). Raster
    styles emit a <pipe> with either a paletted color table or a
    singlebandpseudocolor ramp, retaining dstyle_value / dstyle_label on the
    embedded <colorramp> for lossless QML -> spec -> SLD roundtrips.
    """
    validate_spec(spec)
    raster = spec.get("raster") or {}
    cols = raster.get("colors") or []
    if cols:
        values = [c.get("value", i) for i, c in enumerate(cols)]
        labels = [c.get("label", "") for c in cols]
        nums = None
        try:
            nums = [float(v) for v in values]
        except (TypeError, ValueError):
            nums = None
        lo = min(nums) if nums else 0.0
        hi = max(nums) if nums else 1.0
        root = ET.Element("qgis", {"version": "3.18.0"})
        pipe = ET.SubElement(root, "pipe")
        if raster.get("categorical"):
            rr = ET.SubElement(
                pipe,
                "rasterrenderer",
                {
                    "band": "1",
                    "alphaBand": "-1",
                    "opacity": "1",
                    "nodataColor": "",
                    "type": "paletted",
                },
            )
            pal = ET.SubElement(rr, "colorPalette")
            default_color = raster.get("default_color")
            numeric = True
            ints = []
            try:
                for v in values:
                    iv = int(float(v))
                    numeric = numeric and float(v) == iv
                    ints.append(iv)
            except (TypeError, ValueError):
                numeric = False
            entries = {}
            if default_color and numeric and ints:
                for iv in range(min(ints), max(ints) + 1):
                    entries[iv] = (iv, "", _xml_hex(default_color))
            for i, c in enumerate(cols):
                key = ints[i] if numeric else values[i]
                entries[key] = (values[i], labels[i], _xml_hex(_raster_color(c)))
            for key in sorted(
                entries,
                key=lambda x: (0, x) if isinstance(x, (int, float)) else (1, str(x)),
            ):
                val, lab_txt, col = entries[key]
                ET.SubElement(
                    pal,
                    "paletteEntry",
                    {
                        "alpha": "255",
                        "value": str(val),
                        "label": str(lab_txt),
                        "color": col,
                    },
                )
        else:
            # GRASS r.colors uses default/nv for values outside the colour
            # table.  QGIS only honours nodataColor for out-of-range values
            # when clip="1"; otherwise it clamps to a ramp endpoint colour.
            default_color = raster.get("default_color") or spec.get("default_color")
            fallback = _xml_hex(default_color) if default_color else ""
            rr = ET.SubElement(
                pipe,
                "rasterrenderer",
                {
                    "band": "1",
                    "alphaBand": "-1",
                    "opacity": "1",
                    "nodataColor": fallback,
                    "type": "singlebandpseudocolor",
                    "classificationMin": str(lo),
                    "classificationMax": str(hi),
                },
            )
            shader = ET.SubElement(rr, "rastershader")
            cs = ET.SubElement(
                shader,
                "colorrampshader",
                {
                    "minimumValue": str(lo),
                    "maximumValue": str(hi),
                    "colorRampType": "INTERPOLATED",
                    "clip": "1" if fallback else "0",
                    "classificationMode": "3",
                    "labelPrecision": "6",
                },
            )
            for i, c in enumerate(cols):
                ET.SubElement(
                    cs,
                    "item",
                    {
                        "alpha": "255",
                        "value": str(values[i]),
                        "label": str(labels[i]),
                        "color": _xml_hex(_raster_color(c)),
                    },
                )
            ramp = ET.SubElement(
                rr, "colorramp", {"name": "d.style", "type": "gradient"}
            )
            stops = ET.SubElement(ramp, "stops")
            span = hi - lo
            for i, c in enumerate(cols):
                pos = (
                    ((nums[i] - lo) / span)
                    if (nums is not None and span > 0)
                    else (i / float(max(1, len(cols) - 1)))
                )
                st = ET.SubElement(
                    stops,
                    "color",
                    {"name": _xml_hex(_raster_color(c)), "pos": repr(pos)},
                )
                if values[i] is not None:
                    st.set("dstyle_value", str(values[i]))
                if labels[i]:
                    st.set("dstyle_label", str(labels[i]))
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
        return path

    renderer = spec.get("renderer", "single")
    rtype = {
        "single": "singleSymbol",
        "categorized": "categorizedSymbol",
        "graduated": "graduatedSymbol",
        "rule-based": "RuleRenderer",
    }[renderer]
    root = ET.Element("qgis", {"version": "3.18.0"})
    r_el = ET.SubElement(
        root, "renderer-v2", {"type": rtype, "attr": spec.get("attribute", "")}
    )
    syms_el = ET.SubElement(r_el, "symbols")
    base_sym = spec.get("symbol") or {}
    rule_syms = [r.get("symbol") or {} for r in spec.get("rules", [])]
    is_line = spec.get("geometry") == "line" or (
        renderer in ("single", "rule-based")
        and not any(s.get("fill_color") for s in [base_sym] + rule_syms)
    )

    def add_symbol(name, sym):
        if is_line:
            s = ET.SubElement(syms_el, "symbol", {"name": str(name), "type": "line"})
            lay = ET.SubElement(s, "layer", {"class": "SimpleLine", "pass": "0"})
            for k, v in (
                ("line_color", sym.get("color")),
                ("line_width", sym.get("width")),
                ("line_width_unit", "MM" if sym.get("width_unit") == "mm" else None),
                ("line_style", "solid"),
            ):
                if v is not None:
                    ET.SubElement(
                        lay,
                        "prop",
                        {"k": k, "v": _xml_color(v) if k == "line_color" else str(v)},
                    )
        else:
            s = ET.SubElement(syms_el, "symbol", {"name": str(name), "type": "fill"})
            lay = ET.SubElement(s, "layer", {"class": "SimpleFill", "pass": "0"})
            for k, v in (
                ("color", sym.get("fill_color")),
                ("outline_color", sym.get("color")),
                ("outline_width", sym.get("width")),
                ("outline_width_unit", "MM" if sym.get("width_unit") == "mm" else None),
                ("outline_style", "solid" if sym.get("color") else None),
            ):
                if v is not None:
                    ET.SubElement(
                        lay,
                        "prop",
                        {"k": k, "v": _xml_color(v) if "color" in k else str(v)},
                    )

    if renderer == "single":
        add_symbol("0", base_sym)
    elif renderer == "categorized":
        for i, item in enumerate(spec["categories"]):
            add_symbol(str(i), _merge_symbol(base_sym, item.get("symbol")))
        cats_el = ET.SubElement(r_el, "categories")
        for i, item in enumerate(spec["categories"]):
            ET.SubElement(
                cats_el,
                "category",
                {
                    "symbol": str(i),
                    "value": str(item.get("value")),
                    "label": str(item.get("label", "")),
                },
            )
        if spec.get("include_other"):
            idx = len(spec["categories"])
            add_symbol(str(idx), base_sym)
            ET.SubElement(
                cats_el,
                "category",
                {
                    "symbol": str(idx),
                    "value": "",
                    "label": str(base_sym.get("other_label", "Other")),
                },
            )
    elif renderer == "graduated":
        for i, item in enumerate(spec["ranges"]):
            add_symbol(str(i), _merge_symbol(base_sym, item.get("symbol")))
        ranges_el = ET.SubElement(r_el, "ranges")
        for i, item in enumerate(spec["ranges"]):
            ET.SubElement(
                ranges_el,
                "range",
                {
                    "symbol": str(i),
                    "lower": str(item.get("min", "")),
                    "upper": str(item.get("max", "")),
                    "label": str(item.get("label", "")),
                },
            )
    elif renderer == "rule-based":
        for i, item in enumerate(spec["rules"]):
            add_symbol(str(i), _merge_symbol(base_sym, item.get("symbol")))
        # QGIS 3.18 QgsRuleBasedRenderer uses stable "key" attributes and
        # OGR-style '=' comparisons in rule filters (see _qgis_rule_filter).
        rules_el = ET.SubElement(r_el, "rules", {"key": "{dstyle-root}"})
        for i, item in enumerate(spec["rules"]):
            ET.SubElement(
                rules_el,
                "rule",
                {
                    "key": "{dstyle-rule-%d}" % i,
                    "symbol": str(i),
                    "filter": _qgis_rule_filter(item.get("expression", "")),
                    "label": str(item.get("label", "")),
                },
            )
    lab = spec.get("label") or {}
    expr = lab.get("expression")
    if not expr and lab.get("column"):
        col = '"%s"' % str(lab["column"]).replace('"', '""')
        expr = (
            "CASE WHEN %s THEN %s ELSE NULL END" % (lab["where"], col)
            if lab.get("where")
            else col
        )
    if not expr:
        expr = spec.get("attribute")
    if lab and expr:
        labeling = ET.SubElement(root, "labeling", {"type": "simple"})
        settings = ET.SubElement(labeling, "settings")
        ts = ET.SubElement(
            settings,
            "text-style",
            {
                "fieldName": str(expr),
                "isExpression": "1"
                if (lab.get("expression") or lab.get("where"))
                else "0",
                "textColor": _xml_color(lab.get("color", "#000000")),
                "fontSize": str(lab.get("size_px", 12)),
                "fontSizeUnit": "Pixel",
                "fontFamily": "Arial",
            },
        )
        if lab.get("background"):
            ET.SubElement(
                ts,
                "background",
                {
                    "shapeDraw": "1",
                    "shapeType": "0",
                    "shapeFillColor": _xml_color(lab["background"]),
                    "shapeBorderColor": _xml_color(lab.get("border", "#4a5568")),
                    "shapeBorderWidth": "0.35",
                    "shapeBorderWidthUnit": "MM",
                    "shapeSizeX": "1.6",
                    "shapeSizeY": "1.6",
                    "shapeSizeUnit": "MM",
                },
            )
        ET.SubElement(
            settings,
            "placement",
            {
                "placement": "1",
                "placementFlags": "10",
                "polygonPlacementFlags": "2",
                "priority": "10",
                "dist": "0",
                "distUnits": "MM",
                "offsetUnits": "MM",
                "centroidInside": "0",
                "centroidWhole": "0",
                "fitInPolygonOnly": "0",
                "preserveRotation": "1",
            },
        )
        ET.SubElement(
            settings,
            "rendering",
            {
                "drawLabels": "1",
                "displayAll": "0",
                "obstacle": "1",
                "obstacleType": "1",
                "obstacleFactor": "1",
                "maxNumLabels": "2000",
                "minFeatureSize": "0",
                "fontMinPixelSize": "0",
                "fontMaxPixelSize": "10000",
                "scaleVisibility": "0",
                "upsidedownLabels": "0",
            },
        )
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


# ---------------------------------------------------------------------------
# OGC SLD <-> d.style specification
# ---------------------------------------------------------------------------

_SLD_NS = "http://www.opengis.net/sld"
_OGC_NS = "http://www.opengis.net/ogc"


def _sld_tag(local):
    return "{%s}%s" % (_SLD_NS, local)


def _ogc_tag(local):
    return "{%s}%s" % (_OGC_NS, local)


def _sld_filter_expr(node):
    """Convert a simple OGC Filter expression into a d.style expression."""
    if node is None:
        return None
    op_map = {
        _ogc_tag("PropertyIsEqualTo"): "==",
        _ogc_tag("PropertyIsNotEqualTo"): "!=",
        _ogc_tag("PropertyIsGreaterThan"): ">",
        _ogc_tag("PropertyIsGreaterThanOrEqualTo"): ">=",
        _ogc_tag("PropertyIsLessThan"): "<",
        _ogc_tag("PropertyIsLessThanOrEqualTo"): "<=",
    }
    for tag, op in op_map.items():
        el = node.find(tag)
        if el is not None:
            prop = el.find(_ogc_tag("PropertyName"))
            lit = el.find(_ogc_tag("Literal"))
            if prop is None or lit is None:
                continue
            value = lit.text or ""
            try:
                value = int(value) if value.lstrip("-").isdigit() else float(value)
            except ValueError:
                value = repr(value)
            return "%s %s %s" % (prop.text, op, value)
    return None


def _sld_symbol(rule):
    """Extract a d.style symbol dict from an SLD Rule."""
    sym = {}
    for tag, fill_key in (
        ("PolygonSymbolizer", "fill_color"),
        ("PointSymbolizer", "fill_color"),
    ):
        el = rule.find(_sld_tag(tag))
        if el is None:
            continue
        # Standard SLD nests <CssParameter name="fill"> inside <Fill>;
        # also accept a direct child for compatibility with our own output.
        fill_el = el.find(_sld_tag("Fill"))
        css_list = (
            fill_el.findall(_sld_tag("CssParameter"))
            if fill_el is not None
            else el.findall(_sld_tag("CssParameter"))
        )
        for css in css_list:
            if css.get("name") == "fill":
                sym[fill_key] = parse_color(css.text)
        stroke = el.find(_sld_tag("Stroke"))
        if stroke is not None:
            for cp in stroke.findall(_sld_tag("CssParameter")):
                if cp.get("name") == "stroke":
                    sym["color"] = parse_color(cp.text)
                elif cp.get("name") == "stroke-width":
                    try:
                        sym["width"] = float(cp.text)
                    except ValueError:
                        pass
    line = rule.find(_sld_tag("LineSymbolizer"))
    if line is not None:
        stroke = line.find(_sld_tag("Stroke"))
        if stroke is not None:
            for cp in stroke.findall(_sld_tag("CssParameter")):
                if cp.get("name") == "stroke":
                    sym["color"] = parse_color(cp.text)
                elif cp.get("name") == "stroke-width":
                    try:
                        sym["width"] = float(cp.text)
                    except ValueError:
                        pass
    return sym


def sld_to_spec(path):
    """Convert a simple OGC SLD file into a d.style specification."""
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError) as exc:
        raise StyleError("Invalid SLD file %r: %s" % (path, exc))
    root = tree.getroot()
    colormap = root.find(".//" + _sld_tag("ColorMap"))
    if colormap is not None:
        colors = []
        for entry in colormap.findall(_sld_tag("ColorMapEntry")):
            raw_q = entry.get("quantity")
            try:
                num = float(raw_q)
                value = int(num) if num.is_integer() else num
            except (TypeError, ValueError):
                value = raw_q
            colors.append(
                {
                    "value": value,
                    "color": parse_color(entry.get("color", "#000000")),
                    "label": entry.get("label", ""),
                }
            )
        spec = {
            "version": SPEC_VERSION,
            "name": os.path.splitext(os.path.basename(path))[0],
            "renderer": "single",
            "raster": {"colors": colors},
        }
        validate_spec(spec)
        return spec
    rules = []
    for rule in root.iter(_sld_tag("Rule")):
        title = rule.find(_sld_tag("Title"))
        filt = rule.find(_ogc_tag("Filter"))
        expr = _sld_filter_expr(filt)
        rules.append(
            {
                "expression": expr,
                "label": title.text if title is not None else "",
                "symbol": _sld_symbol(rule),
                "else": not expr,
            }
        )
    if not rules:
        raise StyleError("No <Rule> elements found in SLD")
    spec = {
        "version": SPEC_VERSION,
        "name": os.path.splitext(os.path.basename(path))[0],
        "renderer": "rule-based",
        "rules": rules,
    }
    validate_spec(spec)
    return spec


def spec_to_sld(spec, path):
    """Convert a d.style specification into a simple OGC SLD 1.0 file."""
    validate_spec(spec)
    ET.register_namespace("sld", _SLD_NS)
    ET.register_namespace("ogc", _OGC_NS)
    root = ET.Element(_sld_tag("StyledLayerDescriptor"), {"version": "1.0.0"})
    layer = ET.SubElement(root, _sld_tag("NamedLayer"))
    ET.SubElement(layer, _sld_tag("Name")).text = spec.get("name", "Layer")
    user = ET.SubElement(layer, _sld_tag("UserStyle"))
    ET.SubElement(user, _sld_tag("Name")).text = spec.get("name", "Style")
    feature = ET.SubElement(user, _sld_tag("FeatureTypeStyle"))
    raster_colors = spec.get("raster", {}).get("colors")
    if raster_colors:
        rule = ET.SubElement(feature, _sld_tag("Rule"))
        sym = ET.SubElement(rule, _sld_tag("RasterSymbolizer"))
        cmap = ET.SubElement(sym, _sld_tag("ColorMap"))
        for item in raster_colors:
            attrs = {"quantity": str(item.get("value")), "color": _raster_color(item)}
            if item.get("label"):
                attrs["label"] = str(item["label"])
            ET.SubElement(cmap, _sld_tag("ColorMapEntry"), attrs)
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
        return path

    entries = []
    renderer = spec.get("renderer", "single")
    if renderer == "single":
        entries.append((None, spec.get("name", "Layer"), spec.get("symbol", {})))
    elif renderer == "categorized":
        for item in spec["categories"]:
            entries.append(
                (
                    "%s = %s" % (spec["attribute"], _sql_quote(item.get("value"))),
                    item.get("label", ""),
                    _merge_symbol(spec.get("symbol"), item.get("symbol")),
                )
            )
    elif renderer == "graduated":
        for item in spec["ranges"]:
            lo = item.get("min")
            hi = item.get("max")
            expr = "%s >= %s AND %s < %s" % (
                spec["attribute"],
                lo,
                spec["attribute"],
                hi,
            )
            entries.append(
                (
                    expr,
                    item.get("label", ""),
                    _merge_symbol(spec.get("symbol"), item.get("symbol")),
                )
            )
    else:
        for item in spec["rules"]:
            entries.append(
                (
                    item.get("expression") if not item.get("else") else None,
                    item.get("label", ""),
                    _merge_symbol(spec.get("symbol"), item.get("symbol")),
                )
            )

    for expr, label, sym in entries:
        rule = ET.SubElement(feature, _sld_tag("Rule"))
        ET.SubElement(rule, _sld_tag("Title")).text = str(label or "Rule")
        if expr:
            # Translate simple SQL comparison into OGC Filter
            m = re.match(r'^\(?\s*"?(\w+)"?\s*(>=|<=|!=|>|<|=)\s*(.+?)\s*\)?$', expr)
            if m:
                op = {
                    "=": "PropertyIsEqualTo",
                    "!=": "PropertyIsNotEqualTo",
                    ">": "PropertyIsGreaterThan",
                    ">=": "PropertyIsGreaterThanOrEqualTo",
                    "<": "PropertyIsLessThan",
                    "<=": "PropertyIsLessThanOrEqualTo",
                }[m.group(2)]
                filt = ET.SubElement(rule, _ogc_tag("Filter"))
                cmp_el = ET.SubElement(filt, _ogc_tag(op))
                ET.SubElement(cmp_el, _ogc_tag("PropertyName")).text = m.group(1)
                ET.SubElement(cmp_el, _ogc_tag("Literal")).text = m.group(3).strip(
                    "'\""
                )
        poly = ET.SubElement(rule, _sld_tag("PolygonSymbolizer"))
        if sym.get("fill_color"):
            ET.SubElement(
                poly, _sld_tag("CssParameter"), {"name": "fill"}
            ).text = parse_color(sym["fill_color"])
        if sym.get("color") or sym.get("width"):
            stroke = ET.SubElement(poly, _sld_tag("Stroke"))
            if sym.get("color"):
                ET.SubElement(
                    stroke, _sld_tag("CssParameter"), {"name": "stroke"}
                ).text = parse_color(sym["color"])
            if sym.get("width"):
                ET.SubElement(
                    stroke, _sld_tag("CssParameter"), {"name": "stroke-width"}
                ).text = str(sym["width"])
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


# ---------------------------------------------------------------------------
# Palettes
# ---------------------------------------------------------------------------

PALETTES = {
    "viridis": [
        "#440154",
        "#482878",
        "#3e4989",
        "#31688e",
        "#26828e",
        "#1f9e89",
        "#35b779",
        "#6ece58",
        "#b5de2b",
        "#fde725",
    ],
    "plasma": [
        "#0d0887",
        "#46039f",
        "#7201a8",
        "#9c179e",
        "#bd3786",
        "#d8576b",
        "#ed7953",
        "#fb9f3a",
        "#fdca26",
        "#f0f921",
    ],
    "blues": [
        "#f7fbff",
        "#deebf7",
        "#c6dbef",
        "#9ecae1",
        "#6baed6",
        "#4292c6",
        "#2171b5",
        "#08519c",
        "#08306b",
    ],
    "greens": [
        "#f7fcf5",
        "#e5f5e0",
        "#c7e9c0",
        "#a1d99b",
        "#74c476",
        "#41ab5d",
        "#238b45",
        "#006d2c",
        "#00441b",
    ],
    "set3": [
        "#8dd3c7",
        "#ffffb3",
        "#bebada",
        "#fb8072",
        "#80b1d3",
        "#fdb462",
        "#b3de69",
        "#fccde5",
        "#d9d9d9",
        "#bc80bd",
    ],
    "colorblind": [
        "#0072b2",
        "#e69f00",
        "#009e73",
        "#d55e00",
        "#cc79a7",
        "#56b4e9",
        "#f0e442",
    ],
}


def generate_palette(name=None, hex_colors=None, n=7, reverse=False):
    """Return a list of n hex colours from a named palette or HEX list."""
    if n is not None:
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            raise StyleError(
                "Palette size n must be a non-negative integer, got %r" % (n,)
            )
    if hex_colors:
        colors = [parse_color(c) for c in hex_colors if parse_color(c) != "none"]
    elif name:
        key = name.lower()
        if key not in PALETTES:
            raise StyleError(
                "Unknown palette '%s'; available: %s"
                % (name, ", ".join(sorted(PALETTES)))
            )
        colors = list(PALETTES[key])
    else:
        colors = list(PALETTES["viridis"])
    if n and n > 0 and len(colors) != n:
        if len(colors) == 1:
            colors = colors * n
        else:
            colors = [
                colors[int(round(i * (len(colors) - 1) / max(1, n - 1)))]
                for i in range(n)
            ]
    if reverse:
        colors.reverse()
    return colors


def write_cpt(colors, path):
    """Write a GMT .cpt colour table."""
    n = max(1, len(colors) - 1)
    with open(path, "w", encoding="utf-8") as fh:
        for i, col in enumerate(colors):
            fh.write("%.6f %s %.6f %s\n" % (i / float(n), col, (i + 1) / float(n), col))
    return path


def write_gpl(colors, path, title="d.style palette"):
    """Write a GIMP .gpl palette."""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("GIMP Palette\nName: %s\nColumns: 0\n#\n" % title)
        for col in colors:
            r, g, b = hex_to_rgb(col)
            fh.write("%3d %3d %3d\t%s\n" % (r, g, b, col))
    return path


def write_palette_qml(colors, path, values=None, labels=None):
    """Write a QGIS QML color ramp.

    When ``values`` / ``labels`` are supplied (raster colour tables from a style
    spec), their exact numbers and class names are preserved in
    ``dstyle_value`` / ``dstyle_label`` attributes so QML -> spec -> SLD/QML
    roundtrips do not silently degrade to evenly spaced 0..100 stops.
    """
    root = ET.Element("colorramp", {"name": "d.style", "type": "gradient"})
    stops = ET.SubElement(root, "stops")
    n = len(colors)
    nums = lo = span = None
    if values is not None and len(values) == n:
        try:
            nums = [float(v) for v in values]
            lo = min(nums)
            span = max(nums) - lo
        except (TypeError, ValueError):
            nums = lo = span = None
    for i, col in enumerate(colors):
        item = ET.SubElement(stops, "color")
        item.set("name", col)
        if nums is not None and span > 0:
            pos = (nums[i] - lo) / span
        else:
            pos = i / float(max(1, n - 1))
        item.set("pos", repr(pos))
        if values is not None and i < len(values):
            item.set("dstyle_value", str(values[i]))
        if labels is not None and i < len(labels) and labels[i]:
            item.set("dstyle_label", str(labels[i]))
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def write_palette_html(colors, path, title="d.style palette"):
    """Write a standalone offline HTML preview of a colour palette."""
    swatches = "\n".join(
        '<div class="sw"><div class="box" style="background:%s"></div>'
        "<span>%s</span></div>" % (c, c)
        for c in colors
    )
    html = (
        '<!DOCTYPE html><html lang="zh"><meta charset="utf-8">'
        "<title>%s</title><style>body{font:14px system-ui,sans-serif;margin:24px}"
        ".wrap{display:flex;gap:10px;flex-wrap:wrap}.sw{width:90px;text-align:center}"
        ".box{height:56px;border-radius:6px;border:1px solid #ddd}</style>"
        '<h3>%s</h3><div class="wrap">%s</div></html>' % (title, title, swatches)
    )
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return path


# ---------------------------------------------------------------------------
# Symbol catalogue
# ---------------------------------------------------------------------------


def list_symbols(gisbase=None, kind=None):
    """Scan $GISBASE/etc/symbol for GRASS native (extensionless) or SVG symbols."""
    if not gisbase:
        gisbase = os.environ.get("GISBASE", "")
    root = os.path.join(gisbase, "etc", "symbol") if gisbase else ""
    found = []
    if not os.path.isdir(root):
        return found
    skip_ext = (".txt", ".md", ".html", ".py", ".png", ".jpg", ".jpeg")
    for dirpath, _dirs, files in os.walk(root):
        for filename in sorted(files):
            full = os.path.join(dirpath, filename)
            ext = os.path.splitext(filename)[1].lower()
            if ext in skip_ext:
                continue
            if ext == ".svg":
                rel = os.path.relpath(full, root)
                sym = rel[:-4].replace("\\", "/")
            else:
                # GRASS 8 ships native ASCII symbol definitions with no extension.
                try:
                    with open(full, "r", encoding="utf-8", errors="replace") as fh:
                        head = fh.read(64)
                except OSError:
                    continue
                if "VERSION" not in head:
                    continue
                sym = os.path.relpath(full, root).replace("\\", "/")
            if kind and not sym.startswith(kind + "/"):
                continue
            found.append(sym)
    return sorted(found)


# ---------------------------------------------------------------------------
# 3.0: ENVI / ArcGIS colour-table interoperability (pure standard library)
#
# Normative references:
#   ENVI Header Files -> "color table": 768 bytes = (3, 256) RGB table;
#   ENVI Classification Files -> "class lookup": interleaved R,G,B triples;
#   ArcGIS "Creating a color map (.clr) file": space-separated
#   "pixel_value red green blue" lines, consecutive inclusive values.
# These are format-level conversions; no ENVI/ArcGIS installation is present
# in the verification environment, so no in-app render claim is made.
# ---------------------------------------------------------------------------


def _clamp_byte(value):
    """Coerce a finite numeric channel to an integer 0..255."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise StyleError("Invalid RGB channel: %r" % (value,))
    if not math.isfinite(num):
        raise StyleError("Invalid non-finite RGB channel: %r" % (value,))
    return max(0, min(255, int(round(num))))


def _rgb_hex(rgb):
    return "#%02x%02x%02x" % tuple(_clamp_byte(c) for c in rgb)


def _parse_braced_ints(text):
    """Parse an ENVI header array like ``{ 0, 0, 0, 255, 0, 0 }``."""
    raw = str(text or "").strip()
    if raw.startswith("{"):
        end = raw.find("}")
        if end < 0:
            raise StyleError("Unterminated ENVI header array")
        raw = raw[1:end]
    elif "{" in raw:
        raise StyleError("Unexpected ENVI header array syntax")
    nums = []
    for token in re.split(r"[\s,]+", raw.strip()):
        if not token:
            continue
        try:
            nums.append(int(token))
        except ValueError:
            raise StyleError("Non-integer value in ENVI colour table: %r" % token)
    return nums


def _read_text_or_path(source):
    """Accept a file path or raw text content (UTF-8 with optional BOM)."""
    try:
        if os.path.isfile(source):
            with open(source, "r", encoding="utf-8-sig", errors="replace") as fh:
                return fh.read()
    except (OSError, TypeError, ValueError):
        pass
    return str(source).lstrip("\ufeff")


def _envi_field(text, field):
    """Extract one ``key = value`` field from an ENVI .hdr document."""
    pattern = re.compile(
        r"^\s*" + re.escape(field) + r"\s*=\s*(\{[^}]*\}|[^\r\n]+)",
        re.IGNORECASE | re.MULTILINE,
    )
    match = pattern.search(text)
    return match.group(1).strip() if match else None


def raster_spec_to_256_colors(spec, default_color="#000000"):
    """Sample a d.style raster spec into an ordered 256-entry RGB lookup list.

    Categorical specs map integer ``value`` directly onto index 0..255;
    continuous specs interpolate linearly between sorted numeric stops and
    clamp to the endpoint colours outside the stop range.
    """
    raster = (spec or {}).get("raster") or {}
    entries = raster.get("colors") or (spec or {}).get("ranges") or []
    fallback = _rgb_hex(hex_to_rgb(raster.get("default_color") or default_color))
    if not entries:
        return [fallback] * 256
    parsed = []
    for item in entries:
        value = item.get("value", item.get("min"))
        if value is None:
            continue
        parsed.append((value, hex_to_rgb(_raster_color(item))))
    if not parsed:
        return [fallback] * 256

    if raster.get("categorical"):
        table = [fallback] * 256
        for value, rgb in parsed:
            try:
                idx = int(float(value))
            except (TypeError, ValueError):
                continue
            if 0 <= idx < 256:
                table[idx] = _rgb_hex(rgb)
        return table

    numeric = []
    for value, rgb in parsed:
        try:
            numeric.append((float(value), rgb))
        except (TypeError, ValueError):
            raise StyleError(
                "Continuous ENVI/ArcGIS colour table requires numeric stop values"
            )
    numeric.sort(key=lambda pair: pair[0])
    lo, hi = numeric[0][0], numeric[-1][0]
    if hi <= lo:
        return [_rgb_hex(numeric[0][1])] * 256
    table = []
    for idx in range(256):
        target = lo + (hi - lo) * idx / 255.0
        if target <= lo:
            table.append(_rgb_hex(numeric[0][1]))
        elif target >= hi:
            table.append(_rgb_hex(numeric[-1][1]))
        else:
            for (va, ca), (vb, cb) in zip(numeric, numeric[1:]):
                if va <= target <= vb and vb > va:
                    t = (target - va) / (vb - va)
                    table.append(
                        _rgb_hex(
                            tuple(
                                int(round(ca[k] + (cb[k] - ca[k]) * t))
                                for k in range(3)
                            )
                        )
                    )
                    break
    return table


def write_envi_color_table(colors, path):
    """Write ``color table = {...}`` (768 bytes, R[0..255], G[0..255], B[0..255]).

    ENVI stores COLOR_TABLE as a (3, 256) byte array; in IDL column-major
    order the header lists all 256 red values, then green, then blue. This
    planar order is what GDAL's ENVI driver and the ENVI Task Engine expect.
    For direct ENVI 5.6 GUI display use :func:`write_envi_gui_color_table`.
    """
    if not colors or len(colors) != 256:
        raise StyleError("ENVI color table requires exactly 256 colours")
    rgb = [hex_to_rgb(c) for c in colors]
    flat = [entry[channel] for channel in range(3) for entry in rgb]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("color table = {")
        fh.write(", ".join(str(v) for v in flat))
        fh.write("}\n")
    return path


def write_envi_gui_color_table(colors, path):
    """Write an ENVI 5.6 GUI-compatible ``color table = {...}`` (interleaved RGB).

    Real ENVI 5.6.2 GUI testing (2026-12-31) showed that the GUI interprets a
    ``color table`` field as 256 interleaved ``R,G,B`` triples, whereas GDAL's
    ENVI driver and the ENVI Task Engine read the same keyword as planar
    ``R[0..255],G[0..255],B[0..255]``. Writing a planar table produces a
    mostly-white/red-speckled display in ENVI GUI; writing interleaved RGB
    reproduces the source colours exactly. This helper provides the GUI-facing
    variant while :func:`write_envi_color_table` remains the canonical planar
    form for GDAL / ENVI API interoperability.
    """
    if not colors or len(colors) != 256:
        raise StyleError("ENVI GUI color table requires exactly 256 colours")
    flat = [c for entry in (hex_to_rgb(x) for x in colors) for c in entry]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("color table = {")
        fh.write(", ".join(str(v) for v in flat))
        fh.write("}\n")
    return path


def write_envi_class_lookup(colors, path, labels=None):
    """Write ``class lookup = {...}`` (interleaved R,G,B triples) for ENVI.

    Optionally writes ``class names = {...}`` when ``labels`` is supplied.
    """
    if not colors:
        raise StyleError("ENVI class lookup requires at least one colour")
    flat = [c for entry in (hex_to_rgb(x) for x in colors) for c in entry]
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("class lookup = {")
        fh.write(", ".join(str(v) for v in flat))
        fh.write("}\n")
        if labels:
            names = ", ".join(str(x or "") for x in labels)
            fh.write("class names = {%s}\n" % names)
    return path


def read_envi_color_table(source, order=None):
    """Parse an ENVI .hdr ``color table`` or ``class lookup`` into hex colours.

    ``color table`` (768 values) is read as planar R/G/B bands by default;
    pass ``order="interleaved"`` for the ENVI 5.6 GUI variant produced by
    :func:`write_envi_gui_color_table`. ``class lookup`` (3n values) is always
    interleaved R,G,B triples.
    """
    text = _read_text_or_path(source)
    field_val = _envi_field(text, "color table")
    if field_val is not None:
        nums = _parse_braced_ints(field_val)
        if len(nums) != 768:
            raise StyleError("ENVI color table must contain 768 bytes")
        if any(n < 0 or n > 255 for n in nums):
            raise StyleError("ENVI color table bytes must be 0..255")
        if order == "interleaved":
            return [_rgb_hex(nums[i : i + 3]) for i in range(0, 768, 3)]
        if order not in (None, "planar"):
            raise StyleError("Unknown ENVI color table order: %r" % (order,))
        return [_rgb_hex((nums[i], nums[256 + i], nums[512 + i])) for i in range(256)]
    lookup_val = _envi_field(text, "class lookup")
    if lookup_val is not None:
        nums = _parse_braced_ints(lookup_val)
        if len(nums) % 3 or any(n < 0 or n > 255 for n in nums):
            raise StyleError("ENVI class lookup must be 0..255 RGB triples")
        return [_rgb_hex(nums[i : i + 3]) for i in range(0, len(nums), 3)]
    raise StyleError("No ENVI 'color table' or 'class lookup' field found")


def write_arcgis_clr(colors, path, start=0, values=None):
    """Write an ArcGIS colour map ``.clr`` (``pixel_value R G B`` per line).

    By default pixel values are consecutive from ``start``; pass ``values`` to
    preserve non-consecutive categorical pixel values exactly.
    """
    if not colors:
        raise StyleError("ArcGIS .clr requires at least one colour")
    if values is not None:
        if len(values) != len(colors):
            raise StyleError("ArcGIS .clr values must match colours length")
        try:
            pixels = [int(v) for v in values]
        except (TypeError, ValueError):
            raise StyleError("ArcGIS .clr pixel values must be integers")
    else:
        try:
            first = int(start)
        except (TypeError, ValueError):
            raise StyleError("ArcGIS .clr start value must be an integer")
        pixels = [first + offset for offset in range(len(colors))]
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for pixel, col in zip(pixels, colors):
            r, g, b = hex_to_rgb(col)
            fh.write("%d %d %d %d\n" % (pixel, r, g, b))
    return path


def read_arcgis_clr(source):
    """Parse an ArcGIS ``.clr`` into ``{pixel_value: '#rrggbb'}``."""
    text = _read_text_or_path(source)
    entries = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 4:
            raise StyleError("ArcGIS .clr line must have 4 integers: %r" % line)
        try:
            value = int(parts[0])
            rgb = tuple(int(part) for part in parts[1:])
        except ValueError:
            raise StyleError("ArcGIS .clr values must be integers: %r" % line)
        if any(c < 0 or c > 255 for c in rgb):
            raise StyleError("ArcGIS .clr RGB channels must be 0..255")
        entries[value] = _rgb_hex(rgb)
    if not entries:
        raise StyleError("ArcGIS .clr contains no colour entries")
    return entries


def envi_header_kind(source):
    """Return ``'color_table'``, ``'class_lookup'`` or ``None`` for an ENVI header."""
    text = _read_text_or_path(source)
    if _envi_field(text, "color table") is not None:
        return "color_table"
    if _envi_field(text, "class lookup") is not None:
        return "class_lookup"
    return None


def envi_color_table_to_spec(colors, name="ENVI color table", categorical=None):
    """Build a d.style raster spec from an ENVI colour lookup list.

    When ``categorical`` is ``None``, a 256-entry ``color table`` is treated as
    a continuous ramp while a shorter ``class lookup`` is kept discrete so that
    integer class values are never linearly interpolated.
    """
    if categorical is None:
        categorical = len(colors) != 256
    return {
        "name": name,
        "raster": {
            "categorical": bool(categorical),
            "colors": [
                {"value": i, "color": _rgb_hex(hex_to_rgb(c))}
                for i, c in enumerate(colors)
            ],
        },
    }


def arcgis_clr_to_spec(entries, name="ArcGIS color map", categorical=True):
    """Build a d.style raster spec from parsed ArcGIS .clr entries."""
    if not isinstance(entries, dict):
        raise StyleError("ArcGIS colour entries must be a mapping")
    for value in entries:
        try:
            numeric = float(value)
        except (TypeError, ValueError, OverflowError) as exc:
            raise StyleError("Invalid ArcGIS colour map value %r: %s" % (value, exc))
        if not math.isfinite(numeric):
            raise StyleError("Non-finite ArcGIS colour map value %r" % (value,))
    return {
        "name": name,
        "raster": {
            "categorical": bool(categorical),
            "colors": [{"value": int(v), "color": entries[v]} for v in sorted(entries)],
        },
    }


def discrete_color_entries(spec, entries=None):
    """Return discrete ``(pixel_value, '#rrggbb')`` pairs when no sampling is needed.

    ``entries`` carries the original pixel values from a ``.clr`` or a GRASS
    ``colr`` file. When absent, a categorical d.style raster spec provides the
    same information via ``raster.colors[].value``. Returns ``None`` for a
    continuous 256-entry colour ramp, which must be resampled to 0..255.
    """
    if entries and len(entries) != 256:
        return [(v, _rgb_hex(hex_to_rgb(c))) for v, c in entries]
    raster = (spec or {}).get("raster") or {}
    cols = raster.get("colors") or []
    if raster.get("categorical") and cols:
        pairs = []
        for item in cols:
            raw = item.get("value")
            try:
                value = int(float(raw))
            except (TypeError, ValueError):
                continue
            pairs.append((value, _rgb_hex(hex_to_rgb(_raster_color(item)))))
        if pairs:
            pairs.sort(key=lambda pair: pair[0])
            return pairs
    return None


def parse_grass_colr(path):
    """Parse a GRASS raster ``colr`` file into ``(spec, entries)``.

    Supports ``default:R:G:B`` / ``nv:R:G:B``, grayscale ``value:gray`` and
    RGB ``value:R:G:B`` rules, plus the ``% min max`` scaling header.
    """
    stops = {}
    default_color = None
    try:
        fh = open(path, "r", encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise StyleError("Cannot read GRASS colr file %r: %s" % (path, exc))
    with fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("%") or line.startswith("#"):
                continue
            for token in line.split():
                parts = token.split(":")
                head = parts[0].lower()
                if head in ("default", "nv") and len(parts) >= 4:
                    # default= is the out-of-range fallback; nv= is NoData.
                    # Keep default= when both appear, use nv= as fallback.
                    color = _rgb_hex(tuple(int(p) for p in parts[1:4]))
                    if head == "default" or default_color is None:
                        default_color = color
                    continue
                if len(parts) == 2:
                    try:
                        stops[float(parts[0])] = (int(parts[1]),) * 3
                    except ValueError:
                        continue
                elif len(parts) == 4:
                    try:
                        stops[float(parts[0])] = tuple(int(p) for p in parts[1:4])
                    except ValueError:
                        continue
    if not stops:
        raise StyleError("No colour rules found in GRASS colr file: %s" % path)
    entries = [(value, _rgb_hex(stops[value])) for value in sorted(stops)]
    spec = {
        "raster": {
            "default_color": default_color,
            "colors": [{"value": value, "color": color} for value, color in entries],
        }
    }
    return spec, entries


def grass_colr_for_map(gs, map_name):
    """Return ``(spec, entries)`` for a GRASS raster's colour table.

    ``entries`` is populated only when the map carries ``r.category`` labels
    (a discrete classification). Continuous colour rules keep ``entries=None``
    so that ENVI/ArcGIS colour tables are linearly sampled to 256 levels while
    classifications retain their original integer pixel values.
    """
    if gs is None:
        raise StyleError("grass.script is required when map= is used")
    found = gs.find_file(name=map_name, element="cell")
    cell_path = found.get("file")
    if not cell_path:
        raise StyleError("Raster map <%s> not found" % map_name)
    mapset_dir = os.path.dirname(os.path.dirname(cell_path))
    colr_path = os.path.join(mapset_dir, "colr", found.get("name", map_name))
    if not os.path.isfile(colr_path):
        raise StyleError("No colour table file for <%s>: %s" % (map_name, colr_path))
    spec, entries = parse_grass_colr(colr_path)
    try:
        cats = gs.read_command("r.category", map=map_name, quiet=True)
        categorical = bool((cats or "").strip())
    except Exception:
        # Floating-point maps have no categories; treat them as continuous.
        categorical = False
    if categorical:
        spec["raster"]["categorical"] = True
        return spec, entries
    return spec, None


# ---------------------------------------------------------------------------
# ArcGIS Pro CIM (.lyrx) style conversion (3.0)
# ---------------------------------------------------------------------------


def _cim_rgb(hex_color, alpha=100):
    """Return a CIMRGBColor dict; Esri alpha 100 means fully opaque."""
    r, g, b = hex_to_rgb(hex_color)
    return {"type": "CIMRGBColor", "values": [r, g, b, _clamp_byte(alpha)]}


def _cim_hex(color_obj):
    """Extract a #rrggbb string from a CIM colour object."""
    values = (color_obj or {}).get("values") or []
    if len(values) < 3:
        raise StyleError("CIMRGBColor requires three RGB channels")
    return _rgb_hex(values[:3])


def _cim_symbol_reference(symbol, geometry="polygon"):
    """Build a CIMSymbolReference from a d.style symbol dict."""
    sym = symbol or {}
    geom = str(geometry or "polygon").lower()
    if geom not in ("point", "line", "polygon"):
        raise StyleError("Unsupported CIM geometry type: %s" % geom)
    fill = sym.get("fill_color") or sym.get("color") or "#808080"
    stroke = sym.get("color") or "#000000"
    width = sym.get("width")
    size = sym.get("size")
    layers = []
    if geom == "polygon":
        if width is not None:
            layers.append(
                {
                    "type": "CIMSolidStroke",
                    "enable": True,
                    "capStyle": "Round",
                    "joinStyle": "Round",
                    "width": max(0.01, float(width)),
                    "color": _cim_rgb(stroke),
                }
            )
        layers.append(
            {
                "type": "CIMSolidFill",
                "enable": True,
                "color": _cim_rgb(fill),
            }
        )
        symbol_type = "CIMPolygonSymbol"
    elif geom == "line":
        layers.append(
            {
                "type": "CIMSolidStroke",
                "enable": True,
                "capStyle": "Round",
                "joinStyle": "Round",
                "width": max(0.01, float(width if width is not None else 1.0)),
                "color": _cim_rgb(stroke),
            }
        )
        symbol_type = "CIMLineSymbol"
    else:
        layers.append(
            {
                "type": "CIMSolidMarker",
                "enable": True,
                "style": "esriSMSCircle",
                "size": max(0.5, float(size if size is not None else 8.0)),
                "color": _cim_rgb(fill),
                "outlineColor": _cim_rgb(stroke),
            }
        )
        symbol_type = "CIMPointSymbol"
    return {
        "type": "CIMSymbolReference",
        "symbol": {"type": symbol_type, "symbolLayers": layers},
    }


def _cim_symbol_from_reference(ref):
    """Extract a d.style symbol dict from a CIMSymbolReference."""
    sym_obj = (ref or {}).get("symbol") or {}
    sym = {}
    for layer in sym_obj.get("symbolLayers") or []:
        ltype = layer.get("type")
        if ltype == "CIMSolidFill" and "color" in layer:
            sym["fill_color"] = _cim_hex(layer["color"])
            sym.setdefault("color", sym["fill_color"])
        elif ltype in ("CIMSolidStroke", "CIMSolidMarker"):
            if "color" in layer:
                sym["color"] = _cim_hex(layer["color"])
            if "outlineColor" in layer:
                sym.setdefault("fill_color", _cim_hex(layer["outlineColor"]))
            if layer.get("width") is not None:
                sym["width"] = float(layer["width"])
            if layer.get("size") is not None:
                sym["size"] = float(layer["size"])
    return sym


def _cim_vector_renderer(spec, geometry="polygon"):
    """Convert a d.style vector spec into a CIM renderer object."""
    rtype = spec.get("renderer", "single")
    base = spec.get("symbol") or {}
    if rtype == "single":
        return {
            "type": "CIMSimpleRenderer",
            "patch": "Default",
            "symbol": _cim_symbol_reference(base, geometry),
        }
    if rtype == "categorized":
        attr = spec.get("attribute")
        if not attr:
            raise StyleError("categorized renderer requires attribute")
        classes = []
        for item in spec.get("categories") or []:
            val = item.get("value")
            symbol = _merge_symbol(base, item.get("symbol"))
            classes.append(
                {
                    "type": "CIMUniqueValueClass",
                    "editable": True,
                    "visible": True,
                    "label": str(item.get("label", val)),
                    "values": [
                        {
                            "type": "CIMUniqueValue",
                            "fieldValues": ["" if val is None else str(val)],
                        }
                    ],
                    "symbol": _cim_symbol_reference(symbol, geometry),
                }
            )
        renderer = {
            "type": "CIMUniqueValueRenderer",
            "fields": [str(attr)],
            "useDefaultSymbol": True,
            "defaultLabel": (
                spec.get("other_label") or base.get("other_label") or "all other values"
            ),
            "groups": [
                {"type": "CIMUniqueValueGroup", "classes": classes},
            ],
        }
        if spec.get("include_other"):
            renderer["defaultSymbol"] = _cim_symbol_reference(base, geometry)
        return renderer
    if rtype == "graduated":
        attr = spec.get("attribute")
        if not attr:
            raise StyleError("graduated renderer requires attribute")
        breaks = []
        upper_default = None
        for item in spec.get("ranges") or []:
            symbol = _merge_symbol(base, item.get("symbol"))
            ref = _cim_symbol_reference(symbol, geometry)
            if item.get("max") is None:
                # An open-ended top range maps to the CIM default symbol.
                upper_default = ref
                upper_default_label = str(item.get("label", ""))
                continue
            breaks.append(
                {
                    "type": "CIMClassBreak",
                    "upperBound": float(item["max"]),
                    "label": str(item.get("label", "")),
                    "symbol": ref,
                }
            )
        minimum = None
        for item in spec.get("ranges") or []:
            if item.get("min") is not None:
                minimum = float(item["min"])
                break
        renderer = {
            "type": "CIMClassBreaksRenderer",
            "field": str(attr),
            "classificationMethod": "ManualInterval",
            "breaks": breaks,
        }
        if minimum is not None:
            renderer["minimumBreak"] = minimum
        if upper_default is not None:
            renderer["useDefaultSymbol"] = True
            renderer["defaultSymbol"] = upper_default
            renderer["defaultLabel"] = upper_default_label
        return renderer
    raise StyleError(
        "CIM .lyrx does not support rule-based renderer; "
        "use categorized or graduated for ArcGIS Pro"
    )


def _cim_raster_colorizer(spec):
    """Convert a d.style raster spec into a CIMRasterClassifyColorizer."""
    raster = spec.get("raster") or {}
    cols = raster.get("colors") or []
    if not cols:
        raise StyleError("CIM raster colorizer requires raster.colors")
    ordered = []
    for item in cols:
        val = item.get("value")
        try:
            upper = float(val)
        except (TypeError, ValueError):
            raise StyleError("CIM raster values must be numeric: %r" % (val,))
        if not math.isfinite(upper):
            raise StyleError("CIM raster values must be finite: %r" % (val,))
        ordered.append((upper, item))
    ordered.sort(key=lambda pair: pair[0])
    breaks = []
    for upper, item in ordered:
        if breaks and upper <= breaks[-1]["upperBound"]:
            raise StyleError(
                "CIM raster classBreaks require strictly increasing upperBound; "
                "duplicate value %r may represent a GRASS hard jump. Use "
                ".clr / ENVI 256-level colour table for exact fidelity" % (upper,)
            )
        breaks.append(
            {
                "type": "CIMRasterClassBreak",
                "upperBound": upper,
                "label": str(item.get("label", item.get("value"))),
                "color": _cim_rgb(_raster_color(item)),
            }
        )
    colorizer = {
        "type": "CIMRasterClassifyColorizer",
        "classificationField": "Value",
        "classificationMethod": "ManualInterval",
        "breakCount": len(breaks),
        "classBreaks": breaks,
        "colorRamp": {
            "type": "CIMColorRamp",
            "colorSpace": "RGB",
            "colors": [b["color"] for b in breaks],
        },
    }
    default_color = raster.get("default_color") or spec.get("default_color")
    if default_color:
        colorizer["noDataColor"] = _cim_rgb(default_color)
    return colorizer


def _cim_label_classes(spec):
    """Build CIMLabelClass entries from a d.style label specification."""
    label = spec.get("label") or {}
    column = label.get("column")
    if not column:
        return []
    expr = "$feature.%s" % column
    cls = {
        "type": "CIMLabelClass",
        "name": "d.style label",
        "expression": expr,
        "expressionEngine": "Arcade",
        "featuresToLabel": "AllVisibleFeatures",
    }
    notes = []
    if label.get("where"):
        notes.append("d.style filter: %s" % label["where"])
    extras = {k: v for k, v in label.items() if k not in ("column", "where")}
    if extras:
        notes.append(
            "d.style label: %s" % json.dumps(extras, ensure_ascii=False, sort_keys=True)
        )
    if notes:
        cls["description"] = "\n".join(notes)
    return [cls]


def spec_to_cim_lyrx(spec, path, name=None, geometry="polygon"):
    """Convert a d.style spec into an ArcGIS Pro CIMLayerDocument (.lyrx).

    Raster specs become CIMRasterLayer with CIMRasterClassifyColorizer;
    vector specs become CIMFeatureLayer with CIMSimpleRenderer,
    CIMUniqueValueRenderer or CIMClassBreaksRenderer. Continuous GRASS
    colour tables are represented as discrete class breaks (one per stop)
    because CIMRasterClassifyColorizer is a classified colorizer.
    """
    validate_spec(spec)
    layer_name = name or spec.get("name") or "d.style layer"
    uri = "CIMPATH=map/%s.xml" % re.sub(r"[^A-Za-z0-9_-]+", "_", layer_name)
    if spec.get("raster"):
        layer_def = {
            "type": "CIMRasterLayer",
            "name": layer_name,
            "uRI": uri,
            "layerType": "Operational",
            "showLegends": True,
            "visibility": True,
            "colorizer": _cim_raster_colorizer(spec),
        }
    else:
        layer_def = {
            "type": "CIMFeatureLayer",
            "name": layer_name,
            "uRI": uri,
            "layerType": "Operational",
            "showLegends": True,
            "visibility": True,
            "renderer": _cim_vector_renderer(spec, geometry),
        }
        label_classes = _cim_label_classes(spec)
        if label_classes:
            layer_def["labelClasses"] = label_classes
    doc = {
        "type": "CIMLayerDocument",
        "version": "3.2.0",
        "layers": [uri],
        "layerDefinitions": [layer_def],
    }
    try:
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    except OSError as exc:
        raise StyleError("Cannot write CIM .lyrx file %r: %s" % (path, exc))
    return doc


def cim_lyrx_to_spec(source):
    """Parse a CIMLayerDocument path or dict into a d.style spec."""
    if isinstance(source, dict):
        doc = source
    elif not isinstance(source, (str, bytes, os.PathLike)):
        raise StyleError(
            "Expected CIM .lyrx path or mapping, got %r" % type(source).__name__
        )
    else:
        try:
            with open(source, "r", encoding="utf-8-sig") as fh:
                doc = json.load(fh)
        except (OSError, ValueError) as exc:
            raise StyleError("Invalid CIM .lyrx file %r: %s" % (source, exc))
    if not isinstance(doc, dict):
        raise StyleError(
            "Expected CIMLayerDocument mapping, got %r" % type(doc).__name__
        )
    if doc.get("type") != "CIMLayerDocument":
        raise StyleError("Expected CIMLayerDocument, got %r" % doc.get("type"))
    defs = doc.get("layerDefinitions") or []
    if len(defs) != 1:
        raise StyleError(
            "cim_lyrx_to_spec expects exactly one layer definition, got %d" % len(defs)
        )
    layer = defs[0]
    spec = {"name": layer.get("name") or "ArcGIS CIM layer"}
    ltype = layer.get("type")
    if ltype == "CIMRasterLayer":
        colorizer = layer.get("colorizer") or {}
        breaks = colorizer.get("classBreaks") or []
        if not breaks:
            raise StyleError("CIMRasterLayer has no classBreaks")
        colors = []
        for brk in breaks:
            colors.append(
                {
                    "value": float(brk.get("upperBound", 0)),
                    "color": _cim_hex(brk.get("color")),
                    "label": brk.get("label", ""),
                }
            )
        spec["raster"] = {"categorical": False, "colors": colors}
        if colorizer.get("noDataColor"):
            spec["raster"]["default_color"] = _cim_hex(colorizer["noDataColor"])
    elif ltype == "CIMFeatureLayer":
        renderer = layer.get("renderer") or {}
        rtype = renderer.get("type")
        if rtype == "CIMSimpleRenderer":
            spec["renderer"] = "single"
            spec["symbol"] = _cim_symbol_from_reference(renderer.get("symbol"))
        elif rtype == "CIMUniqueValueRenderer":
            fields = renderer.get("fields") or []
            if not fields:
                raise StyleError("CIMUniqueValueRenderer has no fields")
            spec["renderer"] = "categorized"
            spec["attribute"] = fields[0]
            categories = []
            for group in renderer.get("groups") or []:
                for cls in group.get("classes") or []:
                    values = cls.get("values") or []
                    if not values:
                        continue
                    field_values = values[0].get("fieldValues") or []
                    categories.append(
                        {
                            "value": field_values[0] if field_values else "",
                            "label": cls.get("label", ""),
                            "symbol": _cim_symbol_from_reference(cls.get("symbol")),
                        }
                    )
            spec["categories"] = categories
            if renderer.get("defaultSymbol"):
                spec["include_other"] = True
                spec["symbol"] = _cim_symbol_from_reference(renderer["defaultSymbol"])
                if renderer.get("defaultLabel"):
                    spec["symbol"]["other_label"] = renderer["defaultLabel"]
            elif renderer.get("defaultLabel"):
                spec["other_label"] = renderer["defaultLabel"]
        elif rtype == "CIMClassBreaksRenderer":
            spec["renderer"] = "graduated"
            spec["attribute"] = renderer.get("field")
            ranges = []
            for brk in renderer.get("breaks") or []:
                ranges.append(
                    {
                        "max": float(brk.get("upperBound", 0)),
                        "label": brk.get("label", ""),
                        "symbol": _cim_symbol_from_reference(brk.get("symbol")),
                    }
                )
            if renderer.get("minimumBreak") is not None and ranges:
                ranges[0]["min"] = float(renderer["minimumBreak"])
                if renderer.get("minimumLabel"):
                    ranges[0].setdefault("label", renderer["minimumLabel"])
            if renderer.get("useDefaultSymbol") and renderer.get("defaultSymbol"):
                ranges.append(
                    {
                        "min": ranges[-1]["max"] if ranges else 0.0,
                        "max": None,
                        "label": renderer.get("defaultLabel", ""),
                        "symbol": _cim_symbol_from_reference(renderer["defaultSymbol"]),
                    }
                )
            spec["ranges"] = ranges
        else:
            raise StyleError("Unsupported CIM renderer type: %r" % rtype)
        label_classes = layer.get("labelClasses") or []
        if label_classes:
            expr = label_classes[0].get("expression") or ""
            m = re.match(r"^\s*\$feature\.([A-Za-z_][A-Za-z0-9_]*)\s*$", expr)
            if m:
                spec["label"] = {"column": m.group(1)}
                desc = label_classes[0].get("description") or ""
                for line in desc.splitlines():
                    line = line.strip()
                    wm = re.match(r"^d\.style filter:\s*(.+)$", line)
                    if wm:
                        spec["label"]["where"] = wm.group(1).strip()
                    lm = re.match(r"^d\.style label:\s*(\{.*\})$", line)
                    if lm:
                        try:
                            spec["label"].update(json.loads(lm.group(1)))
                        except ValueError:
                            pass
    else:
        raise StyleError("Unsupported CIM layer type: %r" % ltype)
    validate_spec(spec)
    return spec
