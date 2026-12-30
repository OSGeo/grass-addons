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
# % key: input
# % required: yes
# % description: Name of input vector map with attribute table
# %end

# %option G_OPT_DB_COLUMN
# % key: dependent_column
# % required: yes
# % description: Dependent variable (numeric attribute column)
# %end

# %option G_OPT_DB_COLUMNS
# % key: independent_columns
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
# % key: model
# % type: string
# % options: mgwr,gwr
# % answer: mgwr
# % description: Model type: multiscale GWR or standard GWR
# %end

# %option G_OPT_DB_COLUMN
# % key: x_column
# % required: no
# % description: Column holding the X coordinate (if omitted, centroids are used)
# %end

# %option G_OPT_DB_COLUMN
# % key: y_column
# % required: no
# % description: Column holding the Y coordinate (if omitted, centroids are used)
# %end

# %option G_OPT_M_NPROCS
# % description: Number of processing units to use
# %end

# %option
# % key: coefficient_prefix
# % type: string
# % answer: coef_
# % description: Prefix for coefficient, standard error and t-value columns
# %end

# %option
# % key: format
# % type: string
# % options: plain,json
# % answer: plain
# % description: Output format for model diagnostics
# %end

# %flag
# % key: z
# % description: Standardize the predictors and the dependent variable internally
# %end

############################################################################
#
# MODULE:       v.mgwr
# AUTHOR(S):    Yuhang Zhang
# PURPOSE:      Calibrate MGWR and GWR models and append local results
# COPYRIGHT:    (C) 2026 by Yuhang Zhang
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
copies the input map to the output map and appends the local fitted values,
residuals and coefficients to the attribute table of the output map.  The
input map is never modified.
"""

import json
import os
from io import StringIO

import numpy as np

import grass.script as gs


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


def sql_identifier(name):
    """Quote an SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


def sql_number(value):
    """Format a number for an SQL statement, using NULL for non-finite values."""
    value = float(value)
    if not np.isfinite(value):
        return "NULL"
    return repr(value)


def main():
    options, flags = gs.parser()
    input_map = options["input"]
    output = options["output"]
    ycol = options["dependent_column"]
    xcols = options["independent_columns"].split(",")
    model_name = options["model"]
    x_column = options.get("x_column")
    y_column = options.get("y_column")
    nprocs = int(options["nprocs"])
    prefix = options["coefficient_prefix"]
    std = bool(flags["z"])
    json_output = options["format"] == "json"

    if nprocs <= 0:
        # 0 means all available cores, -N leaves N cores free
        if hasattr(gs.utils, "resolve_nprocs"):
            nprocs = gs.utils.resolve_nprocs(nprocs)
        else:
            # GRASS before 8.6
            nprocs = max(1, (os.cpu_count() or 1) + nprocs)

    if len(xcols) < 2:
        gs.fatal("At least two independent variables are required.")
    if "@" in output:
        gs.fatal("The output map must be in the current mapset.")
    if not prefix or not (prefix[0].isalpha() or prefix[0] == "_"):
        gs.fatal("The coefficient prefix must start with a letter or an underscore.")

    try:
        import pandas as pd
    except ImportError:
        gs.fatal(
            "The 'pandas' Python package is required.\n"
            "Install it with: python -m pip install pandas"
        )

    try:
        from mgwr.gwr import GWR, MGWR
        from mgwr.sel_bw import Sel_BW
    except ImportError:
        gs.fatal(
            "The 'mgwr' Python package is required.\n"
            "Install it with: python -m pip install mgwr"
        )

    # Work on a copy so that the input map is never modified.
    gs.message(f"Copying <{input_map}> to <{output}>...")
    gs.run_command(
        "g.copy",
        vector=f"{input_map},{output}",
        overwrite=gs.overwrite(),
        quiet=True,
    )

    gs.message(f"Reading attributes from <{output}>...")
    columns = ["cat", ycol] + xcols
    if x_column and y_column:
        columns += [x_column, y_column]
    query = gs.read_command(
        "v.db.select", map=output, columns=",".join(columns), separator="comma"
    )
    df = pd.read_csv(StringIO(query))

    spherical = gs.locn_is_latlong()
    if spherical:
        gs.message("Latitude-longitude project: using spherical distance.")

    if x_column and y_column:
        if x_column not in df.columns or y_column not in df.columns:
            gs.fatal(
                f"Coordinate column <{x_column}> or <{y_column}> "
                f"not found in <{output}>."
            )
        gs.message("Using the provided X and Y coordinate columns...")
        coords = df[[x_column, y_column]].to_numpy(dtype=float)
    else:
        gs.message("Computing centroids...")
        # Print mode leaves the attribute table untouched. Categories without
        # a single centroid are not printed and are reported as missing below.
        coords_query = gs.read_command(
            "v.to.db", flags="p", map=output, option="coor", quiet=True
        )
        centroids = {}
        for line in coords_query.splitlines():
            parts = line.split("|")
            if len(parts) < 3:
                continue
            cat_text = parts[0].strip()
            if not cat_text.lstrip("-").isdigit():
                continue
            centroids[int(cat_text)] = (float(parts[1]), float(parts[2]))
        coords = np.array(
            [centroids.get(int(cat), (np.nan, np.nan)) for cat in df["cat"]]
        )

    missing = ~np.isfinite(coords).all(axis=1)
    if missing.any():
        cats = df.loc[missing, "cat"].astype(int).tolist()
        gs.fatal(
            "Coordinates are missing for {n} feature(s) (cat: {cats}).\n"
            "Use the x_column and y_column options to select coordinate "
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

    min_features = 40 + 2 * (len(xcols) + 1)
    if len(df) < min_features:
        gs.fatal(
            "MGWR needs at least {required} features for {k} parameters "
            "(40 + 2 * (predictors + 1)); the input has only {n}.".format(
                required=min_features, k=len(xcols) + 1, n=len(df)
            )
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

    gs.message(f"Searching {model_name.upper()} bandwidths...")
    try:  # noqa: PLW0717 - one block for both model types
        if model_name == "mgwr":
            selector = Sel_BW(
                coords,
                y_fit,
                X,
                multi=True,
                kernel="bisquare",
                fixed=False,
                spherical=spherical,
                n_jobs=nprocs,
            )
            selector.search(multi_bw_min=[2])
            model = MGWR(
                coords,
                y_fit,
                X,
                selector,
                kernel="bisquare",
                fixed=False,
                spherical=spherical,
                n_jobs=nprocs,
            )
        else:
            selector = Sel_BW(
                coords,
                y_fit,
                X,
                multi=False,
                kernel="bisquare",
                fixed=False,
                spherical=spherical,
                n_jobs=nprocs,
            )
            bw = selector.search()
            model = GWR(
                coords,
                y_fit,
                X,
                bw,
                kernel="bisquare",
                fixed=False,
                spherical=spherical,
                n_jobs=nprocs,
            )
        res = model.fit()
    except Exception as err:  # noqa: BLE001 - report library errors as fatal
        gs.fatal(f"{model_name.upper()} calibration failed: {err}")

    # MGWRResults.predictions is not implemented by mgwr; the in-sample
    # fitted values are available as res.mu, which works for GWR as well.
    yhat = np.asarray(res.mu).flatten() * y_scale[0] + y_offset[0]
    resid = np.asarray(res.resid_response).flatten() * y_scale[0]

    if model_name == "mgwr":
        bandwidths = [float(value) for value in np.asarray(res.model.bws).flatten()]
    else:
        bandwidths = [float(res.model.bw)]

    if json_output:
        diagnostics = {
            "model": model_name,
            "n": int(len(df)),
            "parameters": len(xcols) + 1,
            "dependent_column": ycol,
            "independent_columns": xcols,
            "bandwidths": bandwidths,
            "rss": _safe_float(res, "resid_ss"),
            "sigma2": _safe_float(res, "sigma2"),
            "aic": _safe_float(res, "aic"),
            "aicc": _safe_float(res, "aicc"),
            "bic": _safe_float(res, "bic"),
            "r2": _safe_float(res, "R2"),
            "adj_r2": _safe_float(res, "adj_R2"),
        }
    else:
        print(res.summary())

    gs.message("Writing results back to GRASS...")
    result_columns = [
        ("mgwr_yhat", yhat),
        ("mgwr_resid", resid),
    ]

    params = np.asarray(res.params)
    names = ["intercept"] + xcols
    try:
        bse = np.asarray(res.bse)
        tvalues = np.asarray(res.tvalues)
    except Exception:  # noqa: BLE001 - inference may not be available
        bse = None
        tvalues = None
        gs.warning("Standard errors are not available; skipping se/t columns.")

    for index, name in enumerate(names):
        result_columns.append((f"{prefix}{name}", params[:, index]))
        if bse is not None:
            result_columns.append((f"{prefix}se_{name}", bse[:, index]))
        if tvalues is not None:
            result_columns.append((f"{prefix}t_{name}", tvalues[:, index]))

    existing = vector_columns(output)
    to_add = [
        f"{name} double precision" for name, _ in result_columns if name not in existing
    ]
    if to_add:
        gs.run_command(
            "v.db.addcolumn", map=output, columns=",".join(to_add), quiet=True
        )

    table = output.split("@", 1)[0]
    numeric_columns = [(name, values) for name, values in result_columns]
    updates = []
    for row, cat in enumerate(df["cat"].to_numpy()):
        assignments = ", ".join(
            f"{sql_identifier(name)}={sql_number(values[row])}"
            for name, values in numeric_columns
        )
        updates.append(f"UPDATE {table} SET {assignments} WHERE cat={int(cat)}")

    sql_file = gs.tempfile()
    with open(sql_file, "w") as fp:
        fp.write("\n".join(["BEGIN TRANSACTION", *updates, "COMMIT"]))
    gs.run_command("db.execute", input=sql_file, quiet=True)
    os.remove(sql_file)

    gs.vector_history(output)

    if json_output:
        print(json.dumps(diagnostics, indent=2))

    gs.message(
        f"Results written to <{output}> (mgwr_yhat, mgwr_resid, "
        f"{prefix}* coefficient columns)."
    )
    gs.message("v.mgwr completed successfully!")


def _safe_float(result, attribute):
    """Return a result attribute as float or None."""
    try:
        value = float(getattr(result, attribute))
    except Exception:  # noqa: BLE001 - diagnostics are optional
        return None
    return value if np.isfinite(value) else None


if __name__ == "__main__":
    main()
