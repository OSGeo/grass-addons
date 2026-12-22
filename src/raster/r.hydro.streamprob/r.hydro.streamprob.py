#!/usr/bin/env python3
############################################################################
#
# MODULE:       r.hydro.streamprob
#
# AUTHOR(S):    Lizeshi
#
# PURPOSE:      Estimate the occurrence probability of a stream network
#               extracted from a DEM whose elevation is uncertain.
#
# COPYRIGHT:    (C) 2026 by the GRASS Development Team
#
#               This program is free software under the GNU General Public
#               License (>=v2). Read the file COPYING that comes with GRASS
#               for details.
#
#############################################################################

# %module
# % description: Estimates stream occurrence probability under DEM elevation uncertainty
# % keyword: raster
# % keyword: hydrology
# % keyword: uncertainty
# % keyword: Monte Carlo
# %end
# %option G_OPT_R_INPUT
# % key: dem
# % label: Input elevation raster (DEM)
# % description: Elevation in map units; conditioned (filled) DEM is recommended
# %end
# %option G_OPT_R_OUTPUT
# % key: output
# % label: Output stream occurrence probability raster
# % description: Per-cell fraction of simulations in which the cell is a stream (0-1)
# %end
# %option
# % key: simulations
# % type: integer
# % required: no
# % answer: 20
# % label: Number of Monte Carlo simulations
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
# % description: Gaussian kernel sigma; 0 gives independent per-cell noise
# %end
# %option
# % key: threshold
# % type: integer
# % required: no
# % answer: 100
# % label: Flow accumulation threshold defining a stream (cells)
# %end
# %option
# % key: seed
# % type: integer
# % required: no
# % answer: 42
# % label: Random seed for reproducible simulations
# %end

# Algorithm note (kept short on purpose; see the HTML manual for detail):
#   For each simulation a spatially correlated Gaussian error field is added
#   to the DEM. A stream network is then extracted with the standard GRASS
#   module r.watershed at the given accumulation threshold. The per-cell
#   fraction of simulations that classify a cell as a stream is reported as
#   the occurrence probability.
#
# Reference [1] (Oksanen & Sarjakoski 2005, doi:10.1016/j.cageo.2005.02.014)
# motivates treating DEM error as a spatially autocorrelated field propagated
# by Monte Carlo simulation. The Gaussian kernel and all default values below
# are MODULE CHOICES, not numbers prescribed by that paper.

import gettext
import math

import numpy as np

import grass.script as gs
from grass.script import array as garray

_ = gettext.gettext


def _gaussian_kernel(sigma):
    """Return a normalized 1-D Gaussian kernel for the given sigma."""
    radius = max(1, int(math.ceil(3.0 * sigma)))
    offsets = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-0.5 * (offsets / sigma) ** 2)
    return kernel / kernel.sum()


def _conv1d(arr, kernel, axis):
    """Separable convolution with zero padding, using numpy only."""
    radius = (kernel.size - 1) // 2
    pad = [(0, 0), (0, 0)]
    pad[axis] = (radius, radius)
    padded = np.pad(arr, pad, mode="constant")
    out = np.zeros_like(arr, dtype=np.float64)
    rows, cols = arr.shape
    if axis == 0:
        for i, weight in enumerate(kernel):
            out += weight * padded[i : i + rows, :]
    else:
        for i, weight in enumerate(kernel):
            out += weight * padded[:, i : i + cols]
    return out


def correlated_noise(shape, sigma, correlation_length, rng):
    """Spatially correlated Gaussian error field with standard deviation sigma.

    White Gaussian noise is convolved with a separable Gaussian kernel and
    rescaled to the requested standard deviation. When correlation_length is
    0, independent per-cell noise is returned.
    """
    field = rng.standard_normal(shape)
    if correlation_length > 0:
        kernel = _gaussian_kernel(correlation_length)
        field = _conv1d(_conv1d(field, kernel, 0), kernel, 1)
    std = field.std()
    if std > 0:
        field = field / std
    return sigma * field


def main():
    options, flags = gs.parser()
    dem_name = options["dem"]
    out_name = options["output"]
    n_sim = int(options["simulations"])
    sigma = float(options["sigma"])
    clen = float(options["correlation_length"])
    threshold = int(options["threshold"])
    seed = int(options["seed"])

    if n_sim < 1:
        gs.fatal(_("Option <simulations> must be >= 1"))
    if sigma < 0:
        gs.fatal(_("Option <sigma> must be >= 0"))
    if clen < 0:
        gs.fatal(_("Option <correlation_length> must be >= 0"))
    if threshold < 1:
        gs.fatal(_("Option <threshold> must be >= 1"))

    gs.use_temp_region()
    gs.run_command("g.region", raster=dem_name)

    dem = np.asarray(garray.array(dem_name, dtype="double"), dtype=np.float64)
    valid = np.isfinite(dem)
    if valid.sum() < 9:
        gs.fatal(_("Input DEM has too few valid cells"))

    rng = np.random.default_rng(seed)
    count = np.zeros(dem.shape, dtype=np.float64)

    prefix = gs.tempname(8)
    perturbed_name = prefix + "_perturbed"
    acc_name = prefix + "_accumulation"
    temp_maps = [perturbed_name, acc_name]

    try:
        for i in range(n_sim):
            error = correlated_noise(dem.shape, sigma, clen, rng)
            error[~valid] = 0.0
            perturbed = dem + error

            perturbed_map = garray.array(dtype="double")
            perturbed_map[:] = np.where(valid, perturbed, np.nan)
            perturbed_map.write(perturbed_name, overwrite=True)

            # Standard GRASS flow accumulation (D8, filled DEM assumed).
            gs.run_command(
                "r.watershed",
                elevation=perturbed_name,
                accumulation=acc_name,
                flags="s",
                overwrite=True,
                quiet=True,
            )
            acc = np.asarray(garray.array(acc_name, dtype="double"), dtype=np.float64)
            count += np.where(valid & (acc >= threshold), 1.0, 0.0)
            gs.verbose(_("Simulation %d/%d done") % (i + 1, n_sim))
    finally:
        gs.run_command(
            "g.remove", type="raster", name=",".join(temp_maps), flags="f", quiet=True
        )

    probability = np.where(valid, count / n_sim, np.nan)
    result = garray.array(dtype="double")
    result[:] = probability
    result.write(out_name, overwrite=True)

    gs.message(_("Stream occurrence probability written to <%s>") % out_name)


if __name__ == "__main__":
    main()
