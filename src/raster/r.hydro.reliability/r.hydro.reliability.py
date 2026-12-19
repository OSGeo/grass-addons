#!/usr/bin/env python3
############################################################################
#
# MODULE:       r.hydro.reliability
#
# AUTHOR(S):    GRASS GIS Addon contribution
#
# PURPOSE:      Probabilistic reliability assessment of stream networks
#               extracted from a DEM under elevation and threshold
#               uncertainty (Monte Carlo + spatially correlated noise).
#
# COPYRIGHT:    (C) 2026 by the GRASS Development Team
#
#               This program is free software under the GNU General Public
#               License (>=v2). Read the file COPYING that comes with GRASS
#               for details.
#
#############################################################################

# -----------------------------------------------------------------------------
# REFERENCES <-> CODE MAP
#
# This module combines published ideas with module-specific engineering
# choices. To make the review traceable, each published idea is linked below to
# the reference that motivates it, and every threshold that is NOT prescribed
# by a publication is marked "MODULE CHOICE" together with its rationale.
#
# [1] Oksanen, J. and Sarjakoski, T. (2005): Error propagation of DEM-based
#     surface derivatives. Computers & Geosciences 31, 1015-1027.
#     doi:10.1016/j.cageo.2005.02.014
#     Role: DEM error model. Oksanen & Sarjakoski treat DEM error as a spatially
#     autocorrelated random field and propagate it to terrain derivatives by
#     Monte Carlo simulation (their work on autocorrelated elevation errors and
#     Monte Carlo error propagation; cf. their refs. Haining 1983, Openshaw
#     1991). In this module:
#       - correlated_noise(): Gaussian autocorrelation of the error field
#       - main() Monte Carlo loop: repeated draws -> occurrence probability p
#     Not from the paper: the Gaussian kernel form and the numeric values of
#     sigma / correlation_length are MODULE CHOICE implementations of that idea.
#
# [2] Lindsay, J.B. (2015): Efficient hybrid breaching-filling sink removal
#     methods for flow path enforcement in digital elevation models.
#     Hydrological Processes 30(6), 846-857. doi:10.1002/hyp.10648
#     (published online 2015, printed in the 2016 issue)
#     Role: stream-extraction setting. Lindsay shows that DEM sinks and their
#     removal (breaching/filling) govern the continuity of extracted flow paths,
#     i.e. flow-path extraction is sensitive to DEM conditioning. This motivates
#     perturbing the DEM before routing and reporting how often a channel
#     appears: flow_receivers(), flow_accumulation(), and the p / entropy maps.
#     Not from the paper: this module does NOT implement Lindsay's breaching-
#     filling algorithm; it assumes an already-conditioned input DEM and
#     quantifies network sensitivity to elevation and threshold uncertainty.
#
# All other numbers below (probability class breaks, threshold jitter, the
# stability-window rules, priority classes, neighbourhood sizes) are MODULE
# CHOICE heuristics: user-adjustable and not taken from references [1] or [2].
# -----------------------------------------------------------------------------

# %module
# % description: Assesses the reliability of extracted stream networks under DEM elevation and flow-accumulation threshold uncertainty
# % keyword: raster
# % keyword: hydrology
# % keyword: stream network
# % keyword: uncertainty
# % keyword: Monte Carlo
# %end
# %option G_OPT_R_INPUT
# % key: dem
# % label: Input elevation raster (DEM)
# % description: Elevation in map units; used as the base surface for all simulations
# %end
# %option
# % key: prefix
# % type: string
# % required: yes
# % key_desc: name
# % label: Prefix for all output raster maps and vector maps
# % description: Output names are <prefix>_p, <prefix>_H, <prefix>_core, <prefix>_ghost, <prefix>_corridor, <prefix>_streams, <prefix>_corridor_vect
# %end
# %option
# % key: simulations
# % type: integer
# % required: no
# % answer: 30
# % label: Number of Monte Carlo simulations
# % description: Each simulation draws one DEM error field and one flow-accumulation threshold
# %end
# %option
# % key: sigma
# % type: double
# % required: no
# % answer: 1.0
# % label: Standard deviation of DEM elevation error (map units)
# %end
# %option
# % key: correlation_length
# % type: double
# % required: no
# % answer: 3.0
# % label: Correlation length of DEM error (cells)
# % description: Gaussian kernel sigma; 0 means white noise
# %end
# %option
# % key: threshold
# % type: double
# % required: no
# % answer: 100
# % label: Reference flow-accumulation threshold (cells)
# %end
# %option
# % key: threshold_uncertainty
# % type: double
# % required: no
# % answer: 0.25
# % label: Relative (log-normal) uncertainty of the threshold
# % description: 0 disables threshold propagation; 0.25 ~ +/-25 percent jitter
# %end
# %option
# % key: threshold_min
# % type: double
# % required: no
# % label: Lower bound of the threshold scan (cells)
# % description: Default: threshold / 10
# %end
# %option
# % key: threshold_max
# % type: double
# % required: no
# % label: Upper bound of the threshold scan (cells)
# % description: Default: threshold * 10
# %end
# %option
# % key: threshold_steps
# % type: integer
# % required: no
# % answer: 20
# % label: Number of log-spaced thresholds in the stability scan
# %end
# %option
# % key: method
# % type: string
# % required: no
# % answer: D8
# % options: D8,MFD
# % label: Flow-routing algorithm used for accumulation
# %end
# %option
# % key: p_core
# % type: double
# % required: no
# % answer: 0.95
# % label: Probability defining the core (reliable) network
# %end
# %option
# % key: p_corridor
# % type: double
# % required: no
# % answer: 0.50
# % label: Lower probability bound of the swing corridor
# %end
# %option
# % key: p_ghost
# % type: double
# % required: no
# % answer: 0.10
# % label: Upper probability bound for ghost valley segments
# %end
# %option
# % key: tpi_radius
# % type: integer
# % required: no
# % answer: 3
# % label: Radius (cells) of the moving window used for the topographic position index
# %end
# %option
# % key: ghost_tpi
# % type: double
# % required: no
# % answer: 0.0
# % label: Maximum TPI value for a cell to be concave (map units)
# % description: Cells with DEM - window_mean <= ghost_tpi are considered valley bottoms
# %end
# %option
# % key: seed
# % type: integer
# % required: no
# % answer: 42
# % label: Random seed for reproducible simulations
# %end
# %option G_OPT_F_OUTPUT
# % key: report
# % required: no
# % label: Path of the JSON report
# % description: Default: <prefix>_report.json in the current directory
# %end
# %flag
# % key: s
# % description: Skip vector extraction (rasters and JSON report only)
# %end
# %flag
# % key: k
# % description: Keep intermediate raster maps (masked core/corridor, thin, distance, swing neighbourhood, strahler)
# %end

import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone

import numpy as np

import grass.script as gs
from grass.script import array as garray

VERSION = "1.1.0"
NULL_VALUE = -99999.0


def _(text):
    """Use GRASS gettext when available, otherwise return the source string."""
    import builtins

    func = getattr(builtins, "_", None)
    if callable(func) and func is not _:
        return func(text)
    return text


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _message(msg):
    gs.message(msg)


def _verbose(msg):
    gs.verbose(msg)


def _read_raster(mapname):
    """Read a GRASS raster into a plain float64 numpy array."""
    a = garray.array(mapname=mapname, null=NULL_VALUE)
    arr = np.asarray(a).astype(np.float64, copy=True)
    arr[arr <= NULL_VALUE + 0.5] = np.nan
    return arr


def _write_raster(mapname, arr, title, integer=False):
    """Write a numpy array back as a GRASS raster map."""
    if integer:
        a = garray.array(dtype=np.int32)
        a[:] = np.asarray(arr, dtype=np.int32)
    else:
        a = garray.array(dtype=np.float64)
        data = np.asarray(arr, dtype=np.float64).copy()
        data[~np.isfinite(data)] = NULL_VALUE
        a[:] = data
    rc = a.write(
        mapname=mapname,
        title=title,
        null=NULL_VALUE,
        overwrite=gs.overwrite(),
        quiet=True,
    )
    if rc != 0:
        gs.fatal(_("Unable to write raster map <%s>") % mapname)
    return mapname


def _gaussian_kernel(sigma):
    radius = max(1, int(math.ceil(3.0 * sigma)))
    offsets = np.arange(-radius, radius + 1, dtype=np.float64)
    k = np.exp(-0.5 * (offsets / sigma) ** 2)
    return k / k.sum()


def _conv1d(arr, kernel, axis):
    """Separable convolution with zero padding, pure numpy (no scipy needed)."""
    radius = (kernel.size - 1) // 2
    pad = [(0, 0), (0, 0)]
    pad[axis] = (radius, radius)
    padded = np.pad(arr, pad, mode="constant")
    out = np.zeros_like(arr, dtype=np.float64)
    if axis == 0:
        for i, w in enumerate(kernel):
            out += w * padded[i : i + arr.shape[0], :]
    else:
        for i, w in enumerate(kernel):
            out += w * padded[:, i : i + arr.shape[1]]
    return out


def correlated_noise(shape, sigma, correlation_length, rng):
    """Spatially correlated Gaussian error field with standard deviation sigma.

    Equivalent to DEM + sigma * Gaussian(correlation length l): white Gaussian
    noise is convolved with a separable Gaussian kernel and rescaled so the
    resulting field has exactly the requested standard deviation.

    Reference [1] (Oksanen & Sarjakoski 2005, doi:10.1016/j.cageo.2005.02.014)
    motivates modelling DEM error as a spatially autocorrelated field rather
    than independent per-cell noise. The Gaussian kernel used here is a MODULE
    CHOICE approximation of that autocorrelation (a separable Gaussian is easy
    to evaluate with numpy alone); the paper does not prescribe a kernel shape.
    """
    white = rng.standard_normal(shape)
    if correlation_length <= 0:
        field = white
    else:
        k = _gaussian_kernel(correlation_length)
        field = _conv1d(_conv1d(white, k, 0), k, 1)
    std = field.std()
    if std > 0:
        field /= std
    return sigma * field


def _box_mean(arr, radius, valid=None):
    """Mean over a (2*radius+1)^2 window, computed with separable box kernels.

    When ``valid`` is given, NULL/edge cells are excluded from the mean by
    normalizing with the local count of valid cells instead of zero padding.
    """
    k = np.ones(2 * radius + 1, dtype=np.float64) / (2 * radius + 1)
    if valid is None:
        return _conv1d(_conv1d(arr, k, 0), k, 1)
    w = valid.astype(np.float64)
    num = _conv1d(_conv1d(arr * w, k, 0), k, 1)
    den = _conv1d(_conv1d(w, k, 0), k, 1)
    out = np.zeros_like(num)
    np.divide(num, den, out=out, where=den > 0)
    return out


# ---------------------------------------------------------------------------
# Step 2: vectorized flow routing and accumulation
# ---------------------------------------------------------------------------


def flow_receivers(dem, method="D8"):
    """Return (receivers, weights) arrays of shape (n, 8).

    receivers[i, j] is the flat index of the j-th downslope neighbour of cell i,
    or -1 when unused. weights[i, j] is the fraction of flow sent there.
    D8 sends 100 percent to the steepest descent neighbour; MFD splits flow
    among all lower neighbours proportional to (slope ** 1.1).

    The steepest-descent flow routing follows the standard D8 / MFD family that
    underlies the flow-path extraction discussed in reference [2] (Lindsay
    2015, doi:10.1002/hyp.10648). The MFD exponent 1.1 is a MODULE CHOICE
    (the Tarboton-style default), not a value taken from [2]; it is fixed here
    and is not exposed as an option.
    """
    rows, cols = dem.shape
    n = rows * cols
    flat = np.arange(n, dtype=np.int64).reshape(rows, cols)

    # padded elevation and flat index; borders are treated as no-data
    dem_p = np.pad(dem, 1, mode="constant", constant_values=np.nan)
    idx_p = np.pad(flat, 1, mode="constant", constant_values=-1)

    rec = np.full((n, 8), -1, dtype=np.int32)
    wgt = np.zeros((n, 8), dtype=np.float32)

    drops = []
    recs = []
    for dy, dx, distance in zip(
        (-1, -1, -1, 0, 0, 1, 1, 1),
        (-1, 0, 1, -1, 1, -1, 0, 1),
        (
            math.sqrt(2.0),
            1.0,
            math.sqrt(2.0),
            1.0,
            1.0,
            math.sqrt(2.0),
            1.0,
            math.sqrt(2.0),
        ),
    ):
        neigh = dem_p[1 + dy : 1 + dy + rows, 1 + dx : 1 + dx + cols]
        ridx = idx_p[1 + dy : 1 + dy + rows, 1 + dx : 1 + dx + cols]
        drop = (dem - neigh) / distance
        drop = np.where(np.isfinite(drop) & (drop > 0), drop, 0.0)
        drops.append(drop.ravel())
        recs.append(np.where(drop > 0, ridx, -1).astype(np.int32).ravel())

    drops = np.stack(drops, axis=1)  # (n, 8)
    recs = np.stack(recs, axis=1)  # (n, 8)
    valid = recs >= 0

    if method == "D8":
        j = np.argmax(drops, axis=1)
        selected = valid[np.arange(n), j]
        rec[np.arange(n)[selected], 0] = recs[np.arange(n)[selected], j[selected]]
        wgt[:, 0] = 0.0
        wgt[selected, 0] = 1.0
    else:  # MFD
        powered = np.power(drops, 1.1)
        total = powered.sum(axis=1)
        rec[:] = recs
        wgt[:] = np.where(
            total[:, None] > 0,
            powered / np.maximum(total, 1e-12)[:, None],
            0.0,
        )
        wgt[~valid] = 0.0
    return rec, wgt


def flow_accumulation(dem, method="D8"):
    """Vectorized, in-memory accumulation over a topological (level) order."""
    n = dem.size
    rec, wgt = flow_receivers(dem, method)
    finite = np.isfinite(dem.ravel())

    acc = np.ones(n, dtype=np.float64)
    acc[~finite] = 0.0
    indegree = np.bincount(rec[rec >= 0], minlength=n).astype(np.int64)
    indegree[~finite] = 0

    frontier = np.nonzero((indegree == 0) & (acc > 0))[0]
    while frontier.size:
        r = rec[frontier]  # (k, 8)
        w = wgt[frontier]  # (k, 8)
        mask = r >= 0
        if np.any(mask):
            rr = r[mask]
            owners = np.repeat(frontier[:, None], r.shape[1], axis=1)[mask]
            aa = acc[owners] * w[mask]
            np.add.at(acc, rr, aa)
            np.add.at(indegree, rr, -1)
        indegree[frontier] = -1
        frontier = np.nonzero(indegree == 0)[0]
    return acc.reshape(dem.shape), rec, wgt


# ---------------------------------------------------------------------------
# Step 4: Strahler order on the core network
# ---------------------------------------------------------------------------


def strahler_order(dem, core, rec):
    """Assign Strahler order to core cells on the steepest-descent (D8) graph.

    ``rec`` must be the D8 receiver array (column 0 holds the steepest
    downslope neighbour), also when the accumulation itself used MFD.

    Cells are visited in descending elevation order, which is a valid
    topological order because flow only moves to strictly lower cells.  For
    every cell the two largest incoming orders are tracked, so two (or more)
    tributaries of the same order correctly raise the order by one.
    """
    shape = dem.shape
    n = dem.size
    core_flat = core.ravel().astype(bool)
    dominant = rec[:, 0].astype(np.int64).copy()
    # only core-to-core links define the network topology
    inside = (dominant >= 0) & core_flat
    keep_link = np.zeros(n, dtype=bool)
    keep_link[inside] = core_flat[dominant[inside]]
    successor = np.where(keep_link, dominant, -1)

    o1 = np.zeros(n, dtype=np.int32)
    o2 = np.zeros(n, dtype=np.int32)
    order = np.zeros(n, dtype=np.int16)

    dem_flat = dem.ravel()
    visit = np.argsort(-np.where(core_flat, dem_flat, -np.inf), kind="stable")
    for i in visit.tolist():
        if not core_flat[i]:
            continue
        a = o1[i]
        b = o2[i]
        if a == 0:
            val = 1
        elif b == a:
            val = a + 1
        else:
            val = a
        order[i] = val
        j = successor[i]
        if j >= 0:
            aj = o1[j]
            bj = o2[j]
            if val >= aj:
                bj = aj
                aj = val
            elif val > bj:
                bj = val
            o1[j] = aj
            o2[j] = bj
    return order.reshape(shape)


# ---------------------------------------------------------------------------
# Step 3: threshold stability window
# ---------------------------------------------------------------------------


def threshold_scan(simulations_acc, thresholds, n_valid=None):
    """Ensemble density curve for a log-spaced threshold grid."""
    densities = []
    for thr in thresholds:
        if n_valid:
            densities.append(
                float(
                    np.mean(
                        [(a >= thr).sum() / float(n_valid) for a in simulations_acc]
                    )
                )
            )
        else:
            densities.append(
                float(np.mean([(a >= thr).sum() / a.size for a in simulations_acc]))
            )
    return np.asarray(densities, dtype=np.float64)


def stability_window(thresholds, densities, min_points=3, floor_fraction=0.3):
    """Find the contiguous window where relative density is least sensitive.

    Sensitivity is the elasticity ``|d ln(density) / d ln(threshold)|``: a
    value of 0.2 means that a 1 percent change of the threshold changes the
    network density by about 0.2 percent.  Every point of the window must
    also stay above ``floor_fraction`` of the maximum density, otherwise the
    flat tail where the network has almost vanished would always win.

    MODULE CHOICE (not from references [1] or [2]): the elasticity-based
    stability window is introduced by this module as a way to operationalise
    threshold uncertainty. The constants ``min_points=3`` (minimum window
    length) and ``floor_fraction=0.3`` (density floor as a fraction of the
    maximum, which excludes the near-empty tail) are heuristic defaults chosen
    for stable behaviour; they are not prescribed by either reference.
    """
    log_thr = np.log(thresholds)
    d = np.asarray(densities, dtype=np.float64)
    grad = np.gradient(d, log_thr)
    elas = np.abs(grad) / np.maximum(d, 1e-12)
    k = max(min_points, len(thresholds) // 5)
    floor = floor_fraction * float(d.max()) if d.size else 0.0
    best = None
    for size in range(k, len(thresholds) + 1):
        for start in range(0, len(thresholds) - size + 1):
            seg = d[start : start + size]
            if seg.min() < floor:
                continue
            score = float(elas[start : start + size].mean())
            if best is None or score < best[0]:
                best = (score, start, start + size - 1)
    if best is None:  # fallback: unconstrained window
        for size in range(k, len(thresholds) + 1):
            for start in range(0, len(thresholds) - size + 1):
                score = float(elas[start : start + size].mean())
                if best is None or score < best[0]:
                    best = (score, start, start + size - 1)
    if best is None:
        return {}
    _, lo, hi = best
    seg = d[lo : hi + 1]
    return {
        "threshold_min": float(thresholds[lo]),
        "threshold_max": float(thresholds[hi]),
        "density_min": float(seg.min()),
        "density_max": float(seg.max()),
        "mean_sensitivity": float(best[0]),
        "elasticity_mean": float(best[0]),
        "sensitivity_definition": "elasticity |d ln(density) / d ln(threshold)|",
        "density_floor_fraction": float(floor_fraction),
        "n_thresholds": int(hi - lo + 1),
        "interpretation": (
            "Inside this window the network density changes least per relative "
            "change of the threshold while staying above %.0f%% of the maximum "
            "density; choose the reference threshold within it."
            % (floor_fraction * 100.0)
        ),
    }


# ---------------------------------------------------------------------------
# GRASS vector delivery
# ---------------------------------------------------------------------------


def _run(*args, **kwargs):
    kwargs.setdefault("overwrite", gs.overwrite())
    gs.run_command(*args, **kwargs)


def vectorize(prefix, p_map, core_map, corridor_map, strahler_map, res, keep):
    """Produce graded stream segments, swing corridors and attribute columns."""
    out = {}
    core_null = prefix + "_core_null"
    thin = prefix + "_core_thin"
    streams = prefix + "_streams"
    dist_core = prefix + "_dist_core"
    swing_raw = prefix + "_swing_raw"
    swing_nbr = prefix + "_swing_nbr"
    corridor_null = prefix + "_corridor_null"
    corridor_vect = prefix + "_corridor_vect"

    # r.thin / r.to.vect treat 0 as a data value, so mask the 0/1 rasters to
    # a NULL background before skeletonizing or polygonizing them.
    _run(
        "r.mapcalc",
        expression="%s = if(%s == 1, 1, null())" % (core_null, core_map),
        quiet=True,
    )
    _run(
        "r.mapcalc",
        expression="%s = if(%s == 1, 1, null())" % (corridor_null, corridor_map),
        quiet=True,
    )

    _run("r.thin", input=core_null, output=thin, iterations=200, quiet=True)
    _run("r.to.vect", input=thin, output=streams, type="line", quiet=True)
    out["streams"] = streams

    # p statistics per segment (mean and minimum)
    _run(
        "v.rast.stats",
        map=streams,
        raster=p_map,
        column_prefix="p",
        method="average,minimum",
        quiet=True,
    )

    # swing width: full width (map units) of the transition band around a
    # segment = 2 x the largest distance-to-core among corridor cells within
    # a 7x7 neighbourhood of the segment. MODULE CHOICE: the factor 2 (full
    # width from a half-width distance) and the 7x7 neighbourhood are fixed
    # defaults chosen for a stable local estimate; neither comes from [1]/[2].
    _run("r.grow.distance", flags="m", input=core_null, distance=dist_core, quiet=True)
    _run(
        "r.mapcalc",
        expression="%s = if(%s == 1, 2.0 * %s, null())"
        % (swing_raw, corridor_map, dist_core),
        quiet=True,
    )
    _run(
        "r.neighbors",
        input=swing_raw,
        output=swing_nbr,
        method="maximum",
        size=7,
        quiet=True,
    )
    _run(
        "v.rast.stats",
        map=streams,
        raster=swing_nbr,
        column_prefix="swing",
        method="maximum",
        quiet=True,
    )

    # Strahler order per segment (maximum order along the segment)
    _run(
        "v.rast.stats",
        map=streams,
        raster=strahler_map,
        column_prefix="ord",
        method="maximum",
        quiet=True,
    )

    colnames = list(gs.vector_columns(streams).keys())
    rename = {
        "p_average": "p_mean",
        "p_minimum": "p_min",
        "swing_maximum": "swing_width",
        "ord_maximum": "strahler",
    }
    for old, new in rename.items():
        if old in colnames and new not in colnames:
            _run("v.db.renamecolumn", map=streams, column=(old, new))
            colnames[colnames.index(old)] = new

    if "priority" not in colnames:
        _run("v.db.addcolumn", map=streams, columns="priority varchar(16)")
    connections = gs.vector_db(streams)
    tablename = connections.get(1, {}).get("table")
    if tablename:
        cond = []
        if "p_mean" in colnames:
            # MODULE CHOICE: priority classes low/medium/high use the same
            # 0.95 / 0.50 cuts as the p_core / p_corridor class breaks above,
            # kept consistent so the vector labels match the raster classes.
            # They are not prescribed by references [1] or [2].
            cond.append(
                "CASE WHEN p_mean >= 0.95 THEN 'low' WHEN p_mean >= 0.5 "
                "THEN 'medium' ELSE 'high' END"
            )
        sql = "UPDATE %s SET priority = %s;" % (
            tablename,
            cond[0] if cond else "'unknown'",
        )
        gs.write_command("db.execute", input="-", stdin=sql)
    out["fields"] = ["p_mean", "p_min", "swing_width", "strahler", "priority"]

    _run(
        "r.to.vect", input=corridor_null, output=corridor_vect, type="area", quiet=True
    )
    out["corridor"] = corridor_vect
    if not keep:
        gs.run_command(
            "g.remove",
            type="raster",
            name=(core_null, thin, dist_core, swing_raw, swing_nbr, corridor_null),
            flags="f",
            quiet=True,
        )
    return out


def cleanup_maps(names, keep):
    if keep or not names:
        return
    gs.run_command("g.remove", type="raster", name=tuple(names), flags="f", quiet=True)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    options, flags = gs.parser()
    start = time.time()

    dem_name = options["dem"]
    prefix = options["prefix"]
    if not re.match(r"^[A-Za-z0-9_]+$", prefix):
        gs.fatal(_("Option <prefix> must contain only letters, digits and underscores"))

    n_sim = int(options["simulations"])
    sigma = float(options["sigma"])
    clen = float(options["correlation_length"])
    thr0 = float(options["threshold"])
    thr_sigma = float(options["threshold_uncertainty"])
    n_steps = int(options["threshold_steps"])
    method = options["method"]
    p_core = float(options["p_core"])
    p_corridor = float(options["p_corridor"])
    p_ghost = float(options["p_ghost"])
    tpi_radius = int(options["tpi_radius"])
    ghost_tpi = float(options["ghost_tpi"])
    seed = int(options["seed"])
    keep = bool(flags["k"])
    skip_vect = bool(flags["s"])

    for name, value, low in (
        ("simulations", n_sim, 1),
        ("threshold", thr0, 1),
        ("threshold_steps", n_steps, 3),
        ("sigma", sigma, 0),
        ("correlation_length", clen, 0),
        ("threshold_uncertainty", thr_sigma, 0),
        ("tpi_radius", tpi_radius, 1),
    ):
        if value < low:
            gs.fatal(_("Option <%s> must be >= %s") % (name, low))
    if not 0 <= p_ghost <= p_corridor <= p_core <= 1:
        gs.fatal(_("Require 0 <= p_ghost <= p_corridor <= p_core <= 1"))

    gs.use_temp_region()
    _run("g.region", raster=dem_name)
    region = gs.parse_command("g.region", flags="g")
    res = (abs(float(region["ewres"])) + abs(float(region["nsres"]))) / 2.0
    _message(
        _("Reading DEM <%s> (%s x %s cells)...")
        % (dem_name, region["rows"], region["cols"])
    )
    dem = _read_raster(dem_name)
    valid = np.isfinite(dem)
    if valid.sum() < 9:
        gs.fatal(_("Input DEM has too few valid cells"))

    rng = np.random.default_rng(seed)
    thr_min = (
        float(options["threshold_min"]) if options["threshold_min"] else thr0 / 10.0
    )
    thr_max = (
        float(options["threshold_max"]) if options["threshold_max"] else thr0 * 10.0
    )
    if thr_min >= thr_max:
        gs.fatal(_("threshold_min must be smaller than threshold_max"))
    thresholds = np.geomspace(thr_min, thr_max, n_steps)

    # ---- Step 1 + 2: dual propagation (DEM error + threshold jitter) ----
    count = np.zeros(dem.shape, dtype=np.float64)
    accumulations = []
    drawn_thresholds = []
    noise_stds = []
    for i in range(n_sim):
        err = correlated_noise(dem.shape, sigma, clen, rng)
        err[~valid] = 0.0
        perturbed = dem + err
        # MODULE CHOICE: the flow-accumulation threshold is jittered with a
        # log-normal draw (thr_i = thr0 * exp(N(0, thr_sigma))). The log-normal
        # form keeps thresholds positive and its spread is user-controlled via
        # threshold_uncertainty (default 0.25 ~ +/-25 percent). This is the
        # module's way to express threshold uncertainty; neither reference [1]
        # nor [2] prescribes this distribution or its parameter.
        if thr_sigma > 0:
            thr_i = thr0 * math.exp(rng.normal(0.0, thr_sigma))
        else:
            thr_i = thr0
        thr_i = max(1.0, thr_i)
        acc, _dummy_rec, _dummy_wgt = flow_accumulation(perturbed, method)
        channel = (acc >= thr_i) & valid
        count += channel
        accumulations.append(acc.astype(np.float32))
        drawn_thresholds.append(thr_i)
        noise_stds.append(float(err[valid].std()))
        _verbose(_("Simulation %s/%s done (threshold %.1f)") % (i + 1, n_sim, thr_i))
    p = count / n_sim

    # ---- Step 3: probability, entropy and threshold stability ----
    # p is the Monte Carlo occurrence frequency from Step 1+2: it estimates
    # P(cell is a channel) under the error model of reference [1].
    # H is Shannon entropy of that Bernoulli outcome (1 = maximally uncertain
    # at p=0.5, 0 = certain); this is a standard information-theoretic measure
    # computed from p, not a quantity imported from [1] or [2].
    H = np.zeros_like(p)
    interior = (p > 0) & (p < 1)
    H[interior] = -p[interior] * np.log2(p[interior]) - (1 - p[interior]) * np.log2(
        1 - p[interior]
    )
    densities = threshold_scan(accumulations, thresholds, int(valid.sum()))
    window = stability_window(thresholds, densities)

    # MODULE CHOICE: probability class breaks p_core / p_corridor / p_ghost
    # (defaults 0.95 / 0.50 / 0.10) are user-adjustable classification
    # thresholds, not values from references [1] or [2]. With n_sim=30,
    # p_core=0.95 means a cell is a channel in >=29 of 30 simulations.
    # The ghost test additionally uses a local topographic position index
    # (TPI = elevation - mean elevation in a radius-tpi_radius window); both
    # tpi_radius and ghost_tpi are MODULE CHOICE defaults for identifying
    # valley bottoms that rarely carry a simulated channel.
    core = (p >= p_core) & valid
    corridor = (p >= p_corridor) & (p < p_core) & valid
    ghost_candidate = (p <= p_ghost) & valid
    window_mean = _box_mean(np.where(valid, dem, 0.0), tpi_radius, valid)
    tpi = dem - window_mean
    ghost = ghost_candidate & (tpi <= ghost_tpi)

    # ---- Step 5: raster delivery ----
    out_maps = {
        "p": prefix + "_p",
        "entropy": prefix + "_H",
        "core": prefix + "_core",
        "corridor": prefix + "_corridor",
        "ghost": prefix + "_ghost",
        "strahler": prefix + "_strahler",
    }
    _write_raster(out_maps["p"], p, "Channel occurrence probability")
    _write_raster(out_maps["entropy"], H, "Channel occurrence entropy (bits)")
    _write_raster(
        out_maps["core"], core.astype(np.int32), "Core reliable network", integer=True
    )
    _write_raster(
        out_maps["corridor"],
        corridor.astype(np.int32),
        "Swing corridor band",
        integer=True,
    )
    _write_raster(
        out_maps["ghost"], ghost.astype(np.int32), "Ghost valley segments", integer=True
    )

    # ---- Step 4: Strahler order and vector grading ----
    # Strahler topology is always defined on the steepest-descent (D8) graph,
    # also when accumulation itself used MFD.
    rec_d8, _unused_wgt = flow_receivers(dem, "D8")
    order = strahler_order(dem, core, rec_d8)
    _write_raster(
        out_maps["strahler"], order, "Strahler order of core network", integer=True
    )

    vectors = {}
    if not skip_vect:
        _message(_("Vectorizing core network and swing corridor..."))
        vectors = vectorize(
            prefix,
            out_maps["p"],
            out_maps["core"],
            out_maps["corridor"],
            out_maps["strahler"],
            res,
            keep,
        )
    if not keep:
        cleanup_maps([], keep)

    # ---- Step 5: JSON report ----
    report_path = options["report"] or os.path.join(
        os.getcwd(), prefix + "_report.json"
    )
    version = gs.read_command("g.version", flags="g", quiet=True).strip() or ""
    try:
        version = gs.parse_command("g.version", flags="g", quiet=True).get(
            "version", version
        )
    except Exception:
        pass
    report = {
        "module": "r.hydro.reliability",
        "version": VERSION,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "grass_version": version,
        "region": {
            "rows": int(region["rows"]),
            "cols": int(region["cols"]),
            "n": float(region["n"]),
            "s": float(region["s"]),
            "e": float(region["e"]),
            "w": float(region["w"]),
            "nsres": float(region["nsres"]),
            "ewres": float(region["ewres"]),
        },
        "parameters": {
            "dem": dem_name,
            "prefix": prefix,
            "simulations": n_sim,
            "sigma": sigma,
            "correlation_length": clen,
            "threshold": thr0,
            "threshold_uncertainty": thr_sigma,
            "threshold_min": thr_min,
            "threshold_max": thr_max,
            "threshold_steps": n_steps,
            "method": method,
            "p_core": p_core,
            "p_corridor": p_corridor,
            "p_ghost": p_ghost,
            "tpi_radius": tpi_radius,
            "ghost_tpi": ghost_tpi,
            "seed": seed,
        },
        "reproducibility": {
            "seed": seed,
            "numpy_version": np.__version__,
            "command": "r.hydro.reliability dem=%s prefix=%s simulations=%d sigma=%g "
            "correlation_length=%g threshold=%g threshold_uncertainty=%g "
            "method=%s seed=%d"
            % (dem_name, prefix, n_sim, sigma, clen, thr0, thr_sigma, method, seed),
        },
        "dual_propagation": {
            "dem_error_std_requested": sigma,
            "dem_error_std_realized_mean": float(np.mean(noise_stds)),
            "threshold_mean": float(np.mean(drawn_thresholds)),
            "threshold_std": float(np.std(drawn_thresholds)),
            "threshold_min": float(np.min(drawn_thresholds)),
            "threshold_max": float(np.max(drawn_thresholds)),
        },
        "threshold_stability": dict(
            window,
            curve=[
                {"threshold": float(t), "density": float(d)}
                for t, d in zip(thresholds, densities)
            ],
        ),
        "statistics": {
            "valid_cells": int(valid.sum()),
            "p_mean": float(p[valid].mean()),
            "p_max": float(p[valid].max()),
            "entropy_mean": float(H[valid].mean()),
            "entropy_max": float(H[valid].max()),
            "core_cells": int(core.sum()),
            "corridor_cells": int(corridor.sum()),
            "ghost_cells": int(ghost.sum()),
            "core_density": float(core.sum() / valid.sum()),
            "strahler_max": int(order.max()),
        },
        "outputs": {"rasters": out_maps, "vectors": vectors, "report": report_path},
        "runtime_seconds": round(time.time() - start, 3),
    }
    with open(report_path, "w", encoding="utf-8") as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2)
    _message(_("Report written to <%s>") % report_path)
    _message(
        _("Stability window: threshold %.1f - %.1f (%d of %d scan points)")
        % (
            window.get("threshold_min", thr0),
            window.get("threshold_max", thr0),
            window.get("n_thresholds", 0),
            n_steps,
        )
    )
    _message(_("Done in %.1f s") % (time.time() - start))
    gs.del_temp_region()
    return 0


if __name__ == "__main__":
    sys.exit(main())
