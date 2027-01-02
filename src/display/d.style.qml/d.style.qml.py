#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
############################################################################
#
# MODULE:       d.style.qml
# AUTHOR(S):    Xu Jian (徐健), Gannan Normal University (赣南师范大学)
#               Advisor: Wang Dehui (王德辉)
# PURPOSE:      Convert styles between GRASS d.style specifications, QGIS QML and OGC SLD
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
# % description: Convert styles between GRASS d.style specifications, QGIS QML and OGC SLD.
# % keyword: display
# % keyword: style
# % keyword: qgis
# %end
# %option
# % key: input
# % type: string
# % gisprompt: old,file,file
# % description: Input file (.json/.yaml/.qml/.sld)
# % required: yes
# %end
# %option
# % key: output
# % type: string
# % gisprompt: new,file,file
# % description: Output file (.json/.qml/.sld)
# % required: yes
# %end
# %option
# % key: direction
# % type: string
# % description: Conversion direction (auto detects from extensions if omitted)
# % options: auto,qml2style,style2qml,style2sld,sld2style
# % answer: auto
# % required: no
# %end
# %flag
# % key: p
# % description: Pretty-print the resulting style specification to stdout
# %end

import json
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import d_style_core as core
except ImportError:
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _gisbase = os.environ.get("GISBASE")
    for _candidate in (
        os.path.join(_root, "etc", "d.style.qml"),
        os.path.join(_gisbase, "etc", "d.style.qml") if _gisbase else None,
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


def main():
    options, flags = core.parse_args(gs)
    src, dst = options["input"], options["output"]
    direction = options["direction"]
    if direction == "auto":
        pair = (_ext(src), _ext(dst))
        mapping = {
            (".qml", ".json"): "qml2style",
            (".qml", ".yaml"): "qml2style",
            (".json", ".qml"): "style2qml",
            (".yaml", ".qml"): "style2qml",
            (".json", ".sld"): "style2sld",
            (".yaml", ".sld"): "style2sld",
            (".sld", ".json"): "sld2style",
            (".sld", ".yaml"): "sld2style",
        }
        direction = mapping.get(pair)
        if not direction:
            gs.fatal(
                "Cannot infer direction for %s -> %s; set direction= explicitly"
                % (pair[0], pair[1])
            )

    try:
        spec = _convert(direction, src, dst)
    except (core.StyleError, OSError, ET.ParseError) as exc:
        gs.fatal("Style conversion failed: %s" % exc)
    if flags.get("p") and spec is not None:
        gs.message(json.dumps(spec, ensure_ascii=False, indent=2))
    gs.message("Converted %s -> %s (%s)" % (src, dst, direction))


def _convert(direction, src, dst):
    """Perform one conversion; return the parsed spec for -p when applicable."""
    if direction in ("qml2style", "sld2style"):
        spec = (
            core.qml_to_spec(src) if direction == "qml2style" else core.sld_to_spec(src)
        )
        if _ext(dst) in (".yaml", ".yml"):
            try:
                import yaml
            except ImportError:
                gs.fatal("YAML output requires PyYAML")
            with open(dst, "w", encoding="utf-8") as fh:
                yaml.safe_dump(spec, fh, allow_unicode=True, sort_keys=False)
        else:
            core.save_spec(spec, dst)
        return spec
    if direction == "style2qml":
        core.spec_to_qml(core.load_spec(src), dst)
    elif direction == "style2sld":
        core.spec_to_sld(core.load_spec(src), dst)
    else:
        gs.fatal("Unsupported direction: %s" % direction)
    return None


if __name__ == "__main__":
    main()
