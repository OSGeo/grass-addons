#!/usr/bin/env python3
# %module
# % description: Geographically and Temporally Weighted Regression (GTWR) from vector point attributes
# % keyword: vector
# % keyword: spatial statistics
# % keyword: regression
# % keyword: GTWR
# % keyword: space-time
# %end
# %option G_OPT_V_INPUT
# % key: input
# % required: yes
# % description: Name of input vector map with point geometry and attribute table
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
# % description: Independent variables (numeric attribute columns)
# %end
# %option G_OPT_DB_COLUMN
# % key: time_column
# % required: yes
# % description: Column with observation times (numeric values or ISO dates)
# %end
# %option G_OPT_V_OUTPUT
# % key: output
# % required: yes
# % description: Output vector map (a copy of input) with local GTWR results
# %end
# %option G_OPT_DB_COLUMN
# % key: x_column
# % description: Column holding the X coordinate (if omitted, centroids are used)
# %end
# %option G_OPT_DB_COLUMN
# % key: y_column
# % description: Column holding the Y coordinate (if omitted, centroids are used)
# %end
# %option
# % key: kernel
# % type: string
# % options: gaussian,bisquare,epanechnikov,tricubic
# % answer: gaussian
# % description: Spatiotemporal kernel function
# %end
# %option
# % key: bandwidth
# % type: double
# % description: Fixed spatiotemporal bandwidth in map units (estimated if not given)
# %end
# %option
# % key: ratio
# % type: double
# % description: Time-to-space scale ratio tau (estimated if not given)
# %end
# %option
# % key: adaptive
# % type: integer
# % answer: 0
# % description: Number of nearest spatiotemporal neighbours (0 for fixed bandwidth)
# %end
# %option
# % key: criterion
# % type: string
# % options: cv,aicc
# % answer: cv
# % description: Criterion used to estimate bandwidth and time-to-space ratio
# %end
# %option G_OPT_M_NPROCS
# % description: Number of processing units to use
# %end
# %option
# % key: coefficient_prefix
# % type: string
# % answer: gtwr_b_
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
# % description: Standardize predictors and the dependent variable internally
# %end
############################################################################
#
# MODULE: v.gtwr
# AUTHOR(S): Song Chenyang (宋晨阳)
# PURPOSE: Calibrate Geographically and Temporally Weighted Regression (GTWR)
#          on vector point attributes and append local results
# COPYRIGHT: (C) 2026 by the GRASS Development Team
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
############################################################################

"""Calibrate a Geographically and Temporally Weighted Regression (GTWR) model.

The model is

    y_i = b_0(u_i, v_i, t_i) + sum_k b_k(u_i, v_i, t_i) * x_ik + e_i

with local coefficients estimated by weighted least squares using a
spatiotemporal kernel. The input vector map is copied to the output map;
only the output attribute table is extended.
"""

import csv
import json
import math
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from io import StringIO

import numpy as np

KERNELS = ("gaussian", "bisquare", "epanechnikov", "tricubic")
EARTH_RADIUS_KM = 6371.0088


def kernel_weights(dist, bandwidth, kernel_name):
    """Return kernel weights for a distance array and a scalar or column bandwidth."""
    u = np.clip(dist / bandwidth, 0.0, 1e6)
    if kernel_name == "gaussian":
        return np.exp(-0.5 * u * u)
    if kernel_name == "bisquare":
        return np.where(u < 1.0, (1.0 - u * u) ** 2, 0.0)
    if kernel_name == "epanechnikov":
        return np.where(u < 1.0, 1.0 - u * u, 0.0)
    if kernel_name == "tricubic":
        return np.where(u < 1.0, (1.0 - u**3) ** 3, 0.0)
    raise ValueError(f"Unknown kernel function: {kernel_name}")


def haversine_matrix(x, y):
    """Return the great-circle distance matrix in km for longitude/latitude."""
    lon = np.deg2rad(x)[:, None]
    lat = np.deg2rad(y)[:, None]
    dlon = lon - lon.T
    dlat = lat - lat.T
    a = np.sin(dlat / 2.0) ** 2 + np.cos(lat) * np.cos(lat.T) * np.sin(dlon / 2.0) ** 2
    return 2.0 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def spatial_distance_matrix(coords, spherical=False):
    """Return the pairwise spatial distance matrix."""
    if spherical:
        return haversine_matrix(coords[:, 0], coords[:, 1])
    diff = coords[:, None, :] - coords[None, :, :]
    return np.sqrt(np.sum(diff * diff, axis=2))


def spatiotemporal_distance(spatial_dist, time_diff, ratio):
    """Combine spatial and temporal distances with scale ratio tau."""
    return np.sqrt(spatial_dist**2 + (ratio * time_diff) ** 2)


def parse_time_values(values):
    """Parse numeric or ISO date/time strings into a numeric array.

    Returns the array and the time unit ('numeric' or 'days').
    """
    numbers = []
    dates = []
    for raw in values:
        text = str(raw).strip() if raw is not None else ""
        if text in ("", "NULL", "None", "nan", "NaN"):
            raise ValueError("The time column contains NULL or missing values")
        try:
            numbers.append(float(text))
        except ValueError:
            try:
                iso = text[:-1] + "+00:00" if text.endswith("Z") else text
                dates.append(datetime.fromisoformat(iso))
            except ValueError as err:
                raise ValueError(f"Cannot parse time value {text!r}") from err
    if numbers and dates:
        raise ValueError("The time column mixes numeric and date/time values")
    if numbers:
        return np.asarray(numbers, dtype=float), "numeric"
    origin = min(dates)
    days = np.asarray([(d - origin).total_seconds() / 86400.0 for d in dates])
    return days, "days"


def adaptive_bandwidths(dist, k):
    """Return the distance to the k-th nearest observation for each row."""
    return np.partition(dist, k - 1, axis=1)[:, k - 1]


def weight_matrix(dist_block, idx, bandwidth, kernel_name, adaptive=False):
    """Build the local weight matrix for a block of regression points."""
    if adaptive:
        h = bandwidth[idx, None]
        weights = kernel_weights(dist_block, h, kernel_name)
        return np.where(dist_block <= h, weights, 0.0)
    return kernel_weights(dist_block, bandwidth, kernel_name)


def _solve_batch(matrices, rhs):
    """Solve a batch of small linear systems with a ridge fallback."""
    try:
        return np.linalg.solve(matrices, rhs)
    except np.linalg.LinAlgError:
        result = np.empty_like(rhs)
        for i in range(matrices.shape[0]):
            a = matrices[i]
            ridge = 1e-8 * max(1.0, float(np.trace(a)) / a.shape[0])
            try:
                result[i] = np.linalg.solve(a + ridge * np.eye(a.shape[0]), rhs[i])
            except np.linalg.LinAlgError:
                result[i] = np.linalg.lstsq(a, rhs[i], rcond=None)[0]
        return result


def _chunk_size(n, p):
    """Choose a row chunk size that keeps the temporary (m, n, p) array bounded."""
    return max(1, int(2_000_000 / max(1, n * max(1, p))))


def local_regression(
    Z, dist, bandwidth, kernel_name, adaptive=False, leave_one_out=False
):
    """Fit one local linear model per observation.

    Z has shape (n, p + 1) with y in column 0 and a leading intercept in X.
    Returns beta (n, p + 1), fitted values (n,), hat diagonal (n,), and
    weighted cross-products needed for local coefficient variances.
    """
    n, p1 = Z.shape
    p = p1 - 1
    x = Z[:, 1:]
    y = Z[:, 0]
    if adaptive and np.isscalar(bandwidth):
        bandwidth = adaptive_bandwidths(dist, int(bandwidth))
    elif not adaptive:
        bandwidth = float(bandwidth)
    beta = np.empty((n, p))
    hat_diag = np.empty(n)
    b_xx = np.empty((n, p, p))
    step = _chunk_size(n, p)

    for start in range(0, n, step):
        idx = np.arange(start, min(start + step, n))
        m = len(idx)
        w = weight_matrix(dist[idx], idx, bandwidth, kernel_name, adaptive)
        if leave_one_out:
            w[np.arange(m), idx] = 0.0
        wx = w[:, :, None] * x[None, :, :]
        xtwx = np.matmul(wx.transpose(0, 2, 1), x[None, :, :])
        xtwy = np.einsum("mnp,n->mp", wx, y)
        beta[idx] = _solve_batch(xtwx, xtwy[:, :, None])[:, :, 0]
        inv = np.linalg.pinv(xtwx)
        hat_diag[idx] = np.einsum(
            "mp,mp->m", x[idx], np.einsum("mpq,mq->mp", inv, x[idx])
        )
        w2x = (w * w)[:, :, None] * x[None, :, :]
        b_xx[idx] = np.matmul(
            np.matmul(inv, np.matmul(wx.transpose(0, 2, 1), w2x)), inv
        )

    fitted = np.einsum("np,np->n", beta, x)
    return beta, fitted, hat_diag, b_xx


def _criterion_value(Z, dist, bandwidth, kernel_name, adaptive, criterion):
    """Compute the CV score or AICc for one candidate."""
    y = Z[:, 0]
    n = len(y)
    if criterion == "cv":
        _, fitted, _, _ = local_regression(
            Z, dist, bandwidth, kernel_name, adaptive=adaptive, leave_one_out=True
        )
        return float(np.mean((y - fitted) ** 2))
    _, fitted, hat_diag, _ = local_regression(
        Z, dist, bandwidth, kernel_name, adaptive=adaptive, leave_one_out=False
    )
    rss = float(np.sum((y - fitted) ** 2))
    eff = float(np.clip(hat_diag.sum(), 1.0, n - 2.0))
    sigma2 = max(rss / n, np.finfo(float).eps)
    aic = n * math.log(sigma2) + n * (1.0 + math.log(2.0 * math.pi)) + 2.0 * eff
    return aic + (2.0 * eff * (eff + 1.0)) / max(n - eff - 1.0, 1e-6)


_WORKER_Z = None


def _init_worker(Z):
    """Initialize the shared design matrix in a worker process."""
    global _WORKER_Z
    _WORKER_Z = Z


def _eval_candidate(args):
    """Picklable worker for parallel criterion evaluation."""
    dist, bw, kernel_name, adaptive, criterion = args
    return _criterion_value(_WORKER_Z, dist, bw, kernel_name, adaptive, criterion)


def _candidate_grid(dist, adaptive, min_k):
    """Return candidate fixed bandwidths or neighbour counts."""
    max_dist = float(np.max(dist))
    if max_dist <= 0.0:
        raise ValueError("All observations have identical spatiotemporal locations")
    if adaptive:
        k_max = dist.shape[0]
        if k_max <= min_k:
            return [k_max]
        k_min = max(min_k, round(0.05 * k_max))
        values = np.unique(
            np.geomspace(k_min, max(min_k + 1, int(0.85 * k_max)), 9).round()
        )
        return [int(v) for v in values]
    bw_min = max(max_dist * 0.01, 1e-9)
    bw_max = max_dist * 1.5
    return [float(v) for v in np.geomspace(bw_min, bw_max, 12)]


def _local_refine(Z, dist, adaptive, best, criterion, kernel_name, min_k):
    """Refine the best candidate in a small neighbourhood."""
    n = dist.shape[0]
    if adaptive:
        k_min = max(min_k, 2)
        candidates = [
            best + offset
            for offset in (-3, -2, -1, 1, 2, 3)
            if k_min <= best + offset <= n
        ]
    else:
        candidates = [best * f for f in (0.7, 0.8, 0.9, 1.1, 1.25, 1.4)]
    if not candidates:
        return best
    return min(
        candidates,
        key=lambda c: _criterion_value(Z, dist, c, kernel_name, adaptive, criterion),
    )


def optimize_bandwidth(
    Z,
    spatial_dist,
    time_diff,
    kernel_name,
    criterion,
    adaptive,
    min_k,
    fixed_bw,
    fixed_ratio,
    nprocs=1,
):
    """Search for the optimal (bandwidth, ratio) pair.

    Either parameter may be fixed by the user; the remaining free parameters
    are optimized by a coarse logarithmic grid followed by local refinement.
    """
    spatial_scale = max(float(np.max(spatial_dist)), 1.0)
    ratio0 = spatial_scale / max(float(np.max(time_diff)), 1e-9)
    ratios = (
        [float(fixed_ratio)]
        if fixed_ratio is not None
        else ([0.0] + [ratio0 * (2.0**e) for e in range(-5, 6)])
    )

    best = None
    for ratio in ratios:
        dist = spatiotemporal_distance(spatial_dist, time_diff, ratio)
        if fixed_bw is not None:
            candidates = [float(fixed_bw)]
        else:
            candidates = _candidate_grid(dist, adaptive, min_k)
        if nprocs > 1 and len(candidates) > 1:
            tasks = [(dist, bw, kernel_name, adaptive, criterion) for bw in candidates]
            with ProcessPoolExecutor(
                max_workers=nprocs, initializer=_init_worker, initargs=(Z,)
            ) as pool:
                scores = list(pool.map(_eval_candidate, tasks))
            bw = candidates[int(np.argmin(scores))]
        else:
            bw = min(
                candidates,
                key=lambda c: _criterion_value(
                    Z, dist, c, kernel_name, adaptive, criterion
                ),
            )
            if fixed_bw is None:
                bw = _local_refine(Z, dist, adaptive, bw, criterion, kernel_name, min_k)
        score = _criterion_value(Z, dist, bw, kernel_name, adaptive, criterion)
        if best is None or score < best[0]:
            best = (score, bw, ratio, dist)
    return best[1], best[2], best[3]


def fit_gtwr(Z, dist, bandwidth, kernel_name, adaptive=False, ratio=0.0):
    """Fit the final GTWR model and compute local and global diagnostics."""
    n, p1 = Z.shape
    y = Z[:, 0]
    beta, fitted, hat_diag, b_xx = local_regression(
        Z, dist, bandwidth, kernel_name, adaptive=adaptive, leave_one_out=False
    )
    _, loo_fitted, _, _ = local_regression(
        Z, dist, bandwidth, kernel_name, adaptive=adaptive, leave_one_out=True
    )
    rss = float(np.sum((y - fitted) ** 2))
    tss = float(np.sum((y - y.mean()) ** 2))
    tr_s = float(np.sum(hat_diag))
    eff = float(np.clip(tr_s, 1.0, n - 2.0))
    sigma2 = rss / max(n - eff, 1.0)
    sigma2 = max(sigma2, np.finfo(float).eps)
    aic = n * math.log(max(rss / n, np.finfo(float).eps))
    aic += n * (1.0 + math.log(2.0 * math.pi)) + 2.0 * eff
    aicc = aic + (2.0 * eff * (eff + 1.0)) / max(n - eff - 1.0, 1e-6)
    r2 = 1.0 - rss / tss if tss > 0.0 else float("nan")
    adj_r2 = 1.0 - (1.0 - r2) * (n - 1.0) / max(n - eff, 1.0)
    cov = sigma2 * b_xx
    se = np.sqrt(np.maximum(np.diagonal(cov, axis1=1, axis2=2), 0.0))
    with np.errstate(divide="ignore", invalid="ignore"):
        tvalues = np.where(se > 0.0, beta / se, np.nan)
    return {
        "beta": beta,
        "fitted": fitted,
        "resid": y - fitted,
        "loo_fitted": loo_fitted,
        "cv": float(np.mean((y - loo_fitted) ** 2)),
        "rss": rss,
        "tss": tss,
        "tr_s": tr_s,
        "sigma2": sigma2,
        "aic": aic,
        "aicc": aicc,
        "r2": r2,
        "adj_r2": adj_r2,
        "se": se,
        "tvalues": tvalues,
        "bandwidth": bandwidth,
        "ratio": ratio,
        "n_effective": n,
        "n_parameters": p1,
    }


def vector_columns(gs, name):
    """Return the set of attribute column names of a vector map."""
    output = gs.read_command("v.info", flags="c", map=name)
    columns = set()
    for line in output.splitlines():
        line = line.strip()
        if line:
            columns.add(line.split("|", 1)[1].strip() if "|" in line else line)
    return columns


def read_attributes(gs, name, columns):
    """Read selected attribute columns as a list of dicts keyed by column."""
    output = gs.read_command(
        "v.db.select", map=name, columns=",".join(columns), separator="comma"
    )
    reader = csv.reader(StringIO(output))
    header = [item.strip() for item in next(reader)]
    data = {col: [] for col in header}
    for row in reader:
        if len(row) != len(header):
            gs.fatal(f"Cannot parse attribute table of <{name}>: ragged row")
        for col, value in zip(header, row):
            data[col].append(value.strip())
    return data


def read_centroids(gs, name):
    """Read feature centroids without modifying the attribute table."""
    output = gs.read_command("v.to.db", flags="p", map=name, option="coor", quiet=True)
    centroids = {}
    for line in output.splitlines():
        parts = line.split("|")
        if len(parts) < 3:
            continue
        cat_text = parts[0].strip()
        if not cat_text.lstrip("-").isdigit():
            continue
        centroids[int(cat_text)] = (float(parts[1]), float(parts[2]))
    return centroids


def sql_identifier(name):
    """Quote an SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


def sql_number(value):
    """Format a number for SQL, using NULL for non-finite values."""
    value = float(value)
    if not np.isfinite(value):
        return "NULL"
    return repr(value)


def check_columns(gs, name, required):
    """Check that all required columns exist in the vector attribute table."""
    existing = vector_columns(gs, name)
    missing = [col for col in required if col not in existing]
    if missing:
        gs.fatal("Column(s) not found in <{}>: {}".format(name, ", ".join(missing)))


def main():
    import grass.script as gs

    options, flags = gs.parser()
    input_map = options["input"]
    output_map = options["output"]
    ycol = options["dependent_column"]
    xcols = options["independent_columns"].split(",")
    tcol = options["time_column"]
    x_column = options.get("x_column")
    y_column = options.get("y_column")
    kernel_name = options["kernel"]
    criterion = options["criterion"]
    prefix = options["coefficient_prefix"]
    json_output = options["format"] == "json"
    standardize = bool(flags["z"])
    adaptive = int(options["adaptive"])
    fixed_bw = float(options["bandwidth"]) if options["bandwidth"] else None
    fixed_ratio = float(options["ratio"]) if options["ratio"] else None
    nprocs = int(options["nprocs"])

    if "@" in output_map:
        gs.fatal("The output map must be in the current mapset.")
    if fixed_bw is not None and fixed_bw <= 0:
        gs.fatal("The bandwidth must be positive.")
    if fixed_ratio is not None and fixed_ratio < 0:
        gs.fatal("The time-to-space ratio must be non-negative.")
    if adaptive < 0 or (adaptive > 0 and fixed_bw is not None):
        gs.fatal("Use either adaptive or bandwidth, not both.")
    if not prefix or not (prefix[0].isalpha() or prefix[0] == "_"):
        gs.fatal("The coefficient prefix must start with a letter or an underscore.")
    if (x_column and not y_column) or (y_column and not x_column):
        gs.fatal("x_column and y_column must be given together.")
    if nprocs <= 0:
        nprocs = max(1, (os.cpu_count() or 1) + nprocs)

    gs.message(f"Copying <{input_map}> to <{output_map}>...")
    gs.run_command(
        "g.copy",
        vector=f"{input_map},{output_map}",
        overwrite=gs.overwrite(),
        quiet=True,
    )

    columns = ["cat", ycol] + xcols + [tcol]
    if x_column and y_column:
        columns += [x_column, y_column]
    check_columns(gs, output_map, columns)
    data = read_attributes(gs, output_map, columns)
    n = len(data["cat"])
    p = len(xcols)
    min_k = 2 * (p + 1) + 5
    if n < min_k + 3:
        gs.fatal(
            f"At least {min_k + 3} observations are needed for {p + 1} parameters, got {n}."
        )
    if adaptive > 0 and adaptive < min_k:
        gs.fatal(f"Adaptive bandwidth must be at least {min_k}.")
    if adaptive > n:
        gs.fatal("Adaptive bandwidth cannot exceed the number of observations.")

    spherical = gs.locn_is_latlong()
    if spherical:
        gs.message("Latitude-longitude project: using spherical distances in km.")
    if x_column and y_column:
        coords = np.column_stack(
            [
                _to_float_array(gs, data[x_column], x_column),
                _to_float_array(gs, data[y_column], y_column),
            ]
        )
    else:
        centroids = read_centroids(gs, output_map)
        try:
            coords = np.asarray(
                [centroids[int(cat)] for cat in data["cat"]], dtype=float
            )
        except KeyError as err:
            gs.fatal(
                f"Coordinates are missing for cat {err}.\n"
                "Use x_column and y_column or fix the geometry."
            )
    if not np.isfinite(coords).all():
        gs.fatal("Feature coordinates contain missing values.")

    y = _to_float_array(gs, data[ycol], ycol)
    X = np.column_stack([_to_float_array(gs, data[col], col) for col in xcols])
    try:
        times, time_unit = parse_time_values(data[tcol])
    except ValueError as err:
        gs.fatal(str(err))
    if float(np.ptp(times)) <= 0.0:
        gs.fatal("The time column has no variation; use v.mgwr model=gwr instead.")

    if standardize:
        x_mean = X.mean(axis=0)
        x_sd = X.std(axis=0, ddof=1)
        x_sd[x_sd == 0.0] = 1.0
        X_fit = (X - x_mean) / x_sd
        y_offset = float(y.mean())
        y_scale = float(y.std(ddof=1)) or 1.0
        y_fit = (y - y_offset) / y_scale
    else:
        X_fit = X
        y_fit = y
        y_offset, y_scale = 0.0, 1.0
    Z = np.column_stack([y_fit, np.ones(n), X_fit])

    spatial_dist = spatial_distance_matrix(coords, spherical=spherical)
    time_diff = np.abs(times[:, None] - times[None, :])
    gs.message(f"Estimating spatiotemporal bandwidth and scale ratio ({criterion})...")
    try:
        bw, ratio, dist = optimize_bandwidth(
            Z,
            spatial_dist,
            time_diff,
            kernel_name,
            criterion,
            bool(adaptive),
            min_k,
            fixed_bw,
            fixed_ratio,
            nprocs=nprocs,
        )
    except ValueError as err:
        gs.fatal(str(err))
    if adaptive:
        bandwidth = adaptive_bandwidths(dist, int(bw))
        gs.message(f"Optimal number of spatiotemporal neighbours: {int(bw)}")
    else:
        bandwidth = float(bw)
        gs.message(
            f"Optimal spatiotemporal bandwidth: {float(bw):.6g}, time-to-space ratio: {ratio:.6g}"
        )
    result = fit_gtwr(
        Z, dist, bandwidth, kernel_name, adaptive=bool(adaptive), ratio=ratio
    )

    yhat = result["fitted"] * y_scale + y_offset
    resid = result["resid"] * y_scale
    # With -z, coefficients, standard errors and t-values are in standardized
    # units (as in v.mgwr); fitted values and residuals are in original units.
    beta = result["beta"]
    se = result["se"]
    tvalues = result["tvalues"]

    names = ["intercept"] + xcols
    output_columns = [("gtwr_yhat", yhat), ("gtwr_resid", resid)]
    for i, name in enumerate(names):
        output_columns.append((f"{prefix}{name}", beta[:, i]))
        output_columns.append(("{}{}".format(prefix, "se_" + name), se[:, i]))
        output_columns.append(("{}{}".format(prefix, "t_" + name), tvalues[:, i]))

    existing = vector_columns(gs, output_map)
    to_add = [
        f"{name} double precision" for name, _ in output_columns if name not in existing
    ]
    if to_add:
        gs.run_command(
            "v.db.addcolumn", map=output_map, columns=",".join(to_add), quiet=True
        )

    table = output_map.split("@", 1)[0]
    updates = []
    for row, cat in enumerate(data["cat"]):
        assignments = ", ".join(
            f"{sql_identifier(name)}={sql_number(values[row])}"
            for name, values in output_columns
        )
        updates.append(f"UPDATE {table} SET {assignments} WHERE cat={int(cat)}")
    sql_file = gs.tempfile()
    with open(sql_file, "w") as fp:
        fp.write("\n".join(["BEGIN TRANSACTION", *updates, "COMMIT"]))
    gs.run_command("db.execute", input=sql_file, quiet=True)
    os.remove(sql_file)
    gs.vector_history(output_map)

    diagnostics = {
        "model": "gtwr",
        "n": int(n),
        "parameters": p + 1,
        "kernel": kernel_name,
        "criterion": criterion,
        "adaptive": bool(adaptive),
        "bandwidth": float(bw),
        "ratio": float(ratio),
        "time_unit": time_unit,
        "cv": result["cv"] * y_scale**2,
        "rss": result["rss"] * y_scale**2,
        "tss": result["tss"] * y_scale**2,
        "tr_s": result["tr_s"],
        "sigma2": result["sigma2"] * y_scale**2,
        "aic": result["aic"],
        "aicc": result["aicc"],
        "r2": result["r2"],
        "adj_r2": result["adj_r2"],
        "dependent_column": ycol,
        "independent_columns": xcols,
        "time_column": tcol,
    }
    if json_output:
        print(
            json.dumps(
                {key: _safe_float(value) for key, value in diagnostics.items()},
                indent=2,
            )
        )
    else:
        print(_summary_text(diagnostics))
    gs.message(f"Results written to <{output_map}>.")
    gs.message("v.gtwr completed successfully!")


def _to_float_array(gs, values, name):
    """Convert string attribute values to a float array or fail with a clear message."""
    try:
        arr = np.asarray(
            [float(v) if v not in ("", "NULL") else np.nan for v in values]
        )
    except ValueError:
        gs.fatal(f"Column <{name}> contains non-numeric or missing values.")
    if not np.isfinite(arr).all():
        gs.fatal(f"Column <{name}> contains non-numeric or missing values.")
    return arr


def _safe_float(value):
    """Convert non-finite diagnostics to None for valid JSON output."""
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def _summary_text(d):
    """Format model diagnostics as a plain-text summary."""
    lines = [
        "Geographically and Temporally Weighted Regression (GTWR)",
        "--------------------------------------------------------",
        "Observations:                 {}".format(d["n"]),
        "Parameters (incl. intercept): {}".format(d["parameters"]),
        "Kernel:                       {}".format(d["kernel"]),
        "Bandwidth ({}):      {:.6g}".format(
            "neighbours" if d["adaptive"] else "map units", d["bandwidth"]
        ),
        "Time-to-space ratio (tau):    {:.6g} ({} per time unit)".format(
            d["ratio"], "km" if d["time_unit"] == "days" else "map units"
        ),
        "Effective parameters tr(S):   {:.4f}".format(d["tr_s"]),
        "RSS:                          {:.6g}".format(d["rss"]),
        "CV score:                     {:.6g}".format(d["cv"]),
        "AIC:                          {:.4f}".format(d["aic"]),
        "AICc:                         {:.4f}".format(d["aicc"]),
        "R-squared:                    {:.4f}".format(d["r2"]),
        "Adjusted R-squared:           {:.4f}".format(d["adj_r2"]),
        "Sigma squared:                {:.6g}".format(d["sigma2"]),
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
