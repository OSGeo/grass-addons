#!/usr/bin/env python3
# %module
# % description: Multiscale Geographically Weighted Regression (MGWR) and Geographically Weighted Regression (GWR)
# % keyword: vector
# % keyword: spatial statistics
# % keyword: regression
# % keyword: MGWR
# % keyword: GWR
# %end

# %option G_OPT_V_INPUT
# % key: map
# % required: yes
# % description: Name of input vector map with attribute table
# %end

# %option G_OPT_DB_COLUMN
# % key: ycol
# % required: yes
# % description: Dependent variable (numeric attribute column)
# %end

# %option G_OPT_DB_COLUMNS
# % key: xcols
# % required: yes
# % multiple: yes
# % description: Independent variables (two or more numeric attribute columns)
# %end

# %option G_OPT_V_OUTPUT
# % key: output
# % required: yes
# % description: Output vector map (a copy of the input map) with local regression results
# %end

# %option
# % key: mode
# % type: string
# % options: mgwr,gwr
# % answer: mgwr
# % description: Model type: multiscale GWR or standard GWR
# %end

# %option G_OPT_DB_COLUMN
# % key: xcoord
# % required: no
# % description: Column holding the X coordinate (if omitted, centroids are used)
# %end

# %option G_OPT_DB_COLUMN
# % key: ycoord
# % required: no
# % description: Column holding the Y coordinate (if omitted, centroids are used)
# %end

# %flag
# % key: z
# % description: Standardize the predictors and the dependent variable internally
# %end

############################################################################
#
# MODULE:       v.mgwr
# AUTHOR(S):    YY-qimian
# PURPOSE:      Calibrate MGWR and GWR models and append local results
# COPYRIGHT:    (C) 2026 by YY-qimian
#
#  This program is free software; you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation; either version 2 of the License, or
#  (at your option) any later version.
#
#############################################################################

"""Calibrate MGWR or GWR models on vector attributes.

The module reads the dependent variable, the independent variables and the
point coordinates from the attribute table of the input vector map.  It
copies the input map to the output map and appends the local fitted values
(``mgwr_yhat``) and residuals (``mgwr_resid``) to the attribute table of the
output map.  The input map is never modified.
"""

import os
from io import StringIO

import numpy as np
import pandas as pd

import grass.script as gs
from grass.exceptions import CalledModuleError


def vector_columns(name):
    """Return the set of attribute column names of a vector map."""
    output = gs.read_command("v.info", flags="c", map=name)
    columns = set()
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue
        # v.info -c prints one "TYPE|name" line per column
        columns.add(line.split("|", 1)[1].strip() if "|" in line else line)
    return columns


def main():
    options, flags = gs.parser()
    vmap = options["map"]
    output = options["output"]
    ycol = options["ycol"]
    xcols = options["xcols"].split(",")
    mode = options["mode"]
    xcoord = options.get("xcoord")
    ycoord = options.get("ycoord")
    std = bool(flags["z"])

    if len(xcols) < 2:
        gs.fatal("At least two independent variables are required.")
    if "@" in output:
        gs.fatal("The output map must be in the current mapset.")

    try:
        from mgwr.gwr import GWR, MGWR
        from mgwr.sel_bw import Sel_BW
    except ImportError:
        gs.fatal(
            "The 'mgwr' Python package is required.\n"
            "Install it with: python -m pip install mgwr"
        )

    # Work on a copy so that the input map is never modified.
    gs.message(f"Copying <{vmap}> to <{output}>...")
    gs.run_command(
        "g.copy",
        vector=f"{vmap},{output}",
        overwrite=gs.overwrite(),
        quiet=True,
    )

    gs.message(f"Reading attributes from <{output}>...")
    cols = ["cat", ycol] + xcols
    if xcoord and ycoord:
        cols += [xcoord, ycoord]
    query = gs.read_command(
        "v.db.select", map=output, columns=",".join(cols), separator="comma"
    )
    df = pd.read_csv(StringIO(query))

    temp_cols_added = False
    if xcoord and ycoord:
        if xcoord not in df.columns or ycoord not in df.columns:
            gs.fatal(
                f"Coordinate column <{xcoord}> or <{ycoord}> not found in <{output}>."
            )
        gs.message("Using the provided X and Y coordinate columns...")
        coords = df[[xcoord, ycoord]].to_numpy(dtype=float)
    else:
        gs.message("Computing centroids...")
        existing = vector_columns(output)
        for column in ("tmp_x", "tmp_y"):
            if column in existing:
                gs.run_command(
                    "v.db.dropcolumn", map=output, columns=column, quiet=True
                )
        try:
            # GRASS GIS >= 8.4 creates the coordinate columns itself.
            gs.run_command(
                "v.to.db",
                map=output,
                option="coor",
                columns="tmp_x,tmp_y",
                quiet=True,
            )
        except CalledModuleError:
            # Older GRASS GIS versions require existing columns.
            gs.run_command(
                "v.db.addcolumn",
                map=output,
                columns="tmp_x double precision, tmp_y double precision",
                quiet=True,
            )
            gs.run_command(
                "v.to.db",
                map=output,
                option="coor",
                columns="tmp_x,tmp_y",
                quiet=True,
            )
        temp_cols_added = True
        coords_query = gs.read_command(
            "v.db.select", map=output, columns="cat,tmp_x,tmp_y", separator="comma"
        )
        coords_df = pd.read_csv(StringIO(coords_query))
        df = df.merge(coords_df, on="cat", how="left")
        coords = df[["tmp_x", "tmp_y"]].to_numpy(dtype=float)

    missing = ~np.isfinite(coords).all(axis=1)
    if missing.any():
        cats = df.loc[missing, "cat"].astype(int).tolist()
        gs.fatal(
            "Coordinates are missing for {n} feature(s) (cat: {cats}).\n"
            "Use the xcoord and ycoord options to select coordinate "
            "columns, or fix the geometry of these features.".format(
                n=len(cats), cats=", ".join(str(c) for c in cats[:20])
            )
        )

    y = df[ycol].to_numpy(dtype=float).reshape((-1, 1))
    Xraw = df[xcols].to_numpy(dtype=float)

    if not np.isfinite(np.column_stack([y, Xraw])).all():
        gs.fatal(
            "The dependent or independent variables contain missing "
            "values (NULL/NaN). Please clean the attribute table first."
        )

    if std:
        x_mean = Xraw.mean(axis=0)
        x_sd = Xraw.std(axis=0, ddof=1)
        x_sd[x_sd == 0] = 1.0
        X = (Xraw - x_mean) / x_sd

        y_offset = y.mean(axis=0)
        y_scale = y.std(axis=0)
        y_scale[y_scale == 0] = 1.0
        y_fit = (y - y_offset) / y_scale
    else:
        X = Xraw
        y_offset = np.zeros(1)
        y_scale = np.ones(1)
        y_fit = y

    if mode == "mgwr":
        gs.message("Searching MGWR bandwidths...")
        selector = Sel_BW(coords, y_fit, X, multi=True, kernel="bisquare", fixed=False)
        selector.search(multi_bw_min=[2])
        model = MGWR(coords, y_fit, X, selector, kernel="bisquare", fixed=False)
    else:
        gs.message("Searching GWR bandwidth...")
        selector = Sel_BW(coords, y_fit, X, multi=False, kernel="bisquare", fixed=False)
        bw = selector.search()
        model = GWR(coords, y_fit, X, bw, kernel="bisquare", fixed=False)

    res = model.fit()
    print(res.summary())

    # MGWRResults.predictions is not implemented by mgwr; the in-sample
    # fitted values are available as res.mu, which works for GWR as well.
    yhat = np.asarray(res.mu).flatten()
    resid = np.asarray(res.resid_response).flatten()

    # With -z the model is fitted on standardized values.  Convert the
    # fitted values and the residuals back to the original units.
    yhat = yhat * y_scale[0] + y_offset[0]
    resid = resid * y_scale[0]

    gs.message("Writing results back to GRASS...")
    existing = vector_columns(output)
    to_add = []
    if "mgwr_resid" not in existing:
        to_add.append("mgwr_resid double precision")
    if "mgwr_yhat" not in existing:
        to_add.append("mgwr_yhat double precision")
    if to_add:
        gs.run_command(
            "v.db.addcolumn", map=output, columns=",".join(to_add), quiet=True
        )

    # SQL statements address the attribute table by its bare name:
    # "map@mapset" is not valid SQL.
    table = output.split("@", 1)[0]
    updates = [
        f"UPDATE {table} SET mgwr_resid={r}, mgwr_yhat={yh} WHERE cat={int(c)}"
        for c, r, yh in zip(df["cat"].to_numpy(), resid, yhat)
    ]
    sql_file = gs.tempfile()
    with open(sql_file, "w") as fp:
        fp.write("\n".join(updates))
    gs.run_command("db.execute", input=sql_file, quiet=True)
    os.remove(sql_file)

    if temp_cols_added:
        gs.run_command("v.db.dropcolumn", map=output, columns="tmp_x,tmp_y", quiet=True)

    gs.message(f"Results written to <{output}> (mgwr_yhat, mgwr_resid).")
    gs.message("v.mgwr completed successfully!")


if __name__ == "__main__":
    main()
