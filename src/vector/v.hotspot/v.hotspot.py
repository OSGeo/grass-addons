#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# MODULE:       v.hotspot
#
# AUTHOR(S):    曾祥帆 (Xiangfan Zeng)
#               School of Geography and Environmental Planning,
#               Gannan Normal University
#               Supervisor: 王德辉 (Dehui Wang)
#
# PURPOSE:      Compute global Moran's I, Anselin Local Moran's I (LISA) and
#               Getis-Ord Gi* hotspot statistics for polygon or point vector
#               maps, with conditional permutation inference.
#
# COPYRIGHT:    (C) 2026 by 曾祥帆 (Xiangfan Zeng)
#               This program is free software under the GNU General Public
#               License (>=v2). Read the file COPYING that comes with GRASS
#               for details.
#
# REFERENCES:   Moran, P. A. P. (1950). Notes on continuous stochastic
#               phenomena. Biometrika 37(1/2), 17-23.
#               Anselin, L. (1995). Local indicators of spatial association -
#               LISA. Geographical Analysis 27(2), 93-115.
#               Getis, A. & Ord, J. K. (1992). The analysis of spatial
#               association by use of distance statistics. Geographical
#               Analysis 24(3), 189-206.
#               Ord, J. K. & Getis, A. (1995). Local spatial autocorrelation
#               statistics: distributional issues and an application.
#               Geographical Analysis 27(4), 286-306.
#
# %module
# % description: Computes global Moran's I, Anselin Local Moran's I and Getis-Ord Gi* hotspot statistics.
# % keyword: vector
# % keyword: spatial statistics
# % keyword: spatial autocorrelation
# % keyword: hotspot analysis
# % keyword: local indicators of spatial association
# %end
# %option
# % key: input
# % type: string
# % gisprompt: old,vector,vector
# % description: Name of input vector map
# % required: yes
# %end
# %option
# % key: column
# % type: string
# % description: Numeric attribute column to analyse (e.g. population density or case count)
# % required: yes
# %end
# %option
# % key: output
# % type: string
# % gisprompt: new,vector,vector
# % description: Name for output vector map with hotspot statistics appended to its attribute table
# % required: no
# %end
# %option
# % key: layer
# % type: integer
# % description: Layer number of the input vector map
# % answer: 1
# % options: 1-2147483647
# %end
# %option
# % key: weight
# % type: string
# % description: Spatial weights definition
# % options: adjacency,knn
# % answer: adjacency
# %end
# %option
# % key: k
# % type: integer
# % description: Number of nearest neighbours for weight=knn
# % answer: 4
# % options: 1-100
# %end
# %option
# % key: centroid
# % type: string
# % description: Representative point for polygon kNN distances (geometric = area-weighted center of mass, topological = GRASS centroid inside the polygon)
# % options: geometric,topological
# % answer: geometric
# %end
# %option
# % key: standardize
# % type: string
# % description: Row standardization of the spatial weights matrix
# % options: row,none
# % answer: row
# %end
# %option
# % key: grid
# % type: integer
# % description: Number of raster cells along the longer side when building rook adjacency
# % answer: 1024
# % options: 32-8192
# %end
# %option
# % key: permutations
# % type: integer
# % description: Number of conditional permutations for pseudo p-values (0 = analytical global test only)
# % answer: 999
# % options: 0-99999
# %end
# %option
# % key: alpha
# % type: double
# % description: Significance level for hotspot and LISA cluster classification
# % answer: 0.05
# % options: 0.001-0.5
# %end
# %option
# % key: seed
# % type: integer
# % description: Random seed for the permutation test
# % answer: 42
# %end
# %option
# % key: stats
# % type: string
# % gisprompt: new,file,file
# % description: Optional CSV file for per-feature statistics
# % required: no
# %end
# %option
# % key: global_csv
# % type: string
# % gisprompt: new,file,file
# % description: Optional CSV file for global Moran's I summary
# % required: no
# %end
# %flag
# % key: g
# % description: Compute only global Moran's I (skip local statistics and output map)
# %end

import csv
import gettext
import json
import math
import os
import shutil
import sys
import tempfile

import numpy as np

_ = gettext.gettext

try:
    import grass.script as gs
    from grass.script import array as garray

    GRASS_AVAILABLE = True
except ImportError:
    gs = None
    garray = None
    GRASS_AVAILABLE = False


# ---------------------------------------------------------------------------
# Core algorithm (independent of GRASS; usable for unit testing)
# ---------------------------------------------------------------------------


class SpatialWeights:
    """Sparse spatial weights matrix stored in compressed sparse row form.

    Parameters ``indptr``, ``indices`` and ``data`` follow the standard CSR
    layout; ``row_ids`` caches the row index of every non-zero entry so that
    repeated matrix-vector products during permutation tests only require a
    single ``numpy.bincount`` call.
    """

    def __init__(self, n, edges, standardize="row", symmetric=False, diagonal=False):
        if n < 2:
            raise ValueError("at least two features are required")
        if standardize not in ("row", "none"):
            raise ValueError("standardize must be 'row' or 'none'")
        self.n = int(n)
        self.standardize = standardize
        entries = set()
        for a, b in edges:
            ai, bi = int(a), int(b)
            if not (0 <= ai < self.n and 0 <= bi < self.n):
                raise ValueError("edge index out of range")
            entries.add((ai, bi))
            if symmetric:
                entries.add((bi, ai))
        if diagonal:
            for i in range(self.n):
                entries.add((i, i))
        ordered = sorted(entries)
        indptr = [0] * (self.n + 1)
        for row, _ in ordered:
            indptr[row + 1] += 1
        for i in range(self.n):
            indptr[i + 1] += indptr[i]
        indices = [col for _, col in ordered]
        data = np.ones(len(indices), dtype=np.float64)
        indptr = np.asarray(indptr, dtype=np.int64)
        indices = np.asarray(indices, dtype=np.int64)
        row_ids = np.repeat(np.arange(self.n, dtype=np.int64), np.diff(indptr))
        if standardize == "row":
            row_sum = np.bincount(row_ids, weights=data, minlength=self.n)
            nonzero = row_sum > 0
            scale = np.ones(self.n, dtype=np.float64)
            scale[nonzero] = 1.0 / row_sum[nonzero]
            data = data * scale[row_ids]
        self.indptr = indptr
        self.indices = indices
        self.data = data
        self.row_ids = row_ids
        self.row_sum = np.bincount(row_ids, weights=data, minlength=self.n)
        self.row_sumsq = np.bincount(row_ids, weights=data**2, minlength=self.n)
        self.col_sum = np.bincount(indices, weights=data, minlength=self.n)
        self.nnz = int(data.size)
        self.s0 = float(data.sum())
        self.s1 = 0.0
        if self.nnz:
            transpose = self._transpose_values()
            pair_sum = data + transpose
            self.s1 = 0.5 * float(np.dot(pair_sum, pair_sum))
        totals = self.row_sum + self.col_sum
        self.s2 = float(np.dot(totals, totals))

    def _transpose_values(self):
        """Return w_ji for each stored (i, j) entry, zero when absent."""
        pairs = list(zip(self.row_ids.tolist(), self.indices.tolist()))
        lookup = {(row, col): pos for pos, (row, col) in enumerate(pairs)}
        out = np.zeros(self.nnz, dtype=np.float64)
        for pos, (row, col) in enumerate(pairs):
            other = lookup.get((col, row))
            if other is not None:
                out[pos] = self.data[other]
        return out

    def multiply(self, x):
        """Return ``W @ x`` as a 1-D NumPy array."""
        x = np.asarray(x, dtype=np.float64)
        if x.shape != (self.n,):
            raise ValueError("vector length does not match weights matrix")
        return np.bincount(
            self.row_ids,
            weights=self.data * x[self.indices],
            minlength=self.n,
        )


def global_morans_i(x, weights):
    """Global Moran's I with analytical expectation and normal variance.

    Returns a dictionary with ``morans_i``, ``expected_i``, ``variance``,
    ``z_score`` and ``p_value``. The variance is the Cliff-Ord normal
    approximation; permutation inference is computed separately by
    ``permutation_test``.
    """
    x = np.asarray(x, dtype=np.float64)
    n = x.size
    if n != weights.n:
        raise ValueError("vector length does not match weights matrix")
    if weights.s0 <= 0:
        raise ValueError("spatial weights matrix has no non-zero entries")
    centered = x - x.mean()
    denom = float(np.dot(centered, centered))
    if denom <= 0:
        raise ValueError("attribute column has zero variance")
    z = centered / math.sqrt(denom / n)
    i_obs = float(np.dot(z, weights.multiply(z))) / weights.s0
    expected = -1.0 / (n - 1)
    if n < 3:
        variance, z_score, p_value = float("nan"), float("nan"), float("nan")
    else:
        numerator = n * n * weights.s1 - n * weights.s2 - 2.0 * weights.s0**2
        denominator = (n - 1) * (n - 2) * weights.s0**2
        variance = numerator / denominator - expected**2
        if variance > 0:
            z_score = (i_obs - expected) / math.sqrt(variance)
            p_value = math.erfc(abs(z_score) / math.sqrt(2.0))
        else:
            variance = 0.0
            z_score, p_value = 0.0, 1.0
    return {
        "morans_i": i_obs,
        "expected_i": expected,
        "variance": variance,
        "z_score": z_score,
        "p_value": p_value,
    }


def local_statistics(x, weights, gi_weights):
    """Compute Anselin Local Moran's I and Getis-Ord Gi* z-scores.

    ``gi_weights`` must be a spatial weights matrix with a self-weight on
    the diagonal (Gi* includes each observation itself). Both statistics
    follow the standard definitions; z-scores and pseudo p-values are
    obtained by conditional permutation in ``permutation_test``.
    """
    x = np.asarray(x, dtype=np.float64)
    n = x.size
    if n != weights.n or n != gi_weights.n:
        raise ValueError("vector length does not match weights matrix")
    mean = float(x.mean())
    sd = math.sqrt(float(np.mean((x - mean) ** 2)))
    if sd <= 0:
        raise ValueError("attribute column has zero variance")
    z = (x - mean) / sd
    lag_z = weights.multiply(z)
    lisa_i = z * lag_z
    lisa_expected = -weights.row_sum / (n - 1)

    if gi_weights.s0 <= 0:
        raise ValueError("Gi* weights matrix has no non-zero entries")
    gi_num = gi_weights.multiply(x) - mean * gi_weights.row_sum
    gi_var = (n * gi_weights.row_sumsq - gi_weights.row_sum**2) / (n - 1)
    gi_denom = sd * np.sqrt(np.maximum(gi_var, 0.0))
    gi_z = np.divide(
        gi_num,
        gi_denom,
        out=np.zeros(n, dtype=np.float64),
        where=gi_denom > 0,
    )
    return {
        "z_score": z,
        "lag_z": lag_z,
        "lisa_i": lisa_i,
        "lisa_expected": lisa_expected,
        "gi_z": gi_z,
    }


class _RunningStat:
    """Online mean, variance and tail count for permutation inference."""

    def __init__(self, size, centre):
        self.size = size
        self.centre = np.asarray(centre, dtype=np.float64)
        self.mean = np.zeros(size, dtype=np.float64)
        self.m2 = np.zeros(size, dtype=np.float64)
        self.tail = np.zeros(size, dtype=np.int64)
        self.count = 0

    def update_against(self, values, observed):
        """Update moments of ``values`` and count tails relative to ``observed``."""
        values = np.asarray(values, dtype=np.float64)
        observed = np.asarray(observed, dtype=np.float64)
        centre = self.centre
        self.count += 1
        delta = values - self.mean
        self.mean += delta / self.count
        self.m2 += delta * (values - self.mean)
        self.tail += np.abs(values - centre) >= np.abs(observed - centre)

    def summarize(self, observed):
        observed = np.asarray(observed, dtype=np.float64)
        if self.count < 2:
            return (
                np.zeros_like(observed),
                np.ones_like(observed),
                self.mean.copy(),
            )
        std = np.sqrt(self.m2 / self.count)
        z = np.divide(
            observed - self.mean,
            std,
            out=np.zeros_like(observed),
            where=std > 0,
        )
        p = (1.0 + self.tail) / (self.count + 1.0)
        return z, p, self.mean


def permutation_test(x, weights, gi_weights, local, permutations=999, seed=42):
    """Conditional permutation inference for global I, LISA and Gi*.

    The same random permutations of ``x`` are used for all three statistics
    so that their pseudo p-values are mutually consistent. Observed values
    are compared against their theoretical expectations (clipped at zero
    distance for the statistic magnitude).
    """
    if permutations < 0:
        raise ValueError("permutations must be non-negative")
    x = np.asarray(x, dtype=np.float64)
    n = x.size
    mean = float(x.mean())
    sd = math.sqrt(float(np.mean((x - mean) ** 2)))
    global_obs = global_morans_i(x, weights)["morans_i"]
    global_expected = -1.0 / (n - 1)
    global_stat = _RunningStat(1, np.array([global_expected]))
    lisa_stat = _RunningStat(n, local["lisa_expected"])
    gi_stat = _RunningStat(n, np.zeros(n, dtype=np.float64))
    rng = np.random.default_rng(seed)

    if permutations > 0:
        gi_var = (n * gi_weights.row_sumsq - gi_weights.row_sum**2) / (n - 1)
        gi_denom = sd * np.sqrt(np.maximum(gi_var, 0.0))
        for _ in range(permutations):
            xp = rng.permutation(x)
            zp = (xp - mean) / sd
            i_perm = float(np.dot(zp, weights.multiply(zp))) / weights.s0
            global_stat.update_against(np.array([i_perm]), np.array([global_obs]))
            lisa_perm = zp * weights.multiply(zp)
            lisa_stat.update_against(lisa_perm, local["lisa_i"])
            gi_perm = np.divide(
                gi_weights.multiply(xp) - mean * gi_weights.row_sum,
                gi_denom,
                out=np.zeros(n, dtype=np.float64),
                where=gi_denom > 0,
            )
            gi_stat.update_against(gi_perm, local["gi_z"])

    g_z, g_p, _ = global_stat.summarize(np.array([global_obs]))
    lisa_z, lisa_p, _ = lisa_stat.summarize(local["lisa_i"])
    gi_z, gi_p, _ = gi_stat.summarize(local["gi_z"])
    return {
        "global_z_perm": float(g_z[0]),
        "global_p_perm": float(g_p[0]),
        "lisa_z": lisa_z,
        "lisa_p": lisa_p,
        "gi_z": gi_z,
        "gi_p": gi_p,
        "permutations": permutations,
    }


def classify_clusters(z_score, lisa_i, lisa_p, alpha=0.05):
    """Anselin LISA cluster labels: HH, LL, HL, LH or NS."""
    labels = []
    for z, i_val, p_val in zip(z_score, lisa_i, lisa_p):
        if p_val > alpha:
            labels.append("NS")
        elif i_val > 0:
            labels.append("HH" if z > 0 else "LL")
        else:
            labels.append("HL" if z > 0 else "LH")
    return labels


def classify_hotspots(gi_z, gi_p, alpha=0.05):
    """Getis-Ord Gi* hotspot labels: Hot, Cold or NS."""
    return [
        "NS" if p > alpha else ("Hot" if z > 0 else "Cold") for z, p in zip(gi_z, gi_p)
    ]


# ---------------------------------------------------------------------------
# GRASS GIS integration
# ---------------------------------------------------------------------------


def _region_dict():
    text = gs.read_command("g.region", flags="g")
    return gs.parse_key_val(text, val_type=float, sep="=")


def _restore_region(region):
    gs.run_command(
        "g.region",
        n=region["n"],
        s=region["s"],
        e=region["e"],
        w=region["w"],
        nsres=region["nsres"],
        ewres=region["ewres"],
        quiet=True,
    )


def _read_attribute_values(vector, layer, column):
    """Return an ordered list of (cat, value) pairs for the numeric column."""
    data = gs.vector_db_select(vector, layer=layer, columns="cat,%s" % column)
    cols = [c.lower() for c in data["columns"]]
    cat_idx = cols.index("cat")
    val_idx = cols.index(column.lower())
    rows = []
    for row in data["values"].values():
        raw = row[val_idx]
        if raw is None or str(raw).strip() == "":
            continue
        val = float(raw)
        if not math.isfinite(val):
            gs.fatal(_("Non-finite value found in column <%s>") % column)
        rows.append((int(float(row[cat_idx])), val))
    if not rows:
        gs.fatal(_("No valid numeric values found in column <%s>") % column)
    return rows


def _build_rook_edges(vector, layer, cats, grid, tmp_name):
    """Build undirected rook adjacency pairs from a rasterized category map."""
    orig = _region_dict()
    try:
        gs.run_command("g.region", vector=vector, quiet=True)
        reg = _region_dict()
        span = max(reg["e"] - reg["w"], reg["n"] - reg["s"])
        res = span / float(grid)
        if res <= 0:
            gs.fatal(_("Invalid computational region extent"))
        gs.run_command(
            "g.region",
            n=reg["n"],
            s=reg["s"],
            e=reg["e"],
            w=reg["w"],
            res=res,
            quiet=True,
        )
        gs.run_command(
            "v.to.rast",
            input=vector,
            layer=layer,
            output=tmp_name,
            use="cat",
            quiet=True,
        )
        values = np.asarray(garray.array(mapname=tmp_name, null=0), dtype=np.int64)
        lookup = {cat: idx for idx, cat in enumerate(cats)}
        pairs = set()

        def add_pair(a, b):
            if a <= 0 or b <= 0 or a == b:
                return
            ia, ib = lookup.get(int(a)), lookup.get(int(b))
            if ia is not None and ib is not None:
                pairs.add((min(ia, ib), max(ia, ib)))

        if values.ndim == 2:
            right_a, right_b = values[:, :-1], values[:, 1:]
            mask = (right_a != right_b) & (right_a > 0) & (right_b > 0)
            for a, b in zip(right_a[mask], right_b[mask]):
                add_pair(a, b)
            down_a, down_b = values[:-1, :], values[1:, :]
            mask = (down_a != down_b) & (down_a > 0) & (down_b > 0)
            for a, b in zip(down_a[mask], down_b[mask]):
                add_pair(a, b)
        return sorted(pairs)
    finally:
        gs.run_command("g.remove", flags="f", type="raster", name=tmp_name, quiet=True)
        _restore_region(orig)


def _read_centroids(vector, layer):
    """Return {cat: (x, y)} from centroid ASCII primitives."""
    text = gs.read_command(
        "v.out.ascii",
        input=vector,
        format="standard",
        layer=layer,
        type="centroid",
    )
    lines = [line for line in text.splitlines() if line.strip()]
    centroids = {}
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("C "):
            parts = line.split()
            n_cats = int(parts[1])
            i += 1
            if i >= len(lines):
                break
            coords = lines[i].split()
            x, y = float(coords[0]), float(coords[1])
            for _ in range(n_cats):
                i += 1
                if i >= len(lines):
                    break
                fields = lines[i].split()
                cat = int(fields[1]) if len(fields) > 1 else int(fields[0])
                centroids[cat] = (x, y)
        i += 1
    return centroids


def _read_ogr_points(vector, layer, feature_type="point"):
    """Return {cat: (x, y)} from a temporary OGR point export."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "points.geojson")
        gs.run_command(
            "v.out.ogr",
            input=vector,
            layer=layer,
            type=feature_type,
            output=path,
            format="GeoJSON",
            quiet=True,
        )
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    points = {}
    for feat in data.get("features", []):
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        if "cat" in props and geom.get("type") == "Point":
            x, y = geom["coordinates"][:2]
            points[int(props["cat"])] = (float(x), float(y))
    return points


def _read_ogr_geometries(vector, layer, feature_type):
    """Return {cat: GeoJSON geometry} from a temporary OGR export."""
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "features.geojson")
        gs.run_command(
            "v.out.ogr",
            input=vector,
            layer=layer,
            type=feature_type,
            output=path,
            format="GeoJSON",
            quiet=True,
        )
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    geometries = {}
    for feat in data.get("features", []):
        props = feat.get("properties") or {}
        if "cat" in props:
            geometries[int(props["cat"])] = feat.get("geometry") or {}
    return geometries


def _point_in_ring(pt, ring):
    """Return True when pt lies inside a closed ring (ray casting)."""
    x, y = pt
    inside = False
    for (x0, y0), (x1, y1) in zip(ring, ring[1:]):
        if (y0 > y) != (y1 > y):
            xint = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
            if x < xint:
                inside = not inside
    return inside


def _point_in_geometry(pt, geom):
    """Return True when pt lies inside an outer ring and outside all holes."""
    if geom.get("type") == "Polygon":
        polygons = [geom.get("coordinates", [])]
    elif geom.get("type") == "MultiPolygon":
        polygons = geom.get("coordinates", [])
    else:
        return True
    for rings in polygons:
        if not rings:
            continue
        if _point_in_ring(pt, rings[0]) and not any(
            _point_in_ring(pt, hole) for hole in rings[1:]
        ):
            return True
    return False


def _read_geometric_centroids(vector, layer, tmp_name):
    """Return area-weighted geometric centroids via the v.centerpoint add-on."""
    if shutil.which("v.centerpoint") is None:
        gs.fatal(
            _(
                "centroid=geometric requires the v.centerpoint add-on; "
                "install it with g.extension extension=v.centerpoint"
            )
        )
    gs.run_command(
        "v.centerpoint",
        input=vector,
        layer=layer,
        type="area",
        acenter="mean",
        output=tmp_name,
        quiet=True,
    )
    try:
        points = _read_ogr_points(tmp_name, 1)
        geometries = _read_ogr_geometries(vector, layer, "area")
        fallback = [
            cat
            for cat, pt in points.items()
            if cat in geometries and not _point_in_geometry(pt, geometries[cat])
        ]
        if fallback:
            topo = _read_centroids(vector, layer)
            for cat in fallback:
                if cat in topo:
                    points[cat] = topo[cat]
            gs.warning(
                _(
                    "Geometric centroid falls outside the polygon for %d categories; "
                    "using GRASS topological centroid for these features"
                )
                % len(fallback)
            )
        return points
    finally:
        gs.run_command("g.remove", flags="f", type="vector", name=tmp_name, quiet=True)


def _read_representative_points(vector, layer, is_polygon, centroid_kind, tmp_name):
    """Return {cat: (x, y)} representative points for kNN distance weights."""
    if not is_polygon:
        return _read_ogr_points(vector, layer, "point")
    if centroid_kind == "topological":
        return _read_centroids(vector, layer)
    return _read_geometric_centroids(vector, layer, tmp_name)


def _build_knn_edges(coords, k):
    """Return directed (i, j) pairs linking each feature to its k nearest neighbours."""
    n = len(coords)
    pts = np.asarray(coords, dtype=np.float64)
    k = min(int(k), n - 1)
    if k < 1:
        gs.fatal(_("At least two features are required for k-nearest neighbours"))
    edges = []
    for i in range(n):
        diff = pts - pts[i]
        dist2 = np.einsum("ij,ij->i", diff, diff)
        dist2[i] = np.inf
        neighbours = np.argsort(dist2)[:k]
        for j in neighbours:
            edges.append((i, int(j)))
    return edges


def _sql_quote(value):
    return "'%s'" % str(value).replace("'", "''")


def _write_results(out, layer, cats, result_rows, result_specs):
    """Append result columns to the output vector map in SQL batches."""
    existing = [
        line.split("|")[0].strip().lower()
        for line in gs.read_command("v.info", flags="c", map=out).splitlines()
        if "|" in line
    ]
    to_add = [spec for spec in result_specs if spec[0].lower() not in existing]
    if to_add:
        gs.run_command(
            "v.db.addcolumn",
            map=out,
            layer=layer,
            columns=",".join("%s %s" % (name, sqltype) for name, sqltype in to_add),
            quiet=True,
        )
    conn = gs.vector_db(out, layer=layer)[layer]
    table, database, driver = conn["table"], conn["database"], conn["driver"]
    statements = []
    for cat, row in zip(cats, result_rows):
        assignments = [
            "%s=%s" % (name, _sql_quote(row[name])) for name, _ in result_specs
        ]
        statements.append(
            "UPDATE %s SET %s WHERE cat=%d;" % (table, ",".join(assignments), int(cat))
        )
    with tempfile.TemporaryDirectory() as td:
        for start in range(0, len(statements), 400):
            sql_file = os.path.join(td, "hotspot_update_%d.sql" % start)
            with open(sql_file, "w", encoding="utf-8") as fh:
                fh.write("\n".join(statements[start : start + 400]) + "\n")
            gs.run_command(
                "db.execute",
                input=sql_file,
                database=database,
                driver=driver,
                quiet=True,
            )


def main():
    if not GRASS_AVAILABLE:
        sys.stderr.write("This module must be run inside a GRASS GIS session.\n")
        sys.exit(1)

    options, flags = gs.parser()

    def opt(key):
        return options[key].strip()

    inp = opt("input")
    column = opt("column")
    out = opt("output")
    layer = int(opt("layer"))
    weight_kind = opt("weight")
    k = int(opt("k"))
    centroid_kind = opt("centroid")
    standardize = opt("standardize")
    grid = int(opt("grid"))
    permutations = int(opt("permutations"))
    alpha = float(opt("alpha"))
    seed = int(opt("seed"))
    stats_file = opt("stats")
    global_file = opt("global_csv")
    global_only = bool(flags["g"])

    if not global_only and not out:
        gs.fatal(_("Output vector map is required unless the -g flag is given"))
    if out and out == inp:
        gs.fatal(_("Output vector map must differ from the input vector map"))
    if layer not in gs.vector_db(inp, layer=layer):
        gs.fatal(
            _("Layer <%d> of <%s> has no connected attribute table") % (layer, inp)
        )
    info = gs.vector_info_topo(inp)
    if info.get("areas", 0) == 0 and info.get("points", 0) == 0:
        gs.fatal(_("Input vector map <%s> contains neither areas nor points") % inp)

    rows = _read_attribute_values(inp, layer, column)
    cats = [cat for cat, _ in rows]
    x = np.asarray([val for _, val in rows], dtype=np.float64)
    n = len(cats)
    if n < 3:
        gs.fatal(_("At least three features with valid attribute values are required"))

    pid = os.getpid()
    if weight_kind == "adjacency":
        if info.get("areas", 0) == 0:
            gs.fatal(_("weight=adjacency requires an input polygon vector map"))
        edges = _build_rook_edges(inp, layer, cats, grid, "v_hotspot_cat_%d" % pid)
        symmetric = True
        diagonal = False
    else:
        is_polygon = info.get("areas", 0) > 0
        points = _read_representative_points(
            inp, layer, is_polygon, centroid_kind, "v_hotspot_centroid_%d" % pid
        )
        coords = [points.get(cat, (np.nan, np.nan)) for cat in cats]
        if any(not (math.isfinite(c[0]) and math.isfinite(c[1])) for c in coords):
            gs.fatal(_("Missing representative point coordinates for some categories"))
        edges = _build_knn_edges(coords, k)
        symmetric = False
        diagonal = False

    if not edges:
        gs.fatal(_("No spatial neighbour relationships could be constructed"))
    weights = SpatialWeights(
        n, edges, standardize=standardize, symmetric=symmetric, diagonal=diagonal
    )
    gi_edges = edges + [(i, i) for i in range(n)]
    gi_weights = SpatialWeights(
        n, gi_edges, standardize=standardize, symmetric=symmetric, diagonal=True
    )
    gs.verbose(
        _("Weights: %s, %d non-zero links, %d features") % (weight_kind, weights.nnz, n)
    )

    global_res = global_morans_i(x, weights)
    if global_only:
        gs.message(
            _("Global Moran's I = %.6f (expected %.6f, z = %.3f, p = %.4g)")
            % (
                global_res["morans_i"],
                global_res["expected_i"],
                global_res["z_score"],
                global_res["p_value"],
            )
        )
        if global_file:
            _write_global_csv(
                global_file, weight_kind, standardize, n, global_res, 0, 0.0, 0.0
            )
        return

    local = local_statistics(x, weights, gi_weights)
    perm = permutation_test(
        x, weights, gi_weights, local, permutations=permutations, seed=seed
    )
    lisa_cl = classify_clusters(
        local["z_score"], local["lisa_i"], perm["lisa_p"], alpha
    )
    gi_cl = classify_hotspots(perm["gi_z"], perm["gi_p"], alpha)

    result_rows = []
    for i in range(n):
        result_rows.append(
            {
                "z_score": local["z_score"][i],
                "lag_z": local["lag_z"][i],
                "lisa_i": local["lisa_i"][i],
                "lisa_z": perm["lisa_z"][i],
                "lisa_p": perm["lisa_p"][i],
                "lisa_cl": lisa_cl[i],
                "gi_z": perm["gi_z"][i],
                "gi_p": perm["gi_p"][i],
                "gi_cl": gi_cl[i],
            }
        )
    result_specs = [
        ("z_score", "DOUBLE PRECISION"),
        ("lag_z", "DOUBLE PRECISION"),
        ("lisa_i", "DOUBLE PRECISION"),
        ("lisa_z", "DOUBLE PRECISION"),
        ("lisa_p", "DOUBLE PRECISION"),
        ("lisa_cl", "TEXT"),
        ("gi_z", "DOUBLE PRECISION"),
        ("gi_p", "DOUBLE PRECISION"),
        ("gi_cl", "TEXT"),
    ]

    gs.run_command("g.copy", vector="%s,%s" % (inp, out), quiet=True)
    _write_results(out, layer, cats, result_rows, result_specs)

    gs.message(
        _(
            "Global Moran's I = %.6f (expected %.6f, analytical z = %.3f, p = %.4g; "
            "permutation z = %.3f, p = %.4g)"
        )
        % (
            global_res["morans_i"],
            global_res["expected_i"],
            global_res["z_score"],
            global_res["p_value"],
            perm["global_z_perm"],
            perm["global_p_perm"],
        )
    )
    n_hot = gi_cl.count("Hot")
    n_cold = gi_cl.count("Cold")
    n_lisa = sum(1 for label in lisa_cl if label != "NS")
    gs.message(
        _("Hotspots: %d hot, %d cold; significant LISA clusters: %d")
        % (n_hot, n_cold, n_lisa)
    )

    if stats_file:
        with open(stats_file, "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "cat",
                    "value",
                    "z_score",
                    "spatial_lag_z",
                    "lisa_i",
                    "lisa_z",
                    "lisa_p",
                    "lisa_cl",
                    "gi_z",
                    "gi_p",
                    "gi_cl",
                ]
            )
            for cat, val, row in zip(cats, x, result_rows):
                writer.writerow(
                    [
                        cat,
                        "%.10g" % val,
                        "%.10g" % row["z_score"],
                        "%.10g" % row["lag_z"],
                        "%.10g" % row["lisa_i"],
                        "%.10g" % row["lisa_z"],
                        "%.10g" % row["lisa_p"],
                        row["lisa_cl"],
                        "%.10g" % row["gi_z"],
                        "%.10g" % row["gi_p"],
                        row["gi_cl"],
                    ]
                )
    if global_file:
        _write_global_csv(
            global_file,
            weight_kind,
            standardize,
            n,
            global_res,
            permutations,
            perm["global_z_perm"],
            perm["global_p_perm"],
        )


def _write_global_csv(
    path, weight_kind, standardize, n, global_res, permutations, z_perm, p_perm
):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "n",
                "weight",
                "standardize",
                "morans_i",
                "expected_i",
                "variance_analytical",
                "z_analytical",
                "p_analytical",
                "z_permutation",
                "p_permutation",
                "permutations",
            ]
        )
        writer.writerow(
            [
                n,
                weight_kind,
                standardize,
                "%.10g" % global_res["morans_i"],
                "%.10g" % global_res["expected_i"],
                "%.10g" % global_res["variance"],
                "%.10g" % global_res["z_score"],
                "%.10g" % global_res["p_value"],
                "%.10g" % z_perm,
                "%.10g" % p_perm,
                permutations,
            ]
        )


if __name__ == "__main__":
    main()
