#!/usr/bin/env python

"""Import CSV as vector points with attributes into GRASS GIS

Uses pyproj for CRS transformation, temporary file for the intermediate data,
and v.in.ascii for import.
"""

# %module
# % label: Import a CSV file using pyproj for CRS transformation
# % keyword: vector
# % keyword: import
# % keyword: projection
# % keyword: transformation
# % keyword: point
# % keyword: ASCII
# % keyword: CSV
# %end
# %option G_OPT_F_INPUT
# %end
# %option G_OPT_V_OUTPUT
# %end
# %option G_OPT_F_SEP
# % answer: comma
# % required: yes
# %end
# %option
# % key: latitude
# % type: string
# % required: yes
# % multiple: no
# % label: Name of column used as latitude
# %end
# %option
# % key: longitude
# % type: string
# % required: yes
# % multiple: no
# % label: Name of column used as longitude
# %end
# %option
# % key: crs
# % type: string
# % label: Coordinate reference system (CRS) of the coordinates
# % description: EPSG code (e.g. 4326 or EPSG:4326), WKT string, and PROJ string are recognized
# % required: yes
# % answer: EPSG:4326
# %end
# %option
# % key: limit
# % type: integer
# % label: Limit number of lines processed
# % required: no
# % options: 1-
# %end
# %option
# % key: int_columns
# % type: string
# % required: no
# % multiple: yes
# % label: Names of columns which are integers
# % guisection: Points
# %end
# %option
# % key: real_columns
# % type: string
# % required: no
# % multiple: yes
# % label: Names of columns which are double floating point numbers (floats)
# % guisection: Points
# %end

import os
import sys
import csv
import re
import tempfile
import atexit
from itertools import count

import grass.script as gs

try:
    # GRASS GIS >= 8.0
    from grass.script import legalize_vector_name as make_name_sql_compliant
except ImportError:

    def make_name_sql_compliant(name, fallback_prefix="x"):
        """Make *name* usable for vectors, tables, and columns

        This is a simplified copy of the legalize_vector_name() function
        from the library (not available in 7.8).
        """
        if fallback_prefix and re.match("[^A-Za-z]", name[0], flags=re.ASCII):
            name = "{fallback_prefix}{name}".format(**locals())
        name = re.sub("[^A-Za-z0-9_]", "_", name, flags=re.ASCII)
        keywords = ["and", "or", "not"]
        if name in keywords:
            name = "{name}_".format(**locals())
        return name


def get_current_crs():
    """Get CRS of the current location"""
    # Note that EPSG as only authority and PROJ string is kind of old-style.
    to_g_proj = gs.parse_command("g.proj", flags="g")
    if "epsg" in to_g_proj:
        return "EPSG:{epsg}".format(epsg=to_g_proj["epsg"])
    return gs.read_command("g.proj", flags="jf")


def names_to_sql_columns(names, float_names, int_names):
    """Convert list of names to SQL column definition

    Creates definition of columns for an SQL statement.
    Reserve the category and projected coordinate columns, and avoid
    case-insensitive collisions after converting names to SQL identifiers.
    """
    sql_columns = []
    bad_name_prefix = "col_"
    used_names = {"cat", "x", "y"}
    input_names = {name.lower() for name in names}

    for name in names:
        if name in float_names:
            sql_type = "REAL"
        elif name in int_names:
            sql_type = "INTEGER"
        else:
            sql_type = "TEXT"
        # Catch and fix SQL non-compliant names.
        old_name = name
        name = make_name_sql_compliant(name, fallback_prefix=bad_name_prefix)
        if name.lower() in used_names:
            for suffix in count(1):
                candidate = f"{name}_{suffix}"
                if (
                    candidate.lower() not in used_names
                    and candidate.lower() not in input_names
                ):
                    name = candidate
                    break
        used_names.add(name.lower())
        if name != old_name:
            gs.verbose(_("Renaming <{old_name}> to <{name}>").format(**locals()))
        sql_columns.append((name, sql_type))
    # Format as "name1 type1,name2 type2".
    sql_columns = [" ".join(column) for column in sql_columns]
    return ", ".join(sql_columns)


def get_tmp_file_name():
    """Get a name (full path) of a temporary file.

    Deletes the file at program exit which is appropriate for modules and scripts.
    """
    # We are responsible for deleting the file.
    tmp_file = tempfile.NamedTemporaryFile(delete=False)
    tmp_file.close()  # Closed but still exists.
    atexit.register(lambda: os.remove(tmp_file.name))
    return tmp_file.name


def main():
    """Import file according to the command line parameters"""
    # Allow more locals in the main.
    # pylint: disable=too-many-locals
    options, unused_flags = gs.parser()

    # Requires pyproj >= 2.2.0
    # Lazy importing pyproj because it is not a dependency of GRASS GIS.
    from pyproj import Transformer  # pylint: disable=import-outside-toplevel

    to_crs = get_current_crs()
    # We assign xy as result, so we need to keep the en ordering.
    transformer = Transformer.from_crs(options["crs"], to_crs, always_xy=True)

    input_filename = options["input"]
    output_map = options["output"]
    lat_name = options["latitude"]
    lon_name = options["longitude"]

    separator = gs.separator(options["separator"])

    integer_names = options["int_columns"].split(",")
    float_names = options["real_columns"].split(",")

    # Lat and lon as doubles because we require that anyway.
    float_names.extend([lat_name, lon_name])

    if options["limit"]:
        limit = int(options["limit"])
    else:
        limit = None
    assert limit is None or limit >= 1, "Check limit option definition"

    tmp_file = get_tmp_file_name()

    with open(input_filename) as infile, open(tmp_file, mode="w") as outfile:
        reader = csv.reader(infile, delimiter=separator)
        fieldnames = next(reader)
        lon_index = fieldnames.index(lon_name)
        lat_index = fieldnames.index(lat_name)
        writer = csv.writer(outfile, delimiter=separator, lineterminator="\n")
        for i, row in enumerate(filter(None, reader)):
            if limit and i >= limit:
                break
            lon = float(row[lon_index])
            lat = float(row[lat_index])
            x, y = transformer.transform(lon, lat)
            # Pad missing trailing fields so X and Y stay in the last two columns.
            if len(row) < len(fieldnames):
                row.extend([None] * (len(fieldnames) - len(row)))
            writer.writerow([*row, x, y])

    sql_columns = names_to_sql_columns(fieldnames, float_names, integer_names)

    gs.run_command(
        "v.in.ascii",
        input=tmp_file,
        output=output_map,
        format="point",
        separator=separator,
        text='"',
        columns=f"{sql_columns}, X REAL, Y REAL",
        x=len(fieldnames) + 1,
        y=len(fieldnames) + 2,
    )

    return 0


if __name__ == "__main__":
    sys.exit(main())
