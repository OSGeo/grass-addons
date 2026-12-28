#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
############################################################################
#
# MODULE:       r.colors.palette
# AUTHOR(S):    Xu Jian (徐健), Gannan Normal University (赣南师范大学)
#               Advisor: Wang Dehui (王德辉)
# PURPOSE:      Generate colour palettes and export r.colors rules, CPT, GPL, QML or HTML preview
# COPYRIGHT:    (C) 2026 Xu Jian
#
# This program is free software under the GNU General Public
# License (>=v2). Read the file COPYING that comes with GRASS
# for details.
#
#############################################################################
#
# %module
# % description: Generate colour palettes and export r.colors rules, CPT, GPL, QML or HTML preview.
# % keyword: display
# % keyword: color
# % keyword: style
# %end
# %option
# % key: palette
# % type: string
# % description: Named palette (viridis, plasma, blues, greens, set3, colorblind)
# % options: viridis,plasma,blues,greens,set3,colorblind
# % answer: viridis
# % required: no
# %end
# %option
# % key: colors
# % type: string
# % description: Comma-separated HEX colours overriding palette=
# % required: no
# %end
# %option
# % key: n
# % type: integer
# % description: Number of colours to generate (resampled from the palette)
# % answer: 7
# % required: no
# %end
# %option
# % key: min
# % type: double
# % description: Minimum raster value for generated r.colors rules
# % answer: 0
# % required: no
# %end
# %option
# % key: max
# % type: double
# % description: Maximum raster value for generated r.colors rules
# % answer: 100
# % required: no
# %end
# %option
# % key: output
# % type: string
# % gisprompt: new,file,file
# % description: Output file (.rules/.cpt/.gpl/.qml/.html/.json)
# % required: no
# %end
# %option
# % key: apply
# % type: string
# % gisprompt: old,cell,raster
# % description: Apply the generated colour rules to this raster map
# % required: no
# %end
# %flag
# % key: r
# % description: Reverse colour order
# %end
# %flag
# % key: p
# % description: Print colour list to stdout
# %end

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import d_style_core as core
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import d_style_core as core

try:
    import grass.script as gs
except ImportError:
    gs = None


def main():
    options, flags = core.parse_args(gs)
    hex_colors = (
        [c.strip() for c in options["colors"].split(",")] if options["colors"] else None
    )
    colors = core.generate_palette(
        name=options["palette"],
        hex_colors=hex_colors,
        n=int(options["n"]) if options["n"] else 7,
        reverse=bool(flags["r"]),
    )
    if flags["p"] or not options["output"]:
        for i, col in enumerate(colors):
            gs.message("%d: %s" % (i, col))

    vmin = float(options["min"])
    vmax = float(options["max"])
    span = max(1, len(colors) - 1)
    rules = [
        (vmin + (vmax - vmin) * i / float(span), col, "")
        for i, col in enumerate(colors)
    ]

    out = options["output"]
    rules_path = None
    temp_rules = False
    if out:
        ext = os.path.splitext(out)[1].lower()
        if ext == ".cpt":
            core.write_cpt(colors, out)
        elif ext == ".gpl":
            core.write_gpl(colors, out)
        elif ext == ".qml":
            core.write_palette_qml(colors, out)
        elif ext == ".html":
            core.write_palette_html(colors, out)
        elif ext == ".json":
            with open(out, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "palette": options["palette"],
                        "colors": colors,
                        "rules": [{"value": v, "color": c} for v, c, _l in rules],
                    },
                    fh,
                    ensure_ascii=False,
                    indent=2,
                )
                fh.write("\n")
        else:
            core.write_color_rules(rules, out)
            rules_path = out
        gs.message("Wrote %d colours -> %s" % (len(colors), out))

    if options["apply"]:
        if not rules_path:
            fd, rules_path = tempfile.mkstemp(prefix="dstyle_pal_", suffix=".rules")
            os.close(fd)
            core.write_color_rules(rules, rules_path)
            temp_rules = True
        try:
            gs.run_command("r.colors", map=options["apply"], rules=rules_path)
            gs.message("Applied %d colours to <%s>" % (len(colors), options["apply"]))
        finally:
            if temp_rules and os.path.isfile(rules_path):
                try:
                    os.remove(rules_path)
                except OSError:
                    pass


if __name__ == "__main__":
    main()
