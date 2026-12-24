## DESCRIPTION

*r.slope.uncertainty* generates per-cell slope uncertainty maps from DEM
vertical error using Monte Carlo simulation. It answers a question that
*r.slope.aspect* does not: given a DEM with a per-cell vertical error of
standard deviation **sigma_z**, how much can slope at each cell vary?

In each realization, independent Gaussian noise `N(0, sigma_z^2)` is added
to every valid DEM cell, slope is recomputed with *r.slope.aspect* (degrees,
Horn's 3x3 formula), and the sample mean and sample standard deviation of
slope are accumulated online using Welford's algorithm. No intermediate
slope maps are kept.

The outputs are:

- **&lt;prefix&gt;_mean** (DCELL): mean slope in degrees across all realizations;
- **&lt;prefix&gt;_std** (DCELL): sample standard deviation of slope in degrees
  (the primary per-cell uncertainty map);
- **&lt;prefix&gt;_report.json** (written in the current working directory):
  inputs, error assumptions, iterations, seed, GRASS version, CRS, region,
  timestamp, and summary statistics.

## NOTES

The location must use a projected coordinate system with linear units;
geographic (lat/lon) and unprojected XY locations are rejected. The
computational region is temporarily aligned to the input DEM
(`g.region raster=elevation`) and restored on exit. A raster MASK, if active,
is explicitly applied to the elevation map before perturbation because
*r.slope.aspect* ignores MASK. NULL cells and cells adjacent to edges/NULLs
(without `-e`) propagate as NULL to the outputs.

**Scope and disclaimer:** Version 1.0 assumes one DEM, a single spatially
constant **sigma_z**, and independent errors between cells. The result is a
*sensitivity assessment under a stated error assumption*, not a report of
real DEM accuracy and not a statistically valid uncertainty estimate when
errors are spatially correlated (as they typically are in real DEMs). Use
**seed** for reproducibility; if omitted, the generated seed is recorded in
the JSON report.

**zscale** is passed unchanged to *r.slope.aspect* to convert elevation
units to horizontal units; **sigma_z** is expressed in elevation units and
is applied before **zscale**.

## EXAMPLE

```bash
g.region raster=dem@PERMANENT
r.slope.uncertainty elevation=dem@PERMANENT sigma_z=0.5 \
  iterations=100 seed=42 prefix=unc

# Deterministic slope for comparison
r.slope.aspect elevation=dem@PERMANENT slope=slope_det format=degrees precision=DCELL
```

## REFERENCES

- Horn, B. K. P. (1981). Hill Shading and the Reflectance Map.
  *Proceedings of the IEEE*, 69(1):14-47.
- Welford, B. P. (1962). Note on a Method for Calculating Corrected Sums of
  Squares and Products. *Technometrics*, 4(3):419-420.
  DOI: 10.1080/00401706.1962.10490022.
- GRASS Development Team. *r.slope.aspect* manual,
  https://grass.osgeo.org/grass-stable/manuals/r.slope.aspect.html

## SEE ALSO

*r.slope.aspect*, *r.dem.errprop* (addon), *r.mapcalc*, *g.region*, *r.univar*

## AUTHORS

r.slope.uncertainty contributors
