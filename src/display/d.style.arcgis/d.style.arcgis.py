#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
############################################################################
#
# MODULE:       d.style.arcgis
# AUTHOR(S):    Xu Jian (徐健), Gannan Normal University (赣南师范大学)
#               Advisor: Wang Dehui (王德辉)
# PURPOSE:      Convert d.style specifications to ArcGIS Pro CIM (.lyrx) /
#               colour map (.clr) and back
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
# %module
# % description: Convert d.style specifications to ArcGIS Pro CIM (.lyrx) / .clr and back.
# % keyword: display
# % keyword: color
# % keyword: style
# %end
# %option
# % key: map
# % type: string
# % gisprompt: old,cell,raster
# % description: GRASS raster map whose colour table is exported
# % required: no
# %end
# %option
# % key: input
# % type: string
# % gisprompt: old,file,file
# % description: Input file (.json/.yaml/.lyrx/.clr); overrides map=
# % required: no
# %end
# %option
# % key: output
# % type: string
# % gisprompt: new,file,file
# % description: Output file (.lyrx/.clr/.json/.yaml)
# % required: yes
# %end
# %option
# % key: format
# % type: string
# % description: Output format (auto detects from output extension)
# % options: auto,arcgis_lyrx,arcgis_clr,style,envi_color_table,envi_class_lookup
# % answer: auto
# % required: no
# %end
# %option
# % key: geometry
# % type: string
# % description: Geometry type for vector CIM layers
# % options: polygon,line,point
# % answer: polygon
# % required: no
# %end
# %flag
# % key: p
# % description: Print the resulting style specification to stdout
# %end

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import d_style_core as core
except ImportError:
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _gisbase = os.environ.get("GISBASE")
    for _candidate in (
        os.path.join(_root, "etc", "d.style.arcgis"),
        os.path.join(_gisbase, "etc", "d.style.arcgis") if _gisbase else None,
        _root,
    ):
        if _candidate and os.path.isdir(_candidate):
            sys.path.insert(0, _candidate)
            break
    import d_style_core as core

try:
    import grass.script as gs
except ImportError:
    gs = None


def _ext(path):
    return os.path.splitext(path)[1].lower()


def _parse_colr(path):
    """Read a GRASS raster ``colr`` file into (spec, entries)."""
    return core.parse_grass_colr(path)


def _spec_from_map(map_name):
    """Locate and parse the GRASS colr file of ``map_name``."""
    return core.grass_colr_for_map(gs, map_name)


def _spec_from_input(path):
    """Load any supported input format into (spec, original_entries)."""
    ext = _ext(path)
    if ext in (".json", ".yaml", ".yml"):
        return core.load_spec(path), None
    if ext == ".lyrx":
        return core.cim_lyrx_to_spec(path), None
    if ext == ".clr":
        entries = core.read_arcgis_clr(path)
        pairs = [(int(v), entries[v]) for v in sorted(entries)]
        return core.arcgis_clr_to_spec(entries), pairs
    if ext == ".hdr":
        colors = core.read_envi_color_table(path)
        categorical = core.envi_header_kind(path) == "class_lookup"
        return core.envi_color_table_to_spec(colors, categorical=categorical), list(
            enumerate(colors)
        )
    raise core.StyleError("Unsupported input extension: %s" % (ext or "(none)"))


def _discrete_colors(spec, entries):
    """Return discrete (value, colour) pairs when available, else None."""
    return core.discrete_color_entries(spec, entries)


def _labels_from_spec(spec, discrete):
    """Return class labels from a categorical raster spec when they align."""
    cols = (spec.get("raster") or {}).get("colors") or []
    if len(cols) != len(discrete) or not discrete:
        return None
    labels = [c.get("label") for c in cols]
    if any(label is None or label == "" for label in labels):
        return None
    return [str(label) for label in labels]


def _detect_format(fmt, output):
    if fmt and fmt != "auto":
        return fmt
    ext = _ext(output)
    if ext == ".lyrx":
        return "arcgis_lyrx"
    if ext == ".clr":
        return "arcgis_clr"
    if ext == ".hdr":
        return "envi_color_table"
    if ext in (".json", ".yaml", ".yml"):
        return "style"
    raise core.StyleError(
        "Cannot infer format for %s; set format= explicitly" % (ext or "(none)")
    )


def main():
    options, flags = core.parse_args(gs)
    src_map = options["map"]
    src_file = options["input"]
    output = options["output"]
    fmt = _detect_format(options["format"], output)
    geometry = options["geometry"]
    if not src_file and not src_map:
        gs.fatal("Either map= or input= must be provided")
    try:
        if src_file:
            spec, entries = _spec_from_input(src_file)
        else:
            spec, entries = _spec_from_map(src_map)
        if fmt == "style":
            core.save_spec(spec, output)
        elif fmt == "arcgis_lyrx":
            core.spec_to_cim_lyrx(spec, output, geometry=geometry)
        elif fmt == "arcgis_clr":
            discrete = _discrete_colors(spec, entries)
            if discrete:
                colors = [c for _v, c in discrete]
                core.write_arcgis_clr(
                    colors,
                    output,
                    start=int(discrete[0][0]),
                    values=[v for v, _c in discrete],
                )
            else:
                colors = core.raster_spec_to_256_colors(spec)
                core.write_arcgis_clr(colors, output)
        elif fmt == "envi_color_table":
            colors = core.raster_spec_to_256_colors(spec)
            core.write_envi_color_table(colors, output)
        elif fmt == "envi_class_lookup":
            discrete = _discrete_colors(spec, entries)
            if discrete:
                colors = [c for _v, c in discrete]
                core.write_envi_class_lookup(
                    colors, output, labels=_labels_from_spec(spec, discrete)
                )
            else:
                colors = core.raster_spec_to_256_colors(spec)
                core.write_envi_class_lookup(colors, output)
        else:
            raise core.StyleError("Unsupported format: %s" % fmt)
    except (core.StyleError, OSError, ValueError) as exc:
        gs.fatal("ArcGIS CIM conversion failed: %s" % exc)

    if flags.get("p"):
        gs.message(json.dumps(spec, ensure_ascii=False, indent=2))
    gs.message("Wrote %s (%s)" % (output, fmt))


if __name__ == "__main__":
    main()
