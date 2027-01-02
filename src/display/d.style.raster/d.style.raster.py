#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
############################################################################
#
# MODULE:       d.style.raster
# AUTHOR(S):    Xu Jian (徐健), Gannan Normal University (赣南师范大学)
#               Advisor: Wang Dehui (王德辉)
# PURPOSE:      Render a raster map from a declarative colour/style specification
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
# % description: Render a raster map from a declarative colour/style specification.
# % keyword: display
# % keyword: raster
# % keyword: style
# %end
# %option
# % key: map
# % type: string
# % gisprompt: old,cell,raster
# % description: Name of raster map to render
# % required: yes
# %end
# %option
# % key: style
# % type: string
# % gisprompt: old,file,file
# % description: Style specification file (JSON or YAML)
# % required: no
# %end
# %option
# % key: rules
# % type: string
# % gisprompt: old,file,file
# % description: r.colors-compatible rules file (alternative to style=)
# % required: no
# %end
# %option
# % key: opacity
# % type: double
# % description: Approximate transparency (0-1); pre-blends colours when needed
# % options: 0-1
# % required: no
# %end
# %option
# % key: output_sld
# % type: string
# % gisprompt: new,file,file
# % description: Export colour rules as OGC SLD
# % required: no
# %end
# %option
# % key: output_qml
# % type: string
# % gisprompt: new,file,file
# % description: Export colour rules as QGIS QML colour ramp
# % required: no
# %end
# %option
# % key: output_rules
# % type: string
# % gisprompt: new,file,file
# % description: Save the generated r.colors rules file
# % required: no
# %end
# %flag
# % key: n
# % description: Dry run - print generated commands without executing
# %end
# %flag
# % key: f
# % description: Fit computational region aspect to the headless PNG canvas (headless only)
# %end

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import d_style_core as core
except ImportError:
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _gisbase = os.environ.get("GISBASE")
    for _candidate in (
        os.path.join(_root, "etc", "d.style.raster"),
        os.path.join(_gisbase, "etc", "d.style.raster") if _gisbase else None,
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


def main():
    options, flags = core.parse_args(gs)
    if not options["style"] and not options["rules"]:
        gs.fatal("Either style= or rules= is required")
    if flags.get("f") and not flags.get("n"):
        core.fit_render_region(gs)
    rules_path = None
    default_color = None
    try:
        if options["style"]:
            spec = core.load_spec(options["style"])
            result = core.compile_raster(
                spec,
                map_name=options["map"],
                gs=gs,
                opacity=float(options["opacity"]) if options["opacity"] else None,
            )
            rules = result["rules"]
            commands = result["commands"]
            default_color = result.get("default_color")
        else:
            rules = []
            with open(options["rules"], "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.split("#", 1)[0].strip()
                    parts = line.split()
                    if len(parts) >= 2:
                        rules.append((parts[0], core.parse_color(parts[1]), ""))
            commands = [
                {"module": "d.rast", "args": {"map": options["map"]}, "label": ""}
            ]

        if rules:
            fd, rules_path = tempfile.mkstemp(prefix="dstyle_rast_", suffix=".rules")
            os.close(fd)
            core.write_color_rules(rules, rules_path, default_color=default_color)
            color_cmd = {
                "module": "r.colors",
                "args": {"map": options["map"], "rules": rules_path},
                "label": "apply colour table",
            }
            if options["output_rules"]:
                core.write_color_rules(
                    rules, options["output_rules"], default_color=default_color
                )
            commands.insert(0, color_cmd)

        if options["output_sld"]:
            spec_out = {
                "version": core.SPEC_VERSION,
                "name": options["map"],
                "renderer": "single",
                "raster": {
                    "colors": [
                        {"value": v, "color": c, "label": l} for v, c, l in rules
                    ]
                },
            }
            core.spec_to_sld(spec_out, options["output_sld"])
            gs.message("Wrote SLD -> %s" % options["output_sld"])
        if options["output_qml"]:
            colors = [c for _v, c, _l in rules] or ["#000000", "#ffffff"]
            core.write_palette_qml(
                colors,
                options["output_qml"],
                values=[_v for _v, _c, _l in rules] if rules else None,
                labels=[_l for _v, _c, _l in rules] if rules else None,
            )
            gs.message("Wrote QML colour ramp -> %s" % options["output_qml"])

        if not flags.get("n"):
            core.region_extent_warning("raster", options["map"], gs)
        for cmd in commands:
            line = (
                cmd["module"]
                + " "
                + " ".join("%s=%s" % (k, v) for k, v in cmd["args"].items())
            )
            gs.message(
                "%s%s" % (line, "   # %s" % cmd["label"] if cmd["label"] else "")
            )
            if not flags.get("n"):
                gs.run_command(cmd["module"], **cmd["args"])
    except core.StyleError as exc:
        gs.fatal("Invalid style specification: %s" % exc)
    finally:
        # Always remove the generated temporary rules file, including dry-run
        # and failed executions; only an explicit output_rules= is kept.
        if rules_path and os.path.isfile(rules_path):
            try:
                os.remove(rules_path)
            except OSError:
                pass


if __name__ == "__main__":
    main()
