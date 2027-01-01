#!/usr/bin/env python3

############################################################################
#
# MODULE:       v.2sfca
# AUTHOR(S):    Graduate project (Human Geography & Urban-Rural Planning)
# PURPOSE:      Two-Step Floating Catchment Area (2SFCA) accessibility analysis
#               for public service facilities. Computes a supply-demand ratio
#               at each facility (step 1) and an accessibility score at each
#               demand location (step 2), with an optional distance-decay
#               (gravity) kernel.
# COPYRIGHT:    (C) 2026 by the GRASS Development Team
#
#               This program is free software under the GNU General Public
#               License (>=v2). Read the file COPYING that comes with GRASS
#               for details.
#
#############################################################################
#
# References:
#   Luo, W., & Wang, F. (2003). Spatial accessibility to primary care in
#   Illinois: A two-step floating catchment area method.
#   Environment and Planning B, 30(4), 537-551.
#
# %module
# % description: Two-Step Floating Catchment Area (2SFCA) accessibility to public service facilities.
# % keyword: vector
# % keyword: accessibility
# % keyword: 2sfca
# % keyword: floating catchment
# % keyword: service facilities
# %end

# %option G_OPT_V_MAP
# % key: demand
# % label: Demand locations (residential population points/centroids)
# % description: Vector map of demand units; carries population column.
# % required: yes
# %end

# %option G_OPT_V_MAP
# % key: supply
# % label: Supply locations (public service facilities)
# % description: Vector map of facilities; carries capacity/supply column.
# % required: yes
# %end

# %option
# % key: demand_pop
# % type: string
# % label: Population column on demand map
# % description: Attribute column holding population weight for each demand unit.
# % required: yes
# % answer: pop
# %end

# %option
# % key: supply_cap
# % type: string
# % label: Capacity column on supply map
# % description: Attribute column holding facility capacity (e.g. beds, places).
# % required: yes
# % answer: capacity
# %end

# %option
# % key: threshold
# % type: double
# % label: Catchment radius d0 (meters)
# % description: Maximum walking/service distance in meters (15-min circle: 800-1000 m per GB 50180-2018).
# % required: yes
# % answer: 1000
# %end

# %option
# % key: decay
# % type: string
# % label: Distance decay function
# % options: none,gravity
# % description: none = hard cutoff (classic 2SFCA); gravity = 1/d^2 kernel within threshold.
# % answer: none
# % required: no
# %end

# %option
# % key: output
# % type: string
# % label: Output demand map with accessibility column
# % description: Copy of demand map with added column "accessibility" (2SFCA score).
# % required: yes
# %end

# %option
# % key: suffix
# % type: string
# % label: Accessibility output column name
# % description: Name of the column written to the output demand map.
# % answer: accessibility
# % required: no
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
    """Resolve the GRASS sqlite database file path."""
    gv = gs.gisenv()
    conn = gs.db_connection()
    db = conn["database"]
    db = db.replace("$GISDBASE", gv["GISDBASE"])
    db = db.replace("$LOCATION_NAME", gv["LOCATION_NAME"])
    db = db.replace("$MAPSET", gv["MAPSET"])
    return db


def bulk_update(table, cat_col, values, cats, col):
    """Batch UPDATE a sqlite table in one transaction (cat -> value)."""
    db = _sqlite_path()
    con = sqlite3.connect(db)
    cur = con.cursor()
    cur.executemany(
        f"UPDATE {table} SET {col}=? WHERE {cat_col}=?",
        [(float(v), int(c)) for v, c in zip(values, cats)],
    )
    con.commit()
    con.close()


def read_points(vec):
    """Read vector points aligned by category.

    Returns (cats, coords Nx2, values_by_cat, columns).
    Geometry comes from v.out.ascii; attributes from vector_db_select (dict keyed by cat).
    """
    info = gs.vector_db_select(vec)
    cols = info["columns"]
    attr = info["values"]  # dict: cat(str) -> list of column values

    out = gs.read_command("v.out.ascii", input=vec, format="point",
                          separator="pipe", errors="fatal")
    cats, coords = [], []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("|")
        x, y = float(parts[0]), float(parts[1])
        cat = int(parts[-1])
        cats.append(cat)
        coords.append([x, y])
    return cats, np.asarray(coords, dtype=float), attr, cols


def idx_order(cats, attr, cols, name="idx"):
    """Return a stable index array (pkl row order) for features, keyed by the `idx`
    attribute column, independent of GRASS geometry/cat ordering.

    Returns None if the column is absent.
    """
    try:
        ci = col_index(cols, name)
    except gs.FatalError:
        return None
    return np.array([int(attr[int(c)][ci]) for c in cats], dtype=int)


def col_index(cols, name):
    for i, c in enumerate(cols):
        if c.lower() == name.lower():
            return i
    gs.fatal("Column <{0}> not found. Available: {1}".format(name, cols))


def column_values(cats, attr, cols, name):
    """Align a numeric attribute column to the geometry order (by cat)."""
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


def decay_weight(dist, d0, mode):
    if mode == "gravity":
        # gravity kernel 1/d^2; avoid divide-by-zero at coincident points
        w = np.where(dist > 1.0, 1.0 / np.square(dist), 1.0)
        w[dist > d0] = 0.0
        return w
    # hard cutoff: weight 1 within threshold
    return (dist <= d0).astype(float)


def main():
    opts, _ = gs.parser()
    demand = opts["demand"]
    supply = opts["supply"]
    pop_col = opts["demand_pop"]
    cap_col = opts["supply_cap"]
    d0 = float(opts["threshold"])
    decay = opts["decay"]
    out_map = opts["output"]
    out_col = opts["suffix"]
    net_pkl = opts.get("network_dist") or ""

    if d0 <= 0:
        gs.fatal("Catchment radius must be positive.")

    # --- read demand ---
    d_ids, d_xy, d_attr, d_cols = read_points(demand)
    P = column_values(d_ids, d_attr, d_cols, pop_col)
    d_idx = idx_order(d_ids, d_attr, d_cols)

    # --- read supply ---
    s_ids, s_xy, s_attr, s_cols = read_points(supply)
    S = column_values(s_ids, s_attr, s_cols, cap_col)
    s_idx = idx_order(s_ids, s_attr, s_cols)

    gs.message("Demand units: {0}; facilities: {1}".format(len(d_xy), len(s_xy)))

    # pairwise distances (map CRS is projected, units = meters)
    # d_xy (N,2), s_xy (M,2)
    dx = d_xy[:, 0][None, :] - s_xy[:, 0][:, None]  # M x N
    dy = d_xy[:, 1][None, :] - s_xy[:, 1][:, None]
    D = np.sqrt(dx * dx + dy * dy)

    # optional precomputed walking-network distance matrix (M x N, meters)
    # matrix keys are supply/demand indices from the source feature order;
    # map them onto this layer via the stable `idx` attribute column.
    if net_pkl and os.path.exists(net_pkl):
        m = pickle.load(open(net_pkl, "rb"))
        dist = m["dist"] if "dist" in m else m
        if d_idx is None or s_idx is None:
            gs.fatal("network_dist requires an 'idx' column on both demand and supply maps")
        Dnet = np.full(D.shape, np.inf)
        for j, row in dist.items():
            jp = int(np.where(s_idx == j)[0][0]) if j in set(s_idx.tolist()) else None
            if jp is None:
                continue
            for i, d in row.items():
                ip = int(np.where(d_idx == i)[0][0]) if i in set(d_idx.tolist()) else None
                if ip is not None:
                    Dnet[jp, ip] = float(d)
        # Network mode: keep unreachable pairs at infinity (no Euclidean fallback),
        # so points not connected by the walking network are treated as inaccessible.
        D = Dnet
        gs.message("Using network distance matrix: {0}".format(net_pkl))

    W = decay_weight(D, d0, decay)  # M x N weights

    # Step 1: facility supply-demand ratio R_j = S_j / sum_i(W_ji * P_i)
    demand_in = W * P[None, :]
    denom = demand_in.sum(axis=1)
    R = np.zeros(len(s_xy))
    nz = denom > 0
    R[nz] = S[nz] / denom[nz]

    # Step 2: accessibility A_i = sum_j(W_ij * R_j)
    Wt = W.T  # N x M
    A = Wt.dot(R)

    # write output: copy demand map, add column, batch update values
    gs.run_command("g.copy", vector=f"{demand},{out_map}", errors="fatal")
    gs.run_command("v.db.addcolumn", map=out_map,
                   columns=f"{out_col} double precision", errors="fatal")
    bulk_update(out_map, "cat", A, d_ids, out_col)

    gs.message("2SFCA accessibility written to <{0}>, column <{1}>".format(out_map, out_col))
    gs.message("Accessibility min={0:.4f} mean={1:.4f} max={2:.4f}".format(
        float(A.min()), float(A.mean()), float(A.max())))


if __name__ == "__main__":
    main()
