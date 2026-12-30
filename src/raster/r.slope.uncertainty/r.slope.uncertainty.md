## DESCRIPTION

*r.slope.uncertainty* generates per-cell slope uncertainty maps from DEM
vertical error using Monte Carlo simulation. It answers a question that
*r.slope.aspect* does not: given a DEM with a per-cell vertical error of
standard deviation **sigma_z**, how much can slope at each cell vary?

In each realization, independent Gaussian noise `N(0, sigma_z^2)` is added
to every valid DEM cell, slope is recomputed with *r.slope.aspect* (degrees,
Horn's 3x3 formula), and the sample mean and sample standard deviation of
slope are accumulated online using Welford's algorithm. This follows the
Monte Carlo error-propagation approach for DEM-derived surface derivatives
(Oksanen and Sarjakoski, 2005; Raaflaub and Collins, 2006). No intermediate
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
errors are spatially correlated (as they typically are in real DEMs;
Hunter and Goodchild, 1997; Oksanen and Sarjakoski, 2005). Because the
spatial correlation of real DEM errors is ignored, the independent-error
case must **not** be interpreted as a worst-case scenario: Oksanen and
Sarjakoski (2005) report the largest slope errors when the autocorrelation
range of the DEM error approaches the size of the slope calculation window.
The uncertainty reported here can therefore be either under- or
overestimated relative to a real, spatially correlated error field; the
direction depends on the (unknown) correlation structure of the actual DEM
errors. Use **seed** for reproducibility; if omitted, the generated seed is
recorded in the JSON report.

**Default iterations:** The default of 100 realizations is a compromise
between runtime and sampling accuracy: the relative sampling error of the
estimated standard deviation is about 7% at 100 iterations and about 3% at
500 iterations (for a normal distribution, the relative standard error of
the sample standard deviation decreases roughly as `1/sqrt(2*(n-1))`).
Increase **iterations** for smoother **&lt;prefix&gt;_std** maps at the
cost of runtime.

**Bias in flat terrain:** In nearly flat terrain the mean slope
(**&lt;prefix&gt;_mean**) is positively biased: adding zero-mean noise to a
flat surface creates spurious positive slopes, so the expected value of the
slope magnitude exceeds the true (zero) slope.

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
  DOI: 10.1109/PROC.1981.11918.
- Welford, B. P. (1962). Note on a Method for Calculating Corrected Sums of
  Squares and Products. *Technometrics*, 4(3):419-420.
  DOI: 10.1080/00401706.1962.10490022.
- Hunter, G. J., and Goodchild, M. F. (1997). Modeling the Uncertainty of
  Slope and Aspect Estimates Derived from Spatial Databases.
  *Geographical Analysis*, 29(1):35-49.
  DOI: 10.1111/j.1538-4632.1997.tb00944.x.
- Oksanen, J., and Sarjakoski, T. (2005). Error Propagation of DEM-based
  Surface Derivatives. *Computers & Geosciences*, 31(8):1015-1027.
  DOI: 10.1016/j.cageo.2005.02.014.
- Raaflaub, L. D., and Collins, M. J. (2006). The Effect of Error in Gridded
  Digital Elevation Models on the Estimation of Topographic Parameters.
  *Environmental Modelling & Software*, 21(5):710-732.
  DOI: 10.1016/j.envsoft.2005.02.003.
- GRASS Development Team. *r.slope.aspect* manual,
  <https://grass.osgeo.org/grass-stable/manuals/r.slope.aspect.html>

## SEE ALSO

*r.slope.aspect*, *r.dem.errprop* (addon), *r.mapcalc*, *g.region*, *r.univar*

## AUTHORS

r.slope.uncertainty contributors
