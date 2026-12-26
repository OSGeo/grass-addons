#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# MODULE:       v.db.virtual
# AUTHOR(S):    程梓粤 (Cheng Ziyue)
#               赣南师范大学地理与环境规划学院 (College of Geography and Environmental Planning, Gannan Normal University)
#               指导教师：王德辉 (Wang Dehui)，副教授
# PURPOSE:      Define and query virtual SQL layers across GRASS vector maps,
#               optionally materializing the query result as a GRASS vector map.
# COPYRIGHT:    (C) 2026, 程梓粤 (Cheng Ziyue), 赣南师范大学地理与环境规划学院 (College of Geography and Environmental Planning, Gannan Normal University)
#
#               This program is free software under the GNU General Public
#               License (>=v2). Read the file COPYING that comes with GRASS
#               for details.
#
# ACKNOWLEDGMENTS:
#               The author gratefully acknowledges Associate Professor Dehui
#               Wang of Gannan Normal University for his guidance and support
#               throughout this work.
#
# %Module
# % description: Defines and queries virtual SQL layers across vector attribute tables.
# % keyword: vector
# % keyword: attribute table
# % keyword: database
# % keyword: SQL
# % keyword: virtual layer
# %End
# %option
# % key: input
# % type: string
# % required: no
# % multiple: yes
# % label: Input vector maps
# % description: Comma-separated vector maps exposed as virtual SQL tables (name[@mapset])
# %End
# %option
# % key: alias
# % type: string
# % required: no
# % multiple: yes
# % label: Virtual table aliases
# % description: Comma-separated aliases corresponding to input maps; defaults to map names
# %End
# %option
# % key: query
# % type: string
# % required: no
# % label: SQL SELECT statement
# % description: SQL query evaluated over the virtual tables, e.g. SELECT ... FROM a JOIN b ON ...
# %End
# %option
# % key: sqlfile
# % type: string
# % required: no
# % label: File containing the SQL query
# % description: Alternative to query=; useful for long or multi-line statements
# %End
# %option
# % key: name
# % type: string
# % required: no
# % label: Name of a saved virtual layer definition
# % description: Loads input, alias, query, geometry and layer from a saved definition
# %End
# %option
# % key: save
# % type: string
# % required: no
# % label: Save the current virtual layer definition under this name
# % description: Saved definitions can be re-executed with name= or listed with -l
# %End
# %option
# % key: output
# % type: string
# % required: no
# % label: Name for output vector map
# % description: Materialize the query result as a vector map (requires a cat column in the result)
# %End
# %option
# % key: geometry
# % type: string
# % required: no
# % label: Vector map providing geometry for the output map
# % description: Defaults to the first input vector map; its categories are matched to result.cat
# %End
# %option
# % key: layer
# % type: integer
# % required: no
# % answer: 1
# % label: Layer number of input vector maps
# %End
# %option
# % key: format
# % type: string
# % required: no
# % options: plain,csv,json
# % answer: plain
# % label: Output format when no vector map is created
# %End
# %option
# % key: limit
# % type: integer
# % required: no
# % answer: 0
# % label: Maximum number of rows to print (0 means all rows)
# %End
# %flag
# % key: k
# % description: Keep all geometries of the geometry map when creating output (unmatched attributes are NULL)
# %End
# %flag
# % key: l
# % description: List saved virtual layer definitions
# %End
# %flag
# % key: v
# % description: Verbose output (print virtual table mapping and execution details)
# %End

import csv
import io
import json
import math
import os
import re
import sqlite3
import sys

import grass.script as gs


IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SQL_KEYWORDS = {
    "select",
    "from",
    "where",
    "group",
    "order",
    "by",
    "join",
    "on",
    "as",
    "union",
    "all",
    "table",
    "index",
    "values",
    "insert",
    "update",
    "delete",
    "create",
    "drop",
    "limit",
    "having",
    "distinct",
    "with",
    "and",
    "or",
}


def quote_ident(name):
    """Quote an SQLite identifier safely."""
    return '"' + str(name).replace('"', '""') + '"'


def clean_identifier(name, used=None):
    """Return a GRASS/SQL friendly identifier, avoiding collisions."""
    used = used if used is not None else set()
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", str(name))
    if not cleaned or cleaned[0].isdigit():
        cleaned = "v_" + cleaned
    candidate = cleaned
    i = 2
    while candidate.lower() in used or candidate.lower() in SQL_KEYWORDS:
        candidate = "%s_%d" % (cleaned, i)
        i += 1
    used.add(candidate.lower())
    return candidate


def resolve_path(path, gisenv):
    """Expand GRASS gisenv variables inside a database path."""
    path = str(path)
    for key in ("GISDBASE", "LOCATION_NAME", "MAPSET"):
        path = path.replace("$" + key, gisenv.get(key, ""))
        path = path.replace("${" + key + "}", gisenv.get(key, ""))
    return os.path.normpath(path)


def definitions_dir():
    """Directory holding saved virtual layer definitions inside the current mapset."""
    env = gs.gisenv()
    return os.path.join(
        env["GISDBASE"], env["LOCATION_NAME"], env["MAPSET"], ".vdbvirtual"
    )


def list_definitions():
    directory = definitions_dir()
    if not os.path.isdir(directory):
        gs.message("No saved virtual layer definitions found.")
        return
    names = sorted(f[:-5] for f in os.listdir(directory) if f.endswith(".json"))
    if not names:
        gs.message("No saved virtual layer definitions found.")
        return
    gs.message("Saved virtual layer definitions:")
    for name in names:
        with open(os.path.join(directory, name + ".json"), encoding="utf-8") as fh:
            info = json.load(fh)
        gs.message(
            "  %s: %s" % (name, info.get("query", "").strip().replace("\n", " "))
        )


def load_definition(name):
    path = os.path.join(definitions_dir(), name + ".json")
    if not os.path.isfile(path):
        gs.fatal("Virtual layer definition <%s> does not exist" % name)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save_definition(name, definition):
    directory = definitions_dir()
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, name + ".json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(definition, fh, indent=2, ensure_ascii=False)
    gs.message("Virtual layer definition <%s> saved" % name)


def map_exists(vmap):
    return bool(gs.find_file(name=vmap, element="vector")["file"])


def infer_type(values):
    """Infer a GRASS-compatible SQL type from CSV string values."""
    nonempty = [v for v in values if v not in ("", None)]
    if not nonempty:
        return "VARCHAR(255)"
    try:
        for v in nonempty:
            int(v)
        return "INTEGER"
    except ValueError:
        pass
    try:
        for v in nonempty:
            float(v)
        return "DOUBLE PRECISION"
    except ValueError:
        return "VARCHAR(255)"


def map_column_type(sqlite_type):
    """Map a SQLite declared column type onto portable GRASS SQL types."""
    t = (sqlite_type or "").upper()
    if "INT" in t:
        return "INTEGER"
    if any(k in t for k in ("REAL", "FLOA", "DOUB", "DEC", "NUM")):
        return "DOUBLE PRECISION"
    if "DATE" in t and "TIME" not in t:
        return "DATE"
    return "VARCHAR(255)"


def load_sqlite_layer(conn, vmap, alias, info, layer, gisenv, verbose=False):
    """Attach the mapset's SQLite attribute database and copy one layer as a virtual table."""
    database = resolve_path(info["database"], gisenv)
    table = info["table"]
    if not os.path.isfile(database):
        gs.fatal(
            "Attribute database <%s> for map <%s> does not exist" % (database, vmap)
        )
    try:
        conn.execute("ATTACH DATABASE ? AS _vdb_source", (database,))
        conn.execute(
            "CREATE TABLE %s AS SELECT * FROM _vdb_source.%s"
            % (quote_ident(alias), quote_ident(table))
        )
        conn.execute("DETACH DATABASE _vdb_source")
    except sqlite3.Error as err:
        gs.fatal("Cannot load attribute table <%s> of <%s>: %s" % (table, vmap, err))
    if verbose:
        gs.message(
            "  virtual table %s <- %s @ %s (layer %d, sqlite)"
            % (alias, table, database, layer)
        )


def load_external_layer(conn, vmap, alias, info, layer, verbose=False):
    """Fallback for non-SQLite drivers: read attributes through v.db.select and create a temp table."""
    try:
        output = gs.read_command("v.db.select", map=vmap, layer=layer, format="csv")
    except gs.CalledModuleError as err:
        gs.fatal("Cannot read attributes of <%s>: %s" % (vmap, err))
    reader = csv.reader(io.StringIO(output))
    try:
        header = next(reader)
    except StopIteration:
        gs.fatal("Attribute table of <%s> is empty" % vmap)
    rows = list(reader)
    cols = [
        (name, infer_type([r[i] for r in rows if len(r) > i]))
        for i, name in enumerate(header)
    ]
    coldefs = ", ".join("%s %s" % (quote_ident(n), t) for n, t in cols)
    conn.execute("CREATE TABLE %s (%s)" % (quote_ident(alias), coldefs))
    placeholders = ", ".join("?" for _ in header)
    converted = []
    for row in rows:
        converted.append(
            [
                None if (v == "" and t != "VARCHAR(255)") else v
                for v, (_, t) in zip(row, cols)
            ]
        )
    conn.executemany(
        "INSERT INTO %s VALUES (%s)" % (quote_ident(alias), placeholders), converted
    )
    if verbose:
        gs.message(
            "  virtual table %s <- %s (layer %d, driver %s)"
            % (alias, info["table"], layer, info["driver"])
        )


def build_virtual_database(maps, aliases, layer, verbose=False):
    """Create an in-memory SQLite database containing all requested attribute tables."""
    gisenv = gs.gisenv()
    conn = sqlite3.connect(":memory:")
    conn.row_factory = None
    used = set()
    for vmap, alias in zip(maps, aliases):
        if not map_exists(vmap):
            gs.fatal("Input vector map <%s> not found" % vmap)
        dbinfo = gs.vector_db(vmap)
        if not dbinfo or layer not in dbinfo:
            gs.fatal(
                "Vector map <%s> has no attribute table connected to layer %d "
                "(check with v.db.connect -p)" % (vmap, layer)
            )
        info = dbinfo[layer]
        clean_alias = clean_identifier(alias, used)
        if clean_alias.lower() != str(alias).lower() and verbose:
            gs.warning("Alias <%s> normalized to <%s>" % (alias, clean_alias))
        if info["driver"].lower() == "sqlite":
            load_sqlite_layer(conn, vmap, clean_alias, info, layer, gisenv, verbose)
        else:
            load_external_layer(conn, vmap, clean_alias, info, layer, verbose)
    return conn


def readonly_authorizer(action, arg1, arg2, dbname, source):
    """Allow only read-only SQL operations from user-supplied queries."""
    allowed = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    }
    return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY


def strip_leading_comments(sql):
    """Remove leading SQL line comments (--) and block comments (/* ... */)."""
    while True:
        text = sql.lstrip()
        if text.startswith("--"):
            sql = text.split("\n", 1)[1] if "\n" in text else ""
        elif text.startswith("/*"):
            end = text.find("*/")
            sql = text[end + 2 :] if end >= 0 else ""
        else:
            return text


def execute_virtual_query(conn, query):
    """Execute one read-only SELECT/WITH statement and return (columns, rows)."""
    sql = strip_leading_comments(query).strip().rstrip(";").strip()
    if not sql:
        gs.fatal("SQL query is empty")
    first = sql.split(None, 1)[0].upper()
    if first not in ("SELECT", "WITH", "VALUES"):
        gs.fatal("Only read-only SELECT/WITH queries are allowed")
    conn.set_authorizer(readonly_authorizer)
    try:
        cur = conn.execute(sql)
        if cur.description is None:
            gs.fatal("The SQL query did not return any result columns")
        columns = [d[0] for d in cur.description]
        rows = cur.fetchall()
    except sqlite3.Error as err:
        gs.fatal("Virtual SQL query failed: %s" % err)
    finally:
        conn.set_authorizer(None)
    return columns, rows


def print_result(columns, rows, fmt, limit):
    """Print the virtual layer result to standard output."""
    shown = rows if limit <= 0 else rows[:limit]
    if fmt == "csv":
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(columns)
        for row in shown:
            writer.writerow(["" if v is None else v for v in row])
    elif fmt == "json":
        data = [dict(zip(columns, row)) for row in shown]
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    else:
        widths = [len(str(c)) for c in columns]
        for row in shown:
            for i, val in enumerate(row):
                widths[i] = max(widths[i], len("" if val is None else str(val)))
        sep = "-+-".join("-" * w for w in widths)
        print(" | ".join(str(c).ljust(widths[i]) for i, c in enumerate(columns)))
        print(sep)
        for row in shown:
            print(
                " | ".join(
                    ("" if v is None else str(v)).ljust(widths[i])
                    for i, v in enumerate(row)
                )
            )
        print(
            "(%d rows%s)"
            % (len(shown), " of %d" % len(rows) if len(shown) < len(rows) else "")
        )


def sql_literal(value):
    """Convert a Python value into an SQL literal."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return "NULL" if (math.isnan(value) or math.isinf(value)) else repr(value)
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    return "'" + str(value).replace("'", "''") + "'"


def get_column_types(conn, alias):
    """Return an ordered mapping {column: sqlite_type} for a virtual table."""
    return [
        (row[1], row[2])
        for row in conn.execute("PRAGMA table_info(%s)" % quote_ident(alias))
    ]


def create_output_vector(
    columns, rows, output, geom_map, layer, keep_all, verbose=False
):
    """Materialize the SQL result as a GRASS vector map using geometry from geom_map."""
    if not map_exists(geom_map):
        gs.fatal("Geometry vector map <%s> not found" % geom_map)
    cat_idx = None
    for i, col in enumerate(columns):
        if str(col).lower() == "cat":
            cat_idx = i
            break
    if cat_idx is None:
        gs.fatal(
            "Query result has no 'cat' column, cannot create vector map <%s>. "
            "Select or alias a category column as cat (e.g. SELECT a.cat AS cat, ...)"
            % output
        )

    # Normalize column names for the GRASS attribute table and deduplicate categories.
    used = {"cat"}
    out_cols = []
    rename = {}
    for i, col in enumerate(columns):
        if i == cat_idx:
            continue
        clean = clean_identifier(col, used)
        out_cols.append(clean)
        rename[i] = clean

    dedup = {}
    cat_values = []
    for row in rows:
        cat = row[cat_idx]
        if cat is None:
            continue
        try:
            cat = int(cat)
        except (TypeError, ValueError):
            gs.warning("Skipping non-integer cat value <%s>" % cat)
            continue
        if cat not in dedup:
            cat_values.append(cat)
        dedup[cat] = row
    cat_values.sort()

    if not cat_values and not keep_all:
        gs.fatal(
            "Query returned no valid cat values; cannot create vector map <%s>" % output
        )

    tmp_catfile = gs.tempfile()
    if not keep_all:
        with open(tmp_catfile, "w", encoding="utf-8") as fh:
            for cat in cat_values:
                fh.write("%d\n" % cat)
        gs.run_command(
            "v.extract",
            input=geom_map,
            output=output,
            file=tmp_catfile,
            layer=layer,
            quiet=True,
        )
    else:
        gs.run_command("g.copy", vector="%s,%s" % (geom_map, output), quiet=True)

    # Remove the inherited attribute table link and replace it with the virtual result table.
    gs.run_command("v.db.connect", "-d", map=output, layer=layer, quiet=True)
    table_name = "vdbvirtual_%s" % clean_identifier(output)
    coldefs = ", ".join("%s VARCHAR(255)" % quote_ident(c) for c in out_cols)
    if coldefs:
        gs.run_command(
            "v.db.addtable",
            map=output,
            layer=layer,
            table=table_name,
            columns=coldefs,
            key="cat",
            quiet=True,
        )
    else:
        gs.run_command(
            "v.db.addtable",
            map=output,
            layer=layer,
            table=table_name,
            key="cat",
            quiet=True,
        )

    # Replace auto-generated empty rows with the actual query result.
    gs.run_command(
        "db.execute", sql="DELETE FROM %s" % quote_ident(table_name), quiet=True
    )
    if dedup:
        insert_cols = ["cat"] + out_cols
        collist = ", ".join(quote_ident(c) for c in insert_cols)
        batch = []
        for cat in sorted(dedup):
            row = dedup[cat]
            values = [str(cat)] + [
                sql_literal(row[i]) for i in range(len(columns)) if i != cat_idx
            ]
            batch.append("(" + ", ".join(values) + ")")
            if len(batch) >= 50:
                gs.run_command(
                    "db.execute",
                    sql="INSERT INTO %s (%s) VALUES %s"
                    % (quote_ident(table_name), collist, ", ".join(batch)),
                    quiet=True,
                )
                batch = []
        if batch:
            gs.run_command(
                "db.execute",
                sql="INSERT INTO %s (%s) VALUES %s"
                % (quote_ident(table_name), collist, ", ".join(batch)),
                quiet=True,
            )
    try:
        os.remove(tmp_catfile)
    except OSError:
        pass

    gs.message(
        "Vector map <%s> created (%d category/ies, %d attribute column(s))"
        % (output, len(dedup), len(out_cols))
    )
    if verbose:
        gs.run_command("v.db.connect", "-p", map=output, layer=layer)


def main():
    options, flags = gs.parser()

    if flags["l"]:
        list_definitions()
        return

    definition = {}
    if options["name"]:
        definition = load_definition(options["name"])

    input_opt = options["input"] or definition.get("input", "")
    maps = [m.strip() for m in input_opt.split(",") if m.strip()]
    layer = (
        int(options["layer"]) if options["layer"] else int(definition.get("layer", 1))
    )
    geometry = (
        options["geometry"] or definition.get("geometry") or (maps[0] if maps else "")
    )
    query = options["query"] or definition.get("query", "")

    if options["sqlfile"]:
        with open(options["sqlfile"], encoding="utf-8") as fh:
            query = fh.read()

    if not query.strip():
        gs.fatal(
            "No SQL query provided. Use query=, sqlfile=, name=<saved virtual layer>, or -l to list."
        )
    if not maps:
        gs.fatal("At least one input vector map is required (input=)")

    alias_opt = options["alias"] or definition.get("alias", "")
    aliases = [a.strip() for a in alias_opt.split(",") if a.strip()]
    if aliases and len(aliases) != len(maps):
        gs.fatal(
            "Number of aliases (%d) must match number of input maps (%d)"
            % (len(aliases), len(maps))
        )
    if not aliases:
        aliases = [m.split("@")[0] for m in maps]
        used = set()
        aliases = [clean_identifier(a, used) for a in aliases]

    if flags["v"]:
        gs.message("Virtual layer tables:")
    conn = build_virtual_database(maps, aliases, layer, verbose=flags["v"])
    try:
        columns, rows = execute_virtual_query(conn, query)
    finally:
        conn.close()

    if flags["v"]:
        gs.message("Query returned %d row(s), %d column(s)" % (len(rows), len(columns)))

    if options["save"]:
        save_definition(
            options["save"],
            {
                "input": ",".join(maps),
                "alias": ",".join(aliases),
                "query": query,
                "geometry": geometry,
                "layer": layer,
            },
        )

    if options["output"]:
        create_output_vector(
            columns,
            rows,
            options["output"],
            geometry,
            layer,
            flags["k"],
            verbose=flags["v"],
        )
    else:
        print_result(columns, rows, options["format"], int(options["limit"]))


if __name__ == "__main__":
    main()
