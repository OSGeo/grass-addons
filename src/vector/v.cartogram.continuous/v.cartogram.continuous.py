#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
# MODULE:       v.cartogram.continuous
#
# AUTHOR(S):    曾祥帆 (Xiangfan Zeng)
#               School of Geography and Environmental Planning,
#               Gannan Normal University
#               Supervisor: 王德辉 (Dehui Wang)
#
# PURPOSE:      Generate a continuous (density-equalizing, contiguous)
#               cartogram from a polygon vector map using the diffusion
#               method of Gastner & Newman (2004).
#
# COPYRIGHT:    (C) 2026 by 曾祥帆 (Xiangfan Zeng)
#               This program is free software under the GNU General Public
#               License (>=v2). Read the file COPYING that comes with GRASS
#               for details.
#
# REFERENCES:   Gastner, M. T. & Newman, M. E. J. (2004). Diffusion-based
#               method for producing density-equalizing maps. PNAS 101(20),
#               7499-7504. https://doi.org/10.1073/pnas.0400280101
#
# %module
# % description: Generates a continuous (density-equalizing) cartogram from polygon areas.
# % keyword: vector
# % keyword: cartogram
# % keyword: continuous cartogram
# % keyword: density-equalizing map
# % keyword: thematic mapping
# %end
# %option
# % key: input
# % type: string
# % gisprompt: old,vector,vector
# % description: Name of input polygon vector map
# % required: yes
# %end
# %option
# % key: column
# % type: string
# % description: Numeric attribute column holding the target values (e.g. population)
# % required: yes
# %end
# %option
# % key: output
# % type: string
# % gisprompt: new,vector,vector
# % description: Name for output cartogram vector map
# % required: yes
# %end
# %option
# % key: layer
# % type: string
# % description: Layer number of the input vector map
# % answer: 1
# %end
# %option
# % key: grid
# % type: integer
# % description: Number of density grid cells along the longer side of the bounding box
# % answer: 256
# % options: 32-2048
# %end
# %option
# % key: blur
# % type: double
# % description: Gaussian pre-smoothing radius of the density field (in grid cells; 0 = none)
# % answer: 0.5
# % options: 0-50
# %end
# %option
# % key: density_floor
# % type: double
# % description: Minimum density as a fraction of the mean density
# % answer: 0.05
# % options: 0-1
# %end
# %option
# % key: tolerance
# % type: double
# % description: Stopping criterion: residual density variation (percent of mean)
# % answer: 0.5
# % options: 0.01-50
# %end
# %option
# % key: max_time
# % type: double
# % description: Maximum diffusion time in units of the slowest decay time
# % answer: 10.0
# % options: 1-50
# %end
# %option
# % key: steps
# % type: integer
# % description: Number of time steps used to integrate vertex trajectories
# % answer: 120
# % options: 10-2000
# %end
# %option
# % key: outside
# % type: string
# % description: Treatment of the area outside the input polygons
# % options: preserve,shrink
# % answer: preserve
# %end
# %option
# % key: stats
# % type: string
# % gisprompt: new,file,file
# % description: Optional CSV file for per-area accuracy statistics
# % required: no
# %end
# %flag
# % key: s
# % description: Skip area-error verification (faster for large datasets)
# %end

import csv
import gettext
import math
import os
import re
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


class DiffusionCartogram:
    """Gastner-Newman diffusion-based continuous cartogram.

    The map domain is the rectangle [xmin, xmax] x [ymin, ymax] with a
    regular grid of shape (ny, nx), where ``density[row, col]`` is the
    density at the centre of the corresponding cell and ``row = 0`` is the
    southernmost row (y increases with row index).

    Solving the heat equation with homogeneous Neumann boundary conditions
    and advecting every point along ``v = -grad(rho) / rho`` produces a
    smooth homeomorphism of the rectangle, so polygon contiguity and
    topology are preserved by construction.
    """

    def __init__(
        self,
        density,
        xmin,
        ymin,
        xmax,
        ymax,
        blur=1.0,
        blur_units="cells",
        tolerance=0.01,
        max_time=8.0,
        steps=120,
        floor=0.01,
    ):
        rho = np.asarray(density, dtype=np.float64)
        if rho.ndim != 2:
            raise ValueError("density must be a 2D array")
        ny, nx = rho.shape
        if nx < 2 or ny < 2:
            raise ValueError("density grid must be at least 2x2")
        if not (xmax > xmin and ymax > ymin):
            raise ValueError("invalid bounding box")
        if np.any(~np.isfinite(rho)) or np.any(rho < 0):
            raise ValueError("density must be finite and non-negative")

        self.ny, self.nx = ny, nx
        self.xmin, self.ymin = float(xmin), float(ymin)
        self.xmax, self.ymax = float(xmax), float(ymax)
        self.Lx = self.xmax - self.xmin
        self.Ly = self.ymax - self.ymin
        self.dx = self.Lx / nx
        self.dy = self.Ly / ny
        self.steps = int(steps)
        if self.steps < 1:
            raise ValueError("steps must be positive")

        mean_density = float(rho.mean())
        if mean_density <= 0:
            raise ValueError("density must contain positive values")
        self.mean_density = mean_density
        self.rho_floor = max(float(floor) * mean_density, 1e-12)
        rho = np.maximum(rho, self.rho_floor)

        # DCT-II with orthonormal scaling is the eigenbasis of the Neumann
        # Laplacian on a rectangle: rho_hat(k, t) = rho_hat(k, 0) * exp(-k^2 t)
        kx = np.pi * np.arange(nx, dtype=np.float64) / self.Lx
        ky = np.pi * np.arange(ny, dtype=np.float64) / self.Ly
        self.kx = kx
        self.ky = ky
        self.k2 = ky[:, None] ** 2 + kx[None, :] ** 2

        # Optional Gaussian pre-smoothing in the same spectral basis
        if blur and blur > 0:
            if blur_units == "cells":
                sigma = float(blur) * 0.5 * (self.dx + self.dy)
            else:
                sigma = float(blur)
            smooth = np.exp(-0.5 * self.k2 * sigma**2)
        else:
            smooth = 1.0
        # DCT coefficients can legitimately be negative; do not clip them.
        self.C0 = dct2(rho) * smooth

        self.tau = (max(self.Lx, self.Ly) / np.pi) ** 2
        self.tolerance = float(tolerance)
        self.max_time = float(max_time) * self.tau
        self.total_time = self._find_stopping_time()
        self.final_cv = self._density_cv(self.total_time)

    def _density_at(self, t):
        return idct2(self.C0 * np.exp(-self.k2 * t))

    def _density_cv(self, t):
        rho = self._density_at(t)
        return float(rho.std() / rho.mean()) if rho.mean() > 0 else 0.0

    def _find_stopping_time(self):
        """Find the smallest time at which density variation is below tolerance.

        ``tolerance`` is expressed as a percentage of the mean density
        (e.g. 1.0 means a residual variation of 1%).
        """
        target = self.tolerance / 100.0
        times = np.geomspace(1e-6 * self.tau, self.max_time, 60)
        prev_t = 0.0
        for t in times:
            if self._density_cv(t) <= target:
                lo, hi = prev_t, t
                for _ in range(25):
                    mid = 0.5 * (lo + hi)
                    if self._density_cv(mid) <= target:
                        hi = mid
                    else:
                        lo = mid
                return hi
            prev_t = t
        return self.max_time

    def velocity_at(self, t):
        """Return the (vx, vy) velocity grids at diffusion time t."""
        rho = np.maximum(self._density_at(t), self.rho_floor)
        gx = np.empty_like(rho)
        gy = np.empty_like(rho)
        gx[:, 1:-1] = (rho[:, 2:] - rho[:, :-2]) / (2.0 * self.dx)
        gx[:, 0] = (rho[:, 1] - rho[:, 0]) / self.dx
        gx[:, -1] = (rho[:, -1] - rho[:, -2]) / self.dx
        gy[1:-1, :] = (rho[2:, :] - rho[:-2, :]) / (2.0 * self.dy)
        gy[0, :] = (rho[1, :] - rho[0, :]) / self.dy
        gy[-1, :] = (rho[-1, :] - rho[-2, :]) / self.dy
        return -gx / rho, -gy / rho

    def _sample(self, field, x, y):
        """Bilinearly sample a cell-centred grid at coordinates (x, y)."""
        fx = (x - self.xmin) / self.dx - 0.5
        fy = (y - self.ymin) / self.dy - 0.5
        fx = np.clip(fx, 0.0, self.nx - 1.0)
        fy = np.clip(fy, 0.0, self.ny - 1.0)
        i0 = np.floor(fx).astype(np.intp)
        j0 = np.floor(fy).astype(np.intp)
        i1 = np.minimum(i0 + 1, self.nx - 1)
        j1 = np.minimum(j0 + 1, self.ny - 1)
        tx, ty = fx - i0, fy - j0
        return (
            (1.0 - tx) * (1.0 - ty) * field[j0, i0]
            + tx * (1.0 - ty) * field[j0, i1]
            + (1.0 - tx) * ty * field[j1, i0]
            + tx * ty * field[j1, i1]
        )

    def transform(self, points):
        """Map input (x, y) coordinates to cartogram coordinates.

        Trajectories are integrated with an adaptive Heun scheme whose step
        size obeys a CFL condition based on the maximum velocity, so that
        sharp initial density gradients cannot cause integration instability.
        """
        pts = np.asarray(points, dtype=np.float64)
        if pts.size == 0:
            return pts.copy()
        single = pts.ndim == 1
        pts = pts.reshape(-1, 2)
        origin = np.array([self.xmin, self.ymin])
        q = pts - origin

        dt_max = self.total_time / self.steps
        max_disp = 0.8 * min(self.dx, self.dy)
        t = 0.0
        vx0, vy0 = self.velocity_at(0.0)
        iteration = 0
        while t < self.total_time and iteration < 20000:
            iteration += 1
            speed = float(np.hypot(vx0, vy0).max())
            dt = min(dt_max, max_disp / max(speed, 1e-12), self.total_time - t)
            if dt <= 0:
                break
            vx1, vy1 = self.velocity_at(t + dt)
            # _sample expects absolute coordinates
            abs_q = q + origin
            u0 = self._sample(vx0, abs_q[:, 0], abs_q[:, 1])
            v0 = self._sample(vy0, abs_q[:, 0], abs_q[:, 1])
            pred = q + dt * np.column_stack((u0, v0))
            abs_pred = pred + origin
            u1 = self._sample(vx1, abs_pred[:, 0], abs_pred[:, 1])
            v1 = self._sample(vy1, abs_pred[:, 0], abs_pred[:, 1])
            q = q + 0.5 * dt * np.column_stack((u0 + u1, v0 + v1))
            q[:, 0] = np.clip(q[:, 0], 0.0, self.Lx)
            q[:, 1] = np.clip(q[:, 1], 0.0, self.Ly)
            t += dt
            vx0, vy0 = vx1, vy1

        out = q + origin
        return out[0] if single else out


def _dct1d(a, axis=-1):
    """Orthonormal 1D DCT-II computed via FFT (no SciPy dependency)."""
    x = np.moveaxis(np.asarray(a, dtype=np.float64), axis, -1)
    n = x.shape[-1]
    even = np.concatenate((x, x[..., ::-1]), axis=-1)  # length 2n
    y = np.fft.fft(even, axis=-1)[..., :n]
    k = np.arange(n)
    raw = 0.5 * np.exp(-1j * np.pi * k / (2.0 * n)) * y
    scale = np.full(n, np.sqrt(2.0 / n))
    scale[0] = 1.0 / np.sqrt(n)
    out = np.real(raw) * scale
    return np.moveaxis(out, -1, axis)


def _idct1d(a, axis=-1):
    """Orthonormal 1D DCT-III (inverse DCT-II) computed via FFT."""
    c = np.moveaxis(np.asarray(a, dtype=np.float64), axis, -1)
    n = c.shape[-1]
    scale = np.full(n, np.sqrt(2.0 / n))
    scale[0] = 1.0 / np.sqrt(n)
    v = c * scale
    m = 4 * n
    pad = np.zeros(c.shape[:-1] + (m,), dtype=np.float64)
    pad[..., :n] = v
    z = np.fft.ifft(pad, axis=-1) * m
    out = np.real(z[..., 1 : 2 * n : 2])
    return np.moveaxis(out, -1, axis)


def dct2(a):
    """Orthonormal 2D DCT-II (Neumann eigenbasis)."""
    return _dct1d(_dct1d(a, axis=0), axis=1)


def idct2(a):
    """Orthonormal 2D inverse DCT-II."""
    return _idct1d(_idct1d(a, axis=0), axis=1)


# ---------------------------------------------------------------------------
# GRASS ASCII vector format helpers
# ---------------------------------------------------------------------------

PRIMITIVE_CODES = frozenset(("P", "L", "B", "C", "F", "K", "A"))
HEADER_ONLY = re.compile(
    r"^(ORGANIZATION|DIGIT DATE|DIGIT NAME|MAP NAME|"
    r"MAP DATE|MAP SCALE|OTHER INFO|ZONE|WEST EDGE|"
    r"EAST EDGE|SOUTH EDGE|NORTH EDGE|MAP THRESH)\s*:"
)


def warp_grass_ascii(text, transform):
    """Transform all vertex coordinates in a GRASS standard ASCII vector.

    Returns (warped_text, minx, miny, maxx, maxy). Categories, layer numbers,
    and all header lines other than the bounding box are preserved verbatim.
    """
    lines = text.splitlines()
    out = []
    i = 0
    in_body = False
    coords = []
    # Each entry: (index of first placeholder line in out, n_coords, indent,
    #              list of trailing fields for each coordinate line)
    blocks = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not in_body:
            if stripped == "VERTI:":
                in_body = True
            out.append(line)
            i += 1
            continue

        if not stripped:
            out.append(line)
            i += 1
            continue

        code = stripped.split()[0]
        if code in PRIMITIVE_CODES:
            parts = stripped.split()
            n_coords = int(parts[1])
            n_cats = int(parts[2]) if len(parts) > 2 else 0
            out.append(line)
            i += 1
            indent = line[: len(line) - len(line.lstrip())]
            start = len(out)
            extra_fields = []
            for _ in range(n_coords):
                if i >= len(lines):
                    raise ValueError("unexpected end of GRASS ASCII vector")
                fields = lines[i].split()
                coords.append((float(fields[0]), float(fields[1])))
                extra_fields.append(fields[2:])
                out.append("")
                i += 1
            blocks.append((start, n_coords, indent, extra_fields))
            for _ in range(n_cats):
                if i < len(lines):
                    out.append(lines[i])
                    i += 1
        else:
            out.append(line)
            i += 1

    if not coords:
        raise ValueError("no coordinates found in GRASS ASCII vector")

    # Integrate all trajectories in one pass instead of once per feature;
    # real-world maps contain thousands of boundaries and centroids.
    warped = transform(np.asarray(coords, dtype=np.float64))
    minx = miny = float("inf")
    maxx = maxy = float("-inf")
    pos = 0
    for start, n_coords, indent, extra_fields in blocks:
        for k in range(n_coords):
            nx, ny = warped[pos]
            pos += 1
            minx, maxx = min(minx, nx), max(maxx, nx)
            miny, maxy = min(miny, ny), max(maxy, ny)
            extra = (" " + " ".join(extra_fields[k])) if extra_fields[k] else ""
            out[start + k] = f"{indent}{nx:.10f} {ny:.10f}{extra}"

    # Update bounding-box header lines if present
    new_bounds = {
        "WEST EDGE": minx,
        "EAST EDGE": maxx,
        "SOUTH EDGE": miny,
        "NORTH EDGE": maxy,
    }
    for idx, line in enumerate(out):
        m = HEADER_ONLY.match(line.strip())
        if m and m.group(1) in new_bounds:
            key = m.group(1)
            out[idx] = f"{key}:     {new_bounds[key]:.10f}"
        if line.strip() == "VERTI:":
            break

    return "\n".join(out) + "\n", minx, miny, maxx, maxy


# ---------------------------------------------------------------------------
# GRASS module
# ---------------------------------------------------------------------------


def _get_region_dict():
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
    """Return {cat: float(value)} for the given numeric column."""
    data = gs.vector_db_select(vector, layer=layer, columns="cat,%s" % column)
    cols = [c.lower() for c in data["columns"]]
    cat_idx = cols.index("cat")
    val_idx = cols.index(column.lower())
    values = {}
    for row in data["values"].values():
        cat = int(float(row[cat_idx]))
        raw = row[val_idx]
        if raw is None or str(raw).strip() == "":
            continue
        val = float(raw)
        if val < 0:
            gs.fatal(
                _("Negative values are not allowed in column <%s> (cat %d)")
                % (column, cat)
            )
        values[cat] = values.get(cat, 0.0) + val
    if not values:
        gs.fatal(_("No valid numeric values found in column <%s>") % column)
    return values


def _parse_v_report(vector, layer):
    """Return {cat: area_in_map_units} from v.report option=area."""
    text = gs.read_command("v.report", map=vector, option="area", layer=layer)
    lines = text.splitlines()
    if not lines:
        return {}
    header = [c.strip().lower() for c in lines[0].split("|")]
    # v.report appends a computed "area" column; the input table may already
    # contain an unrelated "AREA" attribute, so always take the last match.
    area_idx = (
        len(header) - 1 - header[::-1].index("area")
        if "area" in header
        else len(header) - 1
    )
    areas = {}
    for line in lines[1:]:
        parts = line.strip().split("|")
        if len(parts) <= area_idx:
            continue
        try:
            cat = int(float(parts[0]))
            area = float(parts[area_idx])
        except ValueError:
            continue
        areas[cat] = areas.get(cat, 0.0) + area
    return areas


def _make_unique_table_name(base):
    name = base.replace("-", "_")[:60]
    tables = gs.read_command("db.tables", flags="p").splitlines()
    if name not in tables:
        return name
    for idx in range(1, 1000):
        candidate = "%s_%d" % (name[:55], idx)
        if candidate not in tables:
            return candidate
    gs.fatal(_("Unable to find an unused attribute table name"))


def main():
    if not GRASS_AVAILABLE:
        sys.stderr.write("This module must be run inside a GRASS GIS session.\n")
        sys.exit(1)

    options, flags = gs.parser()
    inp = options["input"]
    column = options["column"]
    out = options["output"]
    layer = int(options["layer"])
    grid = int(options["grid"])
    blur = float(options["blur"])
    floor = float(options["density_floor"])
    tolerance = float(options["tolerance"])
    max_time = float(options["max_time"])
    steps = int(options["steps"])
    outside = options["outside"]
    stats_file = options["stats"]

    # Validate input
    info = gs.vector_info_topo(inp)
    if info.get("areas", 0) == 0:
        gs.fatal(_("Input vector map <%s> must contain areas (polygons)") % inp)
    db_info = gs.vector_db(inp, layer=int(layer))
    if int(layer) not in db_info:
        gs.fatal(
            _("Layer <%s> of <%s> has no connected attribute table") % (layer, inp)
        )
    conn = db_info[int(layer)]

    values = _read_attribute_values(inp, layer, column)
    gs.verbose(_("Read %d attribute values from column <%s>") % (len(values), column))

    # Set up a square-cell region covering the input vector map
    orig_region = _get_region_dict()
    pid = os.getpid()
    tmp_cat = "v_cartogram_cat_%d" % pid
    try:
        gs.run_command("g.region", vector=inp, quiet=True)
        reg = _get_region_dict()
        width = reg["e"] - reg["w"]
        height = reg["n"] - reg["s"]
        if width <= 0 or height <= 0:
            gs.fatal(_("Input vector map has an empty bounding box"))
        res = max(width, height) / float(grid)
        gs.run_command(
            "g.region",
            n=reg["n"],
            s=reg["s"],
            e=reg["e"],
            w=reg["w"],
            res=res,
            flags="a",
            quiet=True,
        )
        reg = _get_region_dict()

        gs.run_command(
            "v.to.rast",
            input=inp,
            layer=layer,
            type="area",
            use="cat",
            output=tmp_cat,
            quiet=True,
        )
        cat_array = np.asarray(garray.array(mapname=tmp_cat, null=0), dtype=np.int64)
        ny, nx = cat_array.shape
        cell_area = reg["nsres"] * reg["ewres"]
        if cell_area <= 0:
            gs.fatal(_("Invalid computational region resolution"))

        # Build initial density rho_0 = value / original_area for each region
        rho = np.zeros((ny, nx), dtype=np.float64)
        land_mask = np.zeros((ny, nx), dtype=bool)
        land_cell_count = 0
        total_value = sum(values.values())
        for cat, val in values.items():
            mask = cat_array == cat
            count = int(mask.sum())
            if count == 0:
                continue
            rho[mask] = val / (count * cell_area)
            land_mask |= mask
            land_cell_count += count
        if land_cell_count == 0:
            gs.fatal(_("Input polygons do not overlap the computational region"))
        mean_land = total_value / (land_cell_count * cell_area)
        if mean_land <= 0:
            gs.fatal(_("Sum of values in column <%s> must be positive") % column)

        if outside == "preserve":
            rho[~land_mask] = mean_land
        else:
            rho[~land_mask] = floor * mean_land
        rho = np.maximum(rho, floor * mean_land)

        # Internal orientation: row 0 = south (y increases with row index)
        rho = np.flipud(rho)

        cart = DiffusionCartogram(
            rho,
            reg["w"],
            reg["s"],
            reg["e"],
            reg["n"],
            blur=blur,
            blur_units="cells",
            tolerance=tolerance,
            max_time=max_time,
            steps=steps,
            floor=floor,
        )
        gs.verbose(
            _("Diffusion time %.4g (remaining density variation %.3f%%)")
            % (cart.total_time, cart.final_cv * 100.0)
        )
        transform = cart.transform

        # Warp the vector geometry through the same continuous deformation
        with tempfile.TemporaryDirectory(prefix="grass_cartogram_") as tmpdir:
            ascii_in = os.path.join(tmpdir, "input.ascii")
            ascii_out = os.path.join(tmpdir, "warped.ascii")
            # layer=-1 exports boundaries without categories as well;
            # otherwise v.in.ascii cannot rebuild area topology.
            gs.run_command(
                "v.out.ascii",
                input=inp,
                layer=-1,
                format="standard",
                precision=16,
                output=ascii_in,
                quiet=True,
            )
            with open(ascii_in, "r", encoding="utf-8") as fh:
                text = fh.read()
            warped_text = warp_grass_ascii(text, transform)[0]
            with open(ascii_out, "w", encoding="utf-8") as fh:
                fh.write(warped_text)
            gs.run_command(
                "v.in.ascii",
                input=ascii_out,
                format="standard",
                output=out,
                quiet=True,
                overwrite=True,
            )

        # Reconnect a copy of the original attribute table
        dst_table = _make_unique_table_name("%s_attr" % out)
        default_db = gs.parse_command("db.connect", flags="g")
        gs.run_command(
            "db.copy",
            from_table=conn["table"],
            to_table=dst_table,
            from_database=conn["database"],
            from_driver=conn["driver"],
            to_database=default_db["database"],
            to_driver=default_db["driver"],
            quiet=True,
        )
        gs.run_command("v.db.connect", flags="d", map=out, layer=layer, quiet=True)
        gs.run_command(
            "v.db.connect",
            map=out,
            layer=layer,
            table=dst_table,
            key=conn["key"],
            database=default_db["database"],
            driver=default_db["driver"],
            quiet=True,
        )

        # Accuracy report
        if not flags["s"]:
            areas = _parse_v_report(out, layer)
            total_area = sum(areas.values())
            rows = []
            for cat, val in sorted(values.items()):
                a = areas.get(cat, 0.0)
                target_share = val / total_value
                actual_share = a / total_area if total_area > 0 else 0.0
                rel_err = (
                    (actual_share - target_share) / target_share * 100.0
                    if target_share > 0
                    else 0.0
                )
                rows.append(
                    (cat, val, a, target_share * 100.0, actual_share * 100.0, rel_err)
                )
            mean_abs_err = sum(abs(r[5]) for r in rows) / len(rows)
            max_abs_err = max(abs(r[5]) for r in rows)
            gs.message(
                _("Cartogram created: <%s> (mean area error %.2f%%, max %.2f%%)")
                % (out, mean_abs_err, max_abs_err)
            )
            if stats_file:
                with open(stats_file, "w", newline="", encoding="utf-8") as fh:
                    writer = csv.writer(fh)
                    writer.writerow(
                        [
                            "cat",
                            "target_value",
                            "cartogram_area",
                            "target_share_pct",
                            "actual_share_pct",
                            "relative_error_pct",
                        ]
                    )
                    for row in rows:
                        writer.writerow(
                            ["%.10g" % v if isinstance(v, float) else v for v in row]
                        )
        else:
            gs.message(_("Cartogram created: <%s>") % out)

    finally:
        gs.run_command("g.remove", flags="f", type="raster", name=tmp_cat, quiet=True)
        _restore_region(orig_region)


if __name__ == "__main__":
    main()
