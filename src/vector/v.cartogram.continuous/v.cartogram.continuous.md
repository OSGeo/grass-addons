## DESCRIPTION

*v.cartogram.continuous* rescales every input polygon so that its area in the
output map is proportional to the numeric attribute given by **column** (for
example population, GDP, or number of cases), while keeping all neighbouring
polygons attached to each other. Unlike a non-contiguous (Dorling) cartogram,
no region is detached or moved independently; the whole map is deformed by a
single smooth, topology-preserving transformation.

The module implements the diffusion-based method of Gastner & Newman
(2004). The target values are converted into a continuous density field on a
regular grid, the heat equation is solved with homogeneous Neumann boundary
conditions using an orthonormal DCT-II spectral expansion, and every vector
vertex is advected along the normalized density flux `v = -grad(rho) / rho`
with an adaptive-step Heun integrator. Because the transformation is the flow
of a smooth velocity field, it is a homeomorphism: shared boundaries remain
shared, holes are preserved, and no polygon overlap is introduced by the
algorithm.

## NOTES

- Requires **numpy** (bundled with standard GRASS GIS installations) and
  `grass.script.array`.
- The computational region is temporarily changed to a square-cell region
  covering the input map and restored on exit.
- Area accuracy is reported as the mean and maximum absolute relative error of
  each polygon's share of the total mapped area. Always inspect this report
  (or the **stats** CSV) on real data. Very high target-value contrast (e.g.
  1:1000) or very coarse **grid** values increase local error; increase
  **grid** (e.g. 512) and/or slightly increase **blur** and **density_floor**
  to improve topological stability.
- Polygons smaller than a density grid cell cannot be represented individually
  in the density field (`v.to.rast` keeps one category per cell). On datasets
  with thousands of tiny polygons, use a finer **grid** and expect larger local
  errors for the smallest polygons.
- The output vector map keeps the original category numbers and attribute
  values; a separate copy of the attribute table is created and linked.
- Output coordinates are cartogram (deformed) coordinates and are therefore no
  longer geographically true. They should not be overlaid with untransformed
  geographic layers unless those layers are passed through the same
  deformation.
- On Windows, `g.extension` cannot install from a local source directory. Copy
  `v.cartogram.continuous.py` to
  `%APPDATA%\Roaming\GRASS8\addons\scripts\`, the HTML manual to
  `...\addons\docs\html\`, and create a launcher
  `...\addons\bin\v.cartogram.continuous.bat` invoking the Python script with
  `%GISBASE%\etc\python` on `PYTHONPATH`. Once merged into the official add-ons
  repository, Windows binaries are distributed by GRASS CI and plain
  `g.extension` installation works.

## EXAMPLE

Create a population cartogram of North Carolina census blocks (NC basic sample
dataset):

```sh
v.cartogram.continuous input=census column=TOTAL_POP \
    output=census_cart grid=512 tolerance=0.5 stats=cartogram_stats.csv
```

Compare original and cartogram areas:

```sh
v.report map=census option=area
v.report map=census_cart option=area
```

## SEE ALSO

*[v.to.rast](https://grass.osgeo.org/grass-stable/manuals/v.to.rast.html),
[v.in.ascii](https://grass.osgeo.org/grass-stable/manuals/v.in.ascii.html),
[v.out.ascii](https://grass.osgeo.org/grass-stable/manuals/v.out.ascii.html),
[v.db.connect](https://grass.osgeo.org/grass-stable/manuals/v.db.connect.html),
[g.region](https://grass.osgeo.org/grass-stable/manuals/g.region.html)*

## REFERENCES

Gastner, M. T. & Newman, M. E. J. (2004). Diffusion-based method for
producing density-equalizing maps. *Proceedings of the National Academy of
Sciences* 101(20), 7499-7504.
[doi:10.1073/pnas.0400280101](https://doi.org/10.1073/pnas.0400280101)

## AUTHORS

曾祥帆 (Xiangfan Zeng)

School of Geography and Environmental Planning, Gannan Normal University

Supervisor: 王德辉 (Dehui Wang)
