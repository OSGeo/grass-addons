#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
############################################################################
#
# MODULE:       d.style.label
# AUTHOR(S):    Xu Jian (徐健), Gannan Normal University (赣南师范大学)
#               Advisor: Wang Dehui (王德辉)
# PURPOSE:      Draw expression-driven labels with GRASS simulated-annealing placement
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
# % description: Draw expression-driven labels with GRASS simulated-annealing placement.
# % keyword: display
# % keyword: vector
# % keyword: labels
# % keyword: style
# %end
# %option
# % key: map
# % type: string
# % gisprompt: old,vector,vector
# % description: Name of vector map to label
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
# % key: expression
# % type: string
# % description: Label expression, e.g. concat(name, ' (', pop, ')')
# % required: no
# %end
# %option
# % key: column
# % type: string
# % description: Existing attribute column to use as label text
# % required: no
# %end
# %option
# % key: where
# % type: string
# % description: SQL WHERE condition limiting which features are labelled
# % required: no
# %end
# %option
# % key: font
# % type: string
# % description: FreeType font name from $GISBASE/etc/fontcap, or 'auto' to pick one
# % answer: auto
# % required: no
# %end
# %option
# % key: size
# % type: double
# % description: Label size in map units (auto-estimated from current region if omitted)
# % required: no
# %end
# %option
# % key: size_px
# % type: double
# % description: Desired on-screen label height in pixels (converted to map units)
# % required: no
# %end
# %option
# % key: scale
# % type: double
# % description: Current map scale denominator for scale-dependent labels
# % required: no
# %end
# %option
# % key: label_map
# % type: string
# % description: Name of the temporary paint-label file
# % answer: d.style_labels
# % required: no
# %end
# %flag
# % key: c
# % description: Remove temporary attribute column created for an expression
# %end
# %flag
# % key: n
# % description: Dry run - print generated commands without executing
# %end

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import d_style_core as core
except ImportError:
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _gisbase = os.environ.get("GISBASE")
    for _candidate in (
        os.path.join(_root, "etc", "d.style.label"),
        os.path.join(_gisbase, "etc", "d.style.label") if _gisbase else None,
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


def _table_of(map_name):
    info = gs.vector_db(map_name)
    if not info:
        gs.fatal("Vector map <%s> has no attribute table" % map_name)
    return next(iter(info.values()))["table"]


def _drop_column(table, map_name, column):
    """Drop a temporary label column using SQLite/PostgreSQL-safe SQL first."""
    try:
        gs.run_command(
            "db.execute", sql="ALTER TABLE %s DROP COLUMN %s" % (table, column)
        )
    except Exception:
        gs.run_command("v.db.dropcolumn", map=map_name, columns=column)
    gs.message("Removed temporary column <%s>" % column)


def _ensure_temp_column(table, map_name, column):
    """Add the temporary label column, cleaning up any leftover from a crashed run."""
    cols = [
        c.strip().lower()
        for c in gs.read_command("db.columns", table=table).strip().splitlines()
    ]
    if column.lower() in cols:
        gs.warning(
            "Leftover temporary column <%s> found; dropping before rerun" % column
        )
        _drop_column(table, map_name, column)
    # ALTER TABLE through db.execute works on both SQLite and PostgreSQL and
    # avoids launching v.db.addcolumn.py as a nested Python add-on.
    gs.run_command(
        "db.execute", sql="ALTER TABLE %s ADD COLUMN %s TEXT" % (table, column)
    )


def _fontcap():
    cap = os.path.join(os.environ.get("GISBASE", ""), "etc", "fontcap")
    entries = []
    if os.path.isfile(cap):
        with open(cap, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.strip().split("|")
                if len(parts) >= 3 and parts[0] and not parts[0].startswith("#"):
                    entries.append(parts)
    return entries


def _pick_font(preferred=None, from_spec=None):
    """Resolve a FreeType font against $GISBASE/etc/fontcap (v.label.sa needs TTF)."""
    entries = _fontcap()
    ttf_all = [e[0] for e in entries if e[2] == "1"]
    ttf = [e[0] for e in entries if e[2] == "1" and len(e) > 3 and os.path.isfile(e[3])]
    if not ttf:
        ttf = ttf_all
    if not ttf:
        return preferred or from_spec or "romans"
    chosen = preferred or from_spec or "auto"
    if chosen.lower() == "auto":
        return ttf[0]
    if chosen in ttf_all:
        return chosen
    gs.warning(
        "Font '%s' is not an available FreeType font; using '%s'" % (chosen, ttf[0])
    )
    return ttf[0]


def _clear_label_file(name):
    """Remove stale paint-label files so an empty result is unambiguous."""
    for path in core.label_file_candidates(name, gs):
        if os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass


def _label_count(table, column, cond_sql=None):
    """Count non-empty label strings; returns 999 when the count is unknown."""
    if not table or not column or column.startswith("<"):
        return 999
    try:
        out = gs.read_command(
            "db.select",
            sql="SELECT COUNT(*) FROM %s WHERE %s IS NOT NULL AND TRIM(%s) <> ''"
            % (table, core._sql_ident(column), core._sql_ident(column)),
            quiet=True,
        ).strip()
        return int(out.splitlines()[-1].strip().split("|")[0])
    except (ValueError, IndexError, AttributeError, Exception):
        return 999


def _run_label_sa(args, label_file):
    """Run v.label.sa; return True only if it produced a non-empty label file."""
    _clear_label_file(label_file)
    try:
        gs.run_command("v.label.sa", **args)
    except Exception as exc:
        gs.warning("v.label.sa failed (%s)" % exc)
        return False
    size = core.label_file_size(label_file, gs)
    return size is not None and size > 0


def main():
    options, flags = core.parse_args(gs)
    # In headless PNG mode, preserve an existing render so labels overlay the map.
    render_file = core.headless_render_file()
    if render_file and os.path.isfile(render_file):
        os.environ["GRASS_RENDER_FILE_READ"] = "TRUE"
    spec = core.load_spec(options["style"]) if options["style"] else {}
    expr = options["expression"] or (spec.get("label", {}).get("expression"))
    column = options["column"] or (spec.get("label", {}).get("column"))
    cond = options["where"] or (spec.get("label", {}).get("where"))
    cond_sql = core.to_sql(cond) if cond else None
    temp_column = None
    table = None

    try:
        if expr:
            sql_expr = core.to_sql(expr)
            if cond_sql:
                sql_expr = "CASE WHEN %s THEN %s ELSE NULL END" % (cond_sql, sql_expr)
            if not flags.get("n"):
                col = "dstyle_lbl"
                table = _table_of(options["map"])
                _ensure_temp_column(table, options["map"], col)
                temp_column = col  # track only once the column actually exists
                gs.run_command(
                    "db.execute",
                    sql="UPDATE %s SET %s = %s" % (table, temp_column, sql_expr),
                )
                column = temp_column
            else:
                column = "<expression column>"
                gs.message(
                    'db.execute sql="UPDATE <table> SET %s = %s"' % (column, sql_expr)
                )
        elif cond_sql and column:
            # where= must also take effect when labelling from an existing
            # attribute column: v.label.sa has no where parameter, so build
            # a temporary column whose text is NULL for excluded features.
            col_expr = "CASE WHEN %s THEN %s ELSE NULL END" % (
                cond_sql,
                core._sql_ident(column),
            )
            if not flags.get("n"):
                col = "dstyle_lbl"
                table = _table_of(options["map"])
                _ensure_temp_column(table, options["map"], col)
                temp_column = col
                gs.run_command(
                    "db.execute",
                    sql="UPDATE %s SET %s = %s" % (table, temp_column, col_expr),
                )
                column = temp_column
            else:
                gs.message(
                    'db.execute sql="UPDATE <table> SET dstyle_lbl = %s"' % col_expr
                )
        elif not column:
            gs.fatal("Provide expression=, column=, or a label.expression in style=")
        if table is None and not flags.get("n"):
            table = _table_of(options["map"])

        size_px = options["size_px"] or spec.get("label", {}).get("size_px")
        if size_px:
            size = core.label_size_map_units(float(size_px), gs)
        else:
            size = options["size"] or spec.get("label", {}).get("size")
        if not size:
            # v.label.sa size is in map units; default 100 is illegible on
            # regional extents. Scale it to roughly 80 pixels of the current region.
            reg = gs.region()
            size = max(float(reg["nsres"]), float(reg["ewres"])) * 80.0
        # g.parser supplies font=auto as its default answer; let an explicit
        # font in the style specification take precedence over that default.
        pref_font = (
            options["font"]
            if options["font"] and options["font"].lower() != "auto"
            else None
        )
        font = _pick_font(pref_font, spec.get("label", {}).get("font"))
        label_file = options["label_map"] or "d.style_labels"
        compiled = core.compile_label(
            spec,
            map_name=options["map"],
            column=column,
            expression=expr,
            where=None,  # condition already baked into the generated column
            scale=float(options["scale"]) if options["scale"] else None,
            font=font,
            labels=label_file,
            size=float(size),
            dry_run=bool(flags.get("n")),
        )
        if not compiled["commands"]:
            gs.message("No labels to draw at scale=%s" % options["scale"])
            return

        core.region_extent_warning("vector", options["map"], gs)
        for cmd in compiled["commands"]:
            args = dict(cmd["args"])
            line = (
                cmd["module"]
                + " "
                + " ".join("%s=%s" % (k, v) for k, v in args.items())
            )
            gs.message(
                "%s%s" % (line, "   # %s" % cmd["label"] if cmd["label"] else "")
            )
            if flags.get("n"):
                continue
            if cmd["module"] == "v.label.sa":
                # v.label.sa can produce an empty paint-label file for some area
                # maps; fall back to v.label so labels are never silently lost.
                # For a handful of labels, simulated annealing adds no value and
                # may return an empty file, so go straight to v.label.
                count = _label_count(table, column, cond_sql)
                if count <= 12:
                    gs.message("Only %d label(s); using v.label directly" % count)
                elif _run_label_sa(args, label_file):
                    continue
                else:
                    gs.warning("v.label.sa produced no labels; falling back to v.label")
                # v.label 8.6 deprecates color/background/border; the paint-label
                # file is normalised by core.apply_label_style before d.labels.
                fb = {
                    "map": options["map"],
                    "column": column,
                    "labels": label_file,
                    "font": font,
                    "size": float(size),
                }
                if cond_sql and temp_column:
                    fb["where"] = "%s IS NOT NULL" % core._sql_ident(temp_column)
                elif cond_sql:
                    fb["where"] = cond_sql
                _clear_label_file(label_file)
                gs.run_command("v.label", **fb)
                continue
            if cmd["module"] == "d.labels":
                if not (core.label_file_size(label_file, gs) or 0) > 0:
                    gs.fatal(
                        "No paint-label file <%s> was produced; cannot draw labels"
                        % label_file
                    )
                if not flags.get("n"):
                    for cand in core.label_file_candidates(label_file, gs):
                        if os.path.isfile(cand):
                            core.apply_label_style(cand, spec)
                            break
            gs.run_command(cmd["module"], **args)
    finally:
        if temp_column and table:
            if flags.get("c"):
                _drop_column(table, options["map"], temp_column)
            else:
                gs.warning(
                    "Temporary column <%s.%s> retained; rerun with -c to drop it"
                    % (options["map"], temp_column)
                )


if __name__ == "__main__":
    main()
