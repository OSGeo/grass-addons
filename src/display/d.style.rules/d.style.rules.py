#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
############################################################################
#
# MODULE:       d.style.rules
# AUTHOR(S):    Xu Jian (徐健), Gannan Normal University (赣南师范大学)
#               Advisor: Wang Dehui (王德辉)
# PURPOSE:      Render a vector map using a declarative rule-based style specification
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
# % description: Render a vector map using a declarative rule-based style specification.
# % keyword: display
# % keyword: vector
# % keyword: style
# %end
# %option
# % key: map
# % type: string
# % gisprompt: old,vector,vector
# % description: Name of vector map to render
# % required: yes
# %end
# %option
# % key: style
# % type: string
# % gisprompt: old,file,file
# % description: Style specification file (JSON or YAML)
# % required: yes
# %end
# %option
# % key: layer
# % type: integer
# % description: Layer number of the vector map
# % answer: 1
# % required: no
# %end
# %option
# % key: where
# % type: string
# % description: Additional SQL WHERE condition applied to every rule
# % required: no
# %end
# %option
# % key: cats
# % type: string
# % description: Additional category list applied to every rule
# % required: no
# %end
# %option
# % key: scale
# % type: double
# % description: Current map scale denominator for scale-dependent rules
# % required: no
# %end
# %option
# % key: opacity
# % type: double
# % description: Approximate opacity (0-1) pre-blended onto white
# % options: 0-1
# % required: no
# %end
# %option
# % key: output
# % type: string
# % gisprompt: new,file,file
# % description: Save the compiled command list as JSON
# % required: no
# %end
# %flag
# % key: n
# % description: Dry run - print generated d.vect commands without executing
# %end
# %flag
# % key: f
# % description: Fit computational region aspect to the headless PNG canvas (headless only)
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
        os.path.join(_root, "etc", "d.style.rules"),
        os.path.join(_gisbase, "etc", "d.style.rules") if _gisbase else None,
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


def fmt_cmd(cmd):
    parts = [cmd["module"]]
    for k, v in cmd["args"].items():
        s = str(v)
        if any(ch in s for ch in (" ", "'", '"')):
            s = "'" + s.replace("'", "'\\''") + "'"
        parts.append("%s=%s" % (k, s))
    return " ".join(parts)


def _make_runner():
    """Run compiled display commands, overlaying them in headless PNG mode.

    GRASS' immediate PNG driver overwrites GRASS_RENDER_FILE on every draw
    unless GRASS_RENDER_FILE_READ=TRUE is set, which would keep only the last
    rule. Start from a clean canvas, then enable read-back from the second
    rule onward so multiple rules accumulate in one PNG.
    """
    state = {"count": 0}

    def runner(module, **kwargs):
        if state["count"] == 0:
            core.reset_headless_render()
        else:
            core.enable_headless_overlay()
        gs.run_command(module, **kwargs)
        state["count"] += 1

    return runner


def main():
    options, flags = core.parse_args(gs)
    if flags.get("f") and not flags.get("n"):
        core.fit_render_region(gs)
    try:
        spec = core.load_spec(options["style"])
        commands = core.compile_vector(
            spec,
            map_name=options["map"],
            layer=int(options["layer"]) if options["layer"] else 1,
            where=options["where"] or None,
            cats=options["cats"] or None,
            scale=float(options["scale"]) if options["scale"] else None,
            opacity=float(options["opacity"]) if options["opacity"] else None,
            dry_run=bool(flags.get("n")),
            run=None if flags.get("n") else _make_runner(),
            dpi=core.render_dpi(gs),
        )
    except core.StyleError as exc:
        gs.fatal("Invalid style specification: %s" % exc)
    if not flags.get("n"):
        core.region_extent_warning("vector", options["map"], gs)
    if flags.get("n") or options["output"]:
        for cmd in commands:
            gs.message(
                "%s%s"
                % (fmt_cmd(cmd), "   # %s" % cmd["label"] if cmd["label"] else "")
            )
    if options["output"]:
        with open(options["output"], "w", encoding="utf-8") as fh:
            json.dump(commands, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        gs.message("Compiled %d command(s) -> %s" % (len(commands), options["output"]))
    elif not flags.get("n"):
        gs.message("Rendered %d rule(s) for <%s>" % (len(commands), options["map"]))


if __name__ == "__main__":
    main()
