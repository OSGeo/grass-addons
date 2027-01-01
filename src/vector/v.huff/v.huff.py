#!/usr/bin/env python3

############################################################################
#
# MODULE:       v.huff
# AUTHOR(S):    Graduate project (Human Geography & Urban-Rural Planning)
# PURPOSE:      Huff gravity model: estimate the probability that each demand
#               location chooses each competing facility, based on facility
#               attractiveness and distance (friction of distance).
# COPYRIGHT:    (C) 2026 by the GRASS Development Team
#
#               This program is free software under the GNU General Public
#               License (>=v2). Read the file COPYING that comes with GRASS
#               for details.
#
#############################################################################
#
# Reference:
#   Huff, D. L. (1964). Defining and estimating a trading area.
#   Journal of Marketing, 28(3), 34-38.
#

# %module
# % description: Huff gravity model for facility choice probability from demand locations.
# % keyword: vector
# % keyword: huff
# % keyword: gravity model
# % keyword: choice probability
# % keyword: service facilities
# %end

# %option G_OPT_V_MAP
# % key: demand
# % label: Demand locations
# % description: Vector map of demand units (residential points/centroids).
# % required: yes
# %end

# %option G_OPT_V_MAP
# % key: supply
# % label: Supply locations (competing facilities)
# % description: Vector map of facilities carrying an attractiveness/capacity column.
# % required: yes
# %end

# %option
# % key: supply_attr
# % type: string
# % label: Attractiveness/capacity column on supply map
# % description: Attribute column representing facility attractiveness (size, capacity, places).
# % required: yes
# % answer: capacity
# %end

# %option
# % key: beta
# % type: double
# % label: Distance decay exponent beta
# % description: Friction-of-distance exponent (typical 1.0-2.0).
# % required: yes
# % answer: 1.5
# %end

# %option
# % key: threshold
# % type: double
# % label: Optional maximum distance (meters)
# % description: Facilities beyond this distance are excluded; 0 means no cutoff.
# % required: no
# % answer: 0
# %end

# %option
# % key: output
# % type: string
# % label: Output demand map with Huff results
# % description: Copy of demand map with assigned-facility and probability columns.
# % required: yes
# %end

# %option
# % key: prob_column
# % type: string
# % label: Probability column name
# % description: Output column for the probability of the chosen (most likely) facility.
# % answer: huff_prob
# %end

# %option
# % key: choice_column
# % type: string
# % label: Chosen facility column name
# % description: Output column holding the category/name of the most likely facility.
# % answer: huff_choice
# %end

# %option
# % key: network_dist
# % type: string
# % label: Precomputed network distance matrix (pickle)
# % description: Optional pickle with dict {supply_idx: {demand_idx: dist_m}}; if omitted, Euclidean distance is used.
# % required: no
# %end

import os
import pickle
import sqlite3
import numpy as np
import grass.script as gs


def _sqlite_path():
    gv = gs.gisenv()
    conn = gs.db_connection()
    db = conn["database"]
    db = db.replace("$GISDBASE", gv["GISDBASE"])
    db = db.replace("$LOCATION_NAME", gv["LOCATION_NAME"])
    db = db.replace("$MAPSET", gv["MAPSET"])
    return db


def bulk_update(table, values, cats, col):
    db = _sqlite_path()
    con = sqlite3.connect(db)
    cur = con.cursor()
    cur.executemany(
        f"UPDATE {table} SET {col}=? WHERE cat=?",
        [(float(v), int(c)) for v, c in zip(values, cats)],
    )
    con.commit()
    con.close()


def read_points(vec):
    info = gs.vector_db_select(vec)
    cols = info["columns"]
    attr = info["values"]
    out = gs.read_command("v.out.ascii", input=vec, format="point",
                          separator="pipe", errors="fatal")
    cats, coords = [], []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("|")
        cats.append(int(parts[-1]))
        coords.append([float(parts[0]), float(parts[1])])
    return cats, np.asarray(coords, dtype=float), attr, cols


def col_index(cols, name):
    for i, c in enumerate(cols):
        if c.lower() == name.lower():
            return i
    gs.fatal("Column <{0}> not found. Available: {1}".format(name, cols))


def idx_order(cats, attr, cols, name="idx"):
    """Return a stable index array (pkl row order) for features, keyed by the `idx`
    attribute column, independent of GRASS geometry/cat ordering. Returns None if absent.
    """
    try:
        ci = col_index(cols, name)
    except gs.FatalError:
        return None
    return np.array([int(attr[int(c)][ci]) for c in cats], dtype=int)


def column_values(cats, attr, cols, name):
    ci = col_index(cols, name)
    vals = []
    for cat in cats:
        row = attr.get(int(cat))
        if row is None:
            vals.append(0.0)
            continue
        v = row[ci]
        try:
            vals.append(float(v) if v not in (None, "") else 0.0)
        except ValueError:
            vals.append(0.0)
    return np.asarray(vals, dtype=float)


def main():
    opts, _ = gs.parser()
    demand = opts["demand"]
    supply = opts["supply"]
    attr_col = opts["supply_attr"]
    beta = float(opts["beta"])
    d0 = float(opts["threshold"])
    out_map = opts["output"]
    prob_col = opts["prob_column"]
    choice_col = opts["choice_column"]
    net_pkl = opts.get("network_dist") or ""

    if beta < 0:
        gs.fatal("Distance decay exponent beta must be >= 0.")

    d_ids, d_xy, d_attr, d_cols = read_points(demand)
    s_ids, s_xy, s_attr, s_cols = read_points(supply)
    A = column_values(s_ids, s_attr, s_cols, attr_col)
    d_idx = idx_order(d_ids, d_attr, d_cols)
    s_idx = idx_order(s_ids, s_attr, s_cols)

    gs.message("Demand units: {0}; facilities: {1}".format(len(d_xy), len(s_xy)))

    # distances: demand N x supply M
    dx = d_xy[:, 0][:, None] - s_xy[:, 0][None, :]
    dy = d_xy[:, 1][:, None] - s_xy[:, 1][None, :]
    D = np.sqrt(dx * dx + dy * dy)

    # optional precomputed walking-network distance matrix (M x N, meters)
    # matrix keys are supply/demand indices from the source feature order;
    # map them onto this layer via the stable `idx` attribute column.
    # D here is N x M (demand x supply); the pkl row j=supply, col i=demand.
    if net_pkl and os.path.exists(net_pkl):
        m = pickle.load(open(net_pkl, "rb"))
        dist = m["dist"] if "dist" in m else m
        if d_idx is None or s_idx is None:
            gs.fatal("network_dist requires an 'idx' column on both demand and supply maps")
        Dnet = np.full(D.shape, np.inf)  # N x M
        s_set = set(s_idx.tolist()); d_set = set(d_idx.tolist())
        for j, row in dist.items():
            if j not in s_set:
                continue
            jp = int(np.where(s_idx == j)[0][0])
            for i, d in row.items():
                if i in d_set:
                    ip = int(np.where(d_idx == i)[0][0])
                    Dnet[ip, jp] = float(d)
        # Network mode: keep unreachable pairs at infinity (no Euclidean fallback).
        D = Dnet
        gs.message("Using network distance matrix: {0}".format(net_pkl))

    # optional cutoff
    if d0 > 0:
        D[D > d0] = np.inf

    # Huff utility: attractiveness * distance^(-beta); guard coincident points
    Dsafe = np.where(D > 1.0, D, 1.0)
    util = A[None, :] * np.power(Dsafe, -beta)
    util[~np.isfinite(util)] = 0.0

    # normalize over facilities -> choice probabilities P[i,j]
    denom = util.sum(axis=1, keepdims=True)
    denom = np.where(denom > 0, denom, 1.0)
    P = util / denom

    choice_idx = P.argmax(axis=1)
    prob_max = P.max(axis=1)
    chosen_cat = [s_ids[i] for i in choice_idx]

    # write output
    gs.run_command("g.copy", vector=f"{demand},{out_map}", errors="fatal")
    gs.run_command("v.db.addcolumn", map=out_map,
                   columns=f"{prob_col} double precision, {choice_col} integer",
                   errors="fatal")
    bulk_update(out_map, prob_max, d_ids, prob_col)
    bulk_update(out_map, chosen_cat, d_ids, choice_col)

    gs.message("Huff results written to <{0}>: <{1}>, <{2}>".format(
        out_map, prob_col, choice_col))
    gs.message("Mean max-choice probability: {0:.4f}".format(float(prob_max.mean())))


if __name__ == "__main__":
    main()
