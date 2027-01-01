#!/usr/bin/env python3
# -*- coding: utf-8 -*-
###############################################################################
#
# MODULE:       g.qgisproject
#
# AUTHOR(S):    g.qgisproject contributors
#
# PURPOSE:      Convert QGIS projects to GRASS GIS workspaces and back,
#               including style semantics mapping and version compatibility.
#
# COPYRIGHT:    (C) 2026 g.qgisproject contributors
#               This program is free software under the GNU General Public
#               License (>=v2). Read the file COPYING that comes with GRASS
#               for details.
#
###############################################################################

#%Module
#% description: QGIS project to GRASS workspace conversion and back
#% keyword: general
#% keyword: workspace
#% keyword: qgis
#% keyword: import
#% keyword: export
#%End
#%option
#% key: action
#% type: string
#% description: Conversion direction
#% options: to-grass,to-qgis,diagnose
#% answer: to-grass
#%End
#%option
#% key: qgs
#% type: string
#% description: QGIS project file (.qgs or .qgz), input or output
#%End
#%option
#% key: gxw
#% type: string
#% description: GRASS workspace file (.gxw), input or output
#%End
#%option
#% key: database
#% type: string
#% description: GRASS database (default: current session)
#%End
#%option
#% key: location
#% type: string
#% description: GRASS location (default: current session)
#%End
#%option
#% key: mapset
#% type: string
#% description: GRASS mapset (default: current session)
#%End
#%option
#% key: sidecars
#% type: string
#% description: Directory with r.colors rules sidecars for action=to-qgis
#%End

import os
import re
import sys

import grass.script as gs

PGM = "g.qgisproject"

# Script.make installs ETCFILES into $GISBASE/etc/<module>/; when running
# directly from the source tree, the modules live next to this script.
ETC_DIR = os.path.join(os.environ.get("GISBASE", ""), "etc", PGM)
if not os.path.isdir(ETC_DIR):
    ETC_DIR = os.path.dirname(os.path.abspath(__file__))
if ETC_DIR not in sys.path:
    sys.path.insert(0, ETC_DIR)

from compat import diagnostic_lines, make_profile  # noqa: E402
from converter import ConvertOptions, grass_to_qgis, qgis_to_grass  # noqa: E402
from gxw import parse_gxw  # noqa: E402
from qgs_reader import read_qgs_xml  # noqa: E402


def current_session(overrides):
    values = {"database": "", "location": "", "mapset": ""}
    gisrc = os.environ.get("GISRC")
    if gisrc and os.path.isfile(gisrc):
        with open(gisrc, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if ":" in line:
                    key, value = line.split(":", 1)
                    values[{"GISDBASE": "database", "LOCATION_NAME": "location",
                            "MAPSET": "mapset"}.get(key.strip(), key.strip())] = value.strip()
    for key in values:
        if overrides.get(key):
            values[key] = overrides[key]
    return values


def command_for_display(cmd, base_dir):
    """Make the r.colors rules= path runnable from any working directory."""
    match = re.search(r"rules=(\S+)\s*$", cmd)
    if match and not os.path.isabs(match.group(1)):
        candidate = os.path.join(base_dir, match.group(1))
        if os.path.isfile(candidate):
            return cmd[:match.start(1)] + candidate + cmd[match.end(1):]
    return cmd


def report_items(report, base_dir):
    for item in report.items:
        gs.message("%s/%s %s -> %s | %s" % (
            item.action, item.fidelity, item.source_name, item.target_name,
            "; ".join(item.notes)))
    for cmd in report.generated_commands:
        gs.message("GRASS COMMAND: " + command_for_display(cmd, base_dir))


def main():
    options, _flags = gs.parser()
    action = options["action"]

    if action == "to-grass":
        qgs, gxw = options["qgs"], options["gxw"]
        if not qgs or not os.path.isfile(qgs):
            gs.fatal("qgs= must point to an existing QGIS project")
        if not gxw:
            gs.fatal("gxw= is required for action=to-grass")
        session = current_session(options)
        if not all(session.values()):
            gs.fatal("Incomplete GRASS session; set database=, location=, mapset=")
        _xml, report = qgis_to_grass(qgs, session, gxw, ConvertOptions())
        report_items(report, os.path.dirname(os.path.abspath(gxw)))
        gs.message("Written: " + gxw)

    elif action == "to-qgis":
        gxw, qgs = options["gxw"], options["qgs"]
        if not gxw or not os.path.isfile(gxw):
            gs.fatal("gxw= must point to an existing GRASS workspace")
        if not qgs:
            gs.fatal("qgs= is required for action=to-qgis")
        sidecars = options["sidecars"] or None
        _xml, report = grass_to_qgis(gxw, qgs, ConvertOptions(), sidecar_dir=sidecars)
        report_items(report, os.path.dirname(os.path.abspath(qgs)))
        gs.message("Written: " + qgs)

    else:  # diagnose
        qgs, gxw = options["qgs"], options["gxw"]
        if qgs and os.path.isfile(qgs):
            profile = make_profile(qgs_xml=read_qgs_xml(qgs), grass_generation="grass8")
            for line in diagnostic_lines(profile):
                gs.message(line)
        elif gxw and os.path.isfile(gxw):
            ws = parse_gxw(gxw)
            gs.message("GRASS workspace: %d display layers" % len(ws.layers))
            for layer in ws.layers:
                gs.message("  %s %s" % (layer.module, layer.params.get("map", "")))
        else:
            gs.fatal("diagnose needs an existing qgs= or gxw= file")


if __name__ == "__main__":
    main()
