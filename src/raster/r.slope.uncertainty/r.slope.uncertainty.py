#!/usr/bin/env python3
#
# MODULE:       r.slope.uncertainty
# AUTHOR(S):    r.slope.uncertainty contributors
# PURPOSE:      Generate per-cell slope uncertainty maps from DEM vertical error
#               using Monte Carlo simulation.
# COPYRIGHT:    (C) 2026 r.slope.uncertainty contributors
#
# Licensed under the GNU General Public License (>=v2).
# See the LICENSE file for details.
#
# %module
# % description: Generates per-cell slope uncertainty maps from DEM vertical error using Monte Carlo simulation.
# % keyword: raster
# % keyword: terrain
# % keyword: slope
# % keyword: uncertainty
# % keyword: Monte Carlo
# %end
# %option G_OPT_R_INPUT
# % key: elevation
# % description: Name of the input elevation raster map
# %end
# %option
# % key: sigma_z
# % type: double
# % description: Standard deviation of DEM vertical error (in elevation units)
# % required: yes
# % options: 0.0-
# %end
# %option
# % key: iterations
# % type: integer
# % description: Number of Monte Carlo realizations
# % required: no
# % options: 2-10000
# % answer: 100
# %end
# %option
# % key: seed
# % type: integer
# % description: Random seed for reproducible simulations (random if not given)
# % required: no
# %end
# %option
# % key: prefix
# % type: string
# % description: Prefix for output maps (<prefix>_mean, <prefix>_std) and report (<prefix>_report.json)
# % required: no
# % answer: unc
# %end
# %option
# % key: zscale
# % type: double
# % description: Multiplicative factor converting elevation units to horizontal units (passed to r.slope.aspect)
# % required: no
# % options: 0.0-
# % answer: 1.0
# %end

import json
import math
import os
import secrets
import sys
from datetime import datetime, timezone

import numpy as np

import grass.script as gs


MODULE_VERSION = "1.0.0"

ANGULAR_UNITS = {
    "degree",
    "degrees",
    "deg",
    "radian",
    "radians",
    "rad",
    "grad",
    "grads",
}


def proj_shell_info():
    """Return shell-style g.proj info across GRASS 8.x.

    GRASS 8.5 deprecated the -g flag in favor of -p format=shell; earlier
    versions do not know the format option, so fall back to -g there.
    """
    try:
        return gs.parse_command("g.proj", flags="p", format="shell")
    except gs.CalledModuleError:
        return gs.parse_command("g.proj", flags="g")


def check_projected_crs():
    """Refuse geographic (lat/lon) and unprojected XY locations."""
    info = proj_shell_info()
    proj = str(info.get("proj", "")).strip().lower()
    unit = str(info.get("unit", info.get("units", ""))).strip().lower()
    units = str(info.get("units", "")).strip().lower()

    if proj in ("", "ll", "xy") or unit in ANGULAR_UNITS or units in ANGULAR_UNITS:
        gs.fatal(
            "A projected coordinate system with linear units is required. "
            "Slope computed from geographic (lat/lon) or unprojected XY data "
            "has no physical meaning. Current PROJ info: {}".format(info)
        )

    return {
        "name": info.get("name", ""),
        "proj": info.get("proj", ""),
        "srid": info.get("srid", ""),
        "unit": info.get("unit", ""),
        "units": info.get("units", ""),
        "meters": info.get("meters", ""),
    }


def read_dcell_raster(name):
    """Read a raster map into a float64 array; GRASS NULL becomes NaN."""
    with RasterRow(name, mode="r") as rast:
        rows, cols = rast.info.rows, rast.info.cols
        array = np.empty((rows, cols), dtype=np.float64)
        buf = Buffer((cols,), mtype="DCELL")
        for row in range(rows):
            array[row] = np.asarray(rast.get_row(row, buf), dtype=np.float64)
    return array


def write_dcell_raster(name, array):
    """Write a float64 array to a DCELL raster; NaN becomes GRASS NULL."""
    rows, cols = array.shape
    with RasterRow(name, mode="w", mtype="DCELL", overwrite=True) as rast:
        buf = Buffer((cols,), mtype="DCELL")
        for row in range(rows):
            buf[:] = array[row]
            rast.put_row(buf)


def compute_slope(elevation, slope, zscale):
    """Call r.slope.aspect with DCELL degrees output and stable region semantics.

    Slope is estimated with Horn's 3x3 weighted finite-difference formula
    (Horn, 1981; Proceedings of the IEEE 69(1):14-47,
    doi:10.1109/PROC.1981.11918), as implemented in r.slope.aspect.
    """
    gs.run_command(
        "r.slope.aspect",
        elevation=elevation,
        slope=slope,
        format="degrees",
        precision="DCELL",
        zscale=zscale,
        flags="a",
        overwrite=True,
        quiet=True,
    )


def region_info():
    """Return the current computational region as typed values."""
    raw = gs.parse_command("g.region", flags="g")

    def pick(*keys):
        for key in keys:
            if key in raw:
                return raw[key]
        raise KeyError("Missing region key, tried {}".format(keys))

    return {
        "north": float(pick("north", "n")),
        "south": float(pick("south", "s")),
        "east": float(pick("east", "e")),
        "west": float(pick("west", "w")),
        "nsres": float(pick("nsres")),
        "ewres": float(pick("ewres")),
        "rows": int(pick("rows")),
        "cols": int(pick("cols")),
    }


def safe_summary(array):
    """Summary statistics ignoring NaN; returns None if no valid cells."""
    valid = array[~np.isnan(array)]
    if valid.size == 0:
        return None
    return {
        "min": float(np.min(valid)),
        "mean": float(np.mean(valid)),
        "max": float(np.max(valid)),
    }


def main():
    # pygrass is imported lazily after the computational region is aligned;
    # bind to module globals so helper functions can use it.
    global RasterRow, Buffer

    options, flags = gs.parser()

    elevation = options["elevation"].strip()
    sigma_z = float(options["sigma_z"])
    iterations = int(options["iterations"])
    seed_opt = options["seed"].strip()
    prefix = options["prefix"].strip()
    zscale = float(options["zscale"])

    # ------------------------- validation ----------------------------------
    if not elevation:
        gs.fatal("No input elevation map specified.")
    elev_info = gs.find_file(elevation, element="cell")
    if not elev_info["file"]:
        gs.fatal("Input elevation raster map <{}> not found.".format(elevation))
    elev_ref = "{}@{}".format(elev_info["name"], elev_info["mapset"])

    if not math.isfinite(sigma_z) or sigma_z < 0.0:
        gs.fatal("sigma_z must be a finite number >= 0.")
    if iterations < 2:
        gs.fatal("iterations must be at least 2 (sample standard deviation).")
    if not math.isfinite(zscale) or zscale <= 0.0:
        gs.fatal("zscale must be a finite number > 0.")

    if seed_opt:
        seed = int(seed_opt)
        if seed < 0:
            gs.fatal("seed must be a non-negative integer.")
        seed_generated = False
    else:
        seed = secrets.randbits(63)
        seed_generated = True

    if (
        not prefix
        or not gs.legal_name(prefix)
        or prefix.upper() == "NULL"
        or prefix[0] == "."
        or os.sep in prefix
        or (os.altsep and os.altsep in prefix)
    ):
        gs.fatal("Invalid prefix <{}> for GRASS raster map names.".format(prefix))

    out_mean = "{}_mean".format(prefix)
    out_std = "{}_std".format(prefix)
    report_path = os.path.abspath("{}_report.json".format(prefix))

    overwrite = os.environ.get("GRASS_OVERWRITE", "0") == "1"
    if not overwrite:
        for out_name in (out_mean, out_std):
            if gs.find_file(out_name, element="cell")["file"]:
                gs.fatal(
                    "Output raster map <{}> already exists. "
                    "Use --overwrite to replace it.".format(out_name)
                )

    crs = check_projected_crs()
    mask_info = gs.find_file("MASK", element="cell")
    mask_active = bool(mask_info["file"])
    if mask_active:
        gs.warning(
            "Active raster MASK detected. r.slope.aspect ignores MASK, so this "
            "module applies it to the elevation map before perturbation."
        )
    if seed_generated:
        gs.message(
            "No seed given; using generated seed {} (recorded in report).".format(seed)
        )

    rng = np.random.default_rng(seed)
    temp_maps = []

    # ------------------------- temp region ---------------------------------
    # Save the user's WIND, align the real WIND to the DEM, and restore in
    # finally. pygrass initializes the C library window from WIND at import
    # time (WIND_OVERRIDE is not honored by pygrass in GRASS 8.4), so pygrass
    # is imported only after the aligned region is in place.
    saved_region = gs.tempname(8)
    gs.run_command("g.region", flags="u", save=saved_region, overwrite=True)
    try:
        # Align exactly to the input DEM to avoid resampling and index mismatch.
        gs.run_command("g.region", raster=elev_ref)
        from grass.pygrass.raster import RasterRow
        from grass.pygrass.raster.buffer import Buffer

        reg = region_info()
        gs.verbose(
            "Computational region aligned to DEM: {} rows x {} cols".format(
                reg["rows"], reg["cols"]
            )
        )

        tmp_dem = gs.tempname(8)
        tmp_pert = gs.tempname(8)
        tmp_slope = gs.tempname(8)
        temp_maps.extend([tmp_dem, tmp_pert, tmp_slope])

        try:
            # double() casts any CELL/FCELL/DCELL DEM to DCELL and r.mapcalc
            # applies the active MASK when reading the elevation map.
            gs.mapcalc("{} = double({})".format(tmp_dem, elev_ref), overwrite=True)
            dem = read_dcell_raster(tmp_dem)
            gs.verbose("Base DEM read: {} rows x {} cols".format(*dem.shape))
            valid = ~np.isnan(dem)
            n_valid = int(np.count_nonzero(valid))
            if n_valid == 0:
                gs.fatal(
                    "No valid (non-NULL) elevation cells in the computational region."
                )
            if not np.isfinite(dem[valid]).all():
                gs.fatal("Input elevation contains non-finite values (inf).")

            rows, cols = dem.shape
            mean = np.zeros((rows, cols), dtype=np.float64)
            m2 = np.zeros((rows, cols), dtype=np.float64)
            buf = Buffer((cols,), mtype="DCELL")

            for it in range(1, iterations + 1):
                # Perturb only valid DEM cells; NULL cells stay NULL (NaN).
                # Independent zero-mean Gaussian error realizations follow the
                # Monte Carlo error-propagation scheme of Raaflaub and Collins
                # (2006; Environmental Modelling & Software 21(5):710-732).
                with RasterRow(
                    tmp_pert, mode="w", mtype="DCELL", overwrite=True
                ) as rast:
                    for r in range(rows):
                        noise = rng.normal(0.0, sigma_z, size=cols)
                        buf[:] = np.where(valid[r], dem[r] + noise, np.nan)
                        rast.put_row(buf)

                gs.verbose(
                    "Iteration {}: computing slope from <{}>".format(it, tmp_pert)
                )
                compute_slope(tmp_pert, tmp_slope, zscale)
                gs.verbose("Iteration {}: reading slope <{}>".format(it, tmp_slope))
                slope = read_dcell_raster(tmp_slope)

                # Welford (1962; Technometrics 4(3):419-420) online update of
                # the sample mean and M2, preserving NULL wherever slope is
                # NULL.
                good = ~np.isnan(slope)
                delta = slope - mean
                mean_new = mean + np.where(good, delta / it, 0.0)
                delta2 = slope - mean_new
                m2_new = m2 + np.where(good, delta * delta2, 0.0)
                mean = np.where(good, mean_new, np.nan)
                m2 = np.where(good, m2_new, np.nan)

                gs.percent(it, iterations, 1)

            unc_std = np.sqrt(m2 / (iterations - 1))

            write_dcell_raster(out_mean, mean)
            write_dcell_raster(out_std, unc_std)

            report = {
                "module": "r.slope.uncertainty",
                "module_version": MODULE_VERSION,
                "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "grass_version": gs.version()["version"],
                "inputs": {
                    "elevation": elev_ref,
                    "sigma_z": sigma_z,
                    "iterations": iterations,
                    "seed": seed,
                    "seed_generated": seed_generated,
                    "zscale": zscale,
                    "prefix": prefix,
                },
                "assumptions": {
                    "error_model": "independent zero-mean Gaussian per cell",
                    # No spatial correlation of the error. Real DEM errors are
                    # usually spatially correlated (Hunter and Goodchild, 1997;
                    # Oksanen and Sarjakoski, 2005), so the results are not a
                    # worst-case scenario and may under- or overestimate the
                    # true slope uncertainty.
                    "error_spatial_correlation": "none",
                    "sigma_spatially_constant": True,
                    "slope_algorithm": (
                        "r.slope.aspect (Horn 3x3, format=degrees, "
                        "precision=DCELL, flags=a)"
                    ),
                    "std_ddof": 1,
                    "rng": "numpy.random.default_rng (PCG64)",
                    "disclaimer": (
                        "Sensitivity analysis under the stated error assumption; "
                        "not a DEM accuracy assessment."
                    ),
                },
                "crs": crs,
                "region": reg,
                "mask_active": mask_active,
                "outputs": {
                    "mean": out_mean,
                    "std": out_std,
                    "report": report_path,
                },
                "summary": {
                    "valid_cells": n_valid,
                    "mean_of_slope_mean_deg": safe_summary(mean),
                    "unc_std_deg": safe_summary(unc_std),
                },
            }
            with open(report_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(report, fh, indent=2, ensure_ascii=False)
                fh.write("\n")

            gs.message(
                "Done. Outputs: <{}>, <{}>, {}".format(out_mean, out_std, report_path)
            )
        finally:
            existing = [
                name for name in temp_maps if gs.find_file(name, element="cell")["file"]
            ]
            if existing:
                try:
                    gs.run_command(
                        "g.remove",
                        flags="f",
                        type="raster",
                        name=",".join(existing),
                        quiet=True,
                    )
                except gs.CalledModuleError as exc:
                    gs.warning(
                        "Could not remove temporary maps {}: {}".format(existing, exc)
                    )
    finally:
        try:
            gs.run_command("g.region", region=saved_region)
            gs.run_command(
                "g.remove",
                flags="f",
                type="region",
                name=saved_region,
                quiet=True,
            )
        except gs.CalledModuleError as exc:
            gs.warning("Could not restore computational region: {}".format(exc))

    return 0


if __name__ == "__main__":
    sys.exit(main())
