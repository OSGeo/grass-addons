#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
############################################################################
#
# MODULE:       d.style.symbol
# AUTHOR(S):    Xu Jian (徐健), Gannan Normal University (赣南师范大学)
#               Advisor: Wang Dehui (王德辉)
# PURPOSE:      Browse, preview and export GRASS native ASCII/SVG symbol catalogue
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
# % description: Browse, preview and export GRASS native ASCII/SVG symbol catalogue.
# % keyword: display
# % keyword: symbol
# % keyword: style
# %end
# %option
# % key: pattern
# % type: string
# % description: Filter symbols by name substring or prefix (e.g. basic/, transport/)
# % required: no
# %end
# %option
# % key: output
# % type: string
# % gisprompt: new,file,file
# % description: Export symbol catalogue as JSON or CSV
# % required: no
# %end
# %option
# % key: preview
# % type: string
# % gisprompt: new,file,file
# % description: Export an offline HTML preview sheet of matching symbols
# % required: no
# %end
# %flag
# % key: l
# % description: List matching symbols
# %end

import csv
import html
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import d_style_core as core
except ImportError:
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _gisbase = os.environ.get("GISBASE")
    for _candidate in (
        os.path.join(_root, "etc", "d.style.symbol"),
        os.path.join(_gisbase, "etc", "d.style.symbol") if _gisbase else None,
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


def _symbol_path(root, sym):
    """Resolve a symbol name to its file (GRASS native has no extension)."""
    base = os.path.join(root, *sym.split("/"))
    if os.path.isfile(base):
        return base
    svg = base + ".svg"
    return svg if os.path.isfile(svg) else base


def _symbol_preview(path):
    """Return inline HTML for an SVG symbol or a compact native ASCII definition."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return ""
    if path.lower().endswith(".svg") or "<svg" in text[:200].lower():
        # Local symbol files are trusted, but strip executable script blocks
        # before embedding the markup into the offline HTML preview sheet.
        return re.sub(
            r"<script\b[^>]*>.*?</script>", "", text, flags=re.IGNORECASE | re.DOTALL
        )
    return '<pre class="native">%s</pre>' % html.escape(text[:400])


def main():
    options, flags = core.parse_args(gs)
    gisbase = os.environ.get("GISBASE", "")
    root = os.path.join(gisbase, "etc", "symbol") if gisbase else ""
    symbols = core.list_symbols(gisbase=gisbase)
    if options["pattern"]:
        pat = options["pattern"].lower()
        symbols = [s for s in symbols if pat in s.lower()]

    if flags.get("l") or (not options["output"] and not options["preview"]):
        for sym in symbols:
            gs.message(sym)
        gs.message("Total: %d symbol(s)" % len(symbols))

    if options["output"]:
        path = options["output"]
        if path.lower().endswith(".csv"):
            with open(path, "w", encoding="utf-8", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["symbol", "symbol_path"])
                for sym in symbols:
                    w.writerow([sym, _symbol_path(root, sym)])
        else:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(
                    {"count": len(symbols), "symbols": symbols},
                    fh,
                    ensure_ascii=False,
                    indent=2,
                )
                fh.write("\n")
        gs.message("Wrote catalogue -> %s" % path)

    if options["preview"]:
        cards = []
        for sym in symbols:
            preview = _symbol_preview(_symbol_path(root, sym))
            cards.append(
                '<div class="card"><div class="icon">%s</div><code>%s</code></div>'
                % (preview, html.escape(sym))
            )
        page = (
            '<!DOCTYPE html><html lang="en"><meta charset="utf-8">'
            "<title>GRASS Symbol Catalogue</title><style>body{font:13px system-ui,sans-serif;margin:20px}"
            ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:10px}"
            ".card{border:1px solid #ddd;border-radius:6px;padding:8px;text-align:center}"
            ".icon{height:56px;display:flex;align-items:center;justify-content:center;overflow:hidden}"
            ".icon svg{max-width:36px;max-height:36px}"
            ".native{font:9px monospace;text-align:left;margin:0;white-space:pre-wrap}</style>"
            '<h3>GRASS Symbol Catalogue (%d)</h3><div class="grid">%s</div></html>'
            % (len(symbols), "\n".join(cards))
        )
        with open(options["preview"], "w", encoding="utf-8") as fh:
            fh.write(page)
        gs.message("Wrote symbol preview -> %s" % options["preview"])

    if not gisbase or not os.path.isdir(root):
        gs.warning(
            "GISBASE symbol directory not found; set GISBASE to a GRASS installation"
        )


if __name__ == "__main__":
    main()
