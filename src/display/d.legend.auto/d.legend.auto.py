#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
############################################################################
#
# MODULE:       d.legend.auto
# AUTHOR(S):    Xu Jian (徐健), Gannan Normal University (赣南师范大学)
#               Advisor: Wang Dehui (王德辉)
# PURPOSE:      Derive map legend entries and draw cartographic annotations from a style specification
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
# % description: Derive map legend entries and draw cartographic annotations from a style specification.
# % keyword: display
# % keyword: legend
# % keyword: style
# %end
# %option
# % key: style
# % type: string
# % gisprompt: old,file,file
# % description: Style specification file (JSON or YAML)
# % required: yes
# %end
# %option
# % key: extra_style
# % type: string
# % description: Additional overlay style file(s) for the legend, separated by semicolons
# % required: no
# %end
# %option
# % key: map
# % type: string
# % gisprompt: old,cell,raster
# % description: Categorical raster map used to read full class names via r.category
# % required: no
# %end
# %option
# % key: title
# % type: string
# % description: Legend title (defaults to the style's legend.title or name)
# % required: no
# %end
# %option
# % key: format
# % type: string
# % description: Output format
# % options: json,psmap,dlegend
# % answer: psmap
# % required: no
# %end
# %option
# % key: output
# % type: string
# % gisprompt: new,file,file
# % description: Output file (stdout if omitted)
# % required: no
# %end
# %option
# % key: at
# % type: string
# % description: Legend position (upper_left, upper_right, lower_left, lower_right or x,y percent)
# % answer: upper_right
# % required: no
# %end
# %option
# % key: map_title
# % type: string
# % description: Title banner drawn across the top of the PNG canvas (with -d)
# % required: no
# %end
# %option
# % key: scalebar
# % type: double
# % description: Scale bar length in map units drawn on the PNG canvas (with -d)
# % required: no
# %end
# %option
# % key: scalebar_unit
# % type: string
# % description: Unit label for the scale bar
# % answer: m
# % required: no
# %end
# %flag
# % key: d
# % description: Draw legend, title banner, scale bar and north arrow directly on the active headless PNG
# %end
# %flag
# % key: n
# % description: Draw a compact north arrow (with -d)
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
        os.path.join(_root, "etc", "d.legend.auto"),
        os.path.join(_gisbase, "etc", "d.legend.auto") if _gisbase else None,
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


def _position(at):
    """Accept a named corner or 'x,y' percentage pair."""
    if not at:
        return "upper_right"
    if at in ("upper_left", "upper_right", "lower_left", "lower_right"):
        return at
    parts = [p.strip() for p in at.split(",")]
    if len(parts) == 2:
        try:
            return (float(parts[0]), float(parts[1]))
        except ValueError:
            pass
    if gs is not None:
        gs.warning("Unknown legend position '%s'; using upper_right" % at)
    return "upper_right"


def _scalebar_spec(distance, unit, gs):
    """Convert a scale-bar distance in map units to a PNG drawing spec."""
    if not distance or gs is None:
        return None
    try:
        reg = gs.region()
        map_width = float(reg["e"]) - float(reg["w"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if map_width <= 0:
        return None
    return {
        "distance": float(distance),
        "map_width": map_width,
        "unit": unit or "m",
        "at": "lower_left",
    }


def main():
    options, flags = core.parse_args(gs)
    try:
        specs = [core.load_spec(options["style"])]
        for extra in (options.get("extra_style") or "").split(";"):
            extra = extra.strip()
            if extra:
                specs.append(core.load_spec(extra))
        spec = specs[0]
        categories = {}
        if options.get("map"):
            categories = core.raster_category_labels(options["map"], gs)
        entries = core.legend_entries_merged(specs, categories)
    except core.StyleError as exc:
        gs.fatal("Invalid style specification: %s" % exc)
    title = (
        options["title"]
        or spec.get("legend", {}).get("title")
        or spec.get("name", "Legend")
    )

    if flags.get("d"):
        png = core.headless_render_file()
        if not png:
            gs.fatal(
                "No GRASS_RENDER_FILE is active; -d only draws on a headless PNG canvas"
            )
        if not os.path.isfile(png):
            gs.fatal(
                "Headless PNG canvas <%s> does not exist yet; draw a map layer first"
                % png
            )
        try:
            core.draw_legend_on_png(
                png,
                entries,
                title=title,
                position=_position(options["at"]),
                map_title=options["map_title"],
                scalebar=_scalebar_spec(
                    options["scalebar"], options["scalebar_unit"], gs
                ),
                north=("lower_right" if flags.get("n") else False),
                dpi=core.render_dpi(gs),
            )
        except ImportError as exc:
            gs.fatal("Pillow (PIL) is required for -d drawing: %s" % exc)
        except OSError as exc:
            gs.fatal("Failed to annotate PNG <%s>: %s" % (png, exc))
        gs.message("Annotated <%s> with %d legend entry/entries" % (png, len(entries)))
        return

    fmt = options["format"]
    if fmt == "json":
        text = (
            json.dumps(
                {"title": title, "entries": entries}, ensure_ascii=False, indent=2
            )
            + "\n"
        )
    elif fmt == "psmap":
        text = core.legend_to_psmap(entries, title)
    elif fmt == "dlegend":
        lines = ["d.legend.vect at=5,95", "  # %s" % title]
        for entry in entries:
            lines.append("  # %s : %s" % (entry["label"], entry["color"]))
        text = "\n".join(lines) + "\n"
    else:
        gs.fatal("Unknown format: %s" % fmt)

    if options["output"]:
        with open(options["output"], "w", encoding="utf-8") as fh:
            fh.write(text)
        gs.message(
            "Wrote %d legend entry/entries -> %s" % (len(entries), options["output"])
        )
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
