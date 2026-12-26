## DESCRIPTION

*v.hotspot* computes three complementary spatial autocorrelation statistics
for a numeric attribute column of a vector map:

- **Global Moran's I** measures overall spatial clustering across the whole
  study area. Its expectation under spatial randomness is `-1 / (n - 1)`;
  values above the expectation indicate positive spatial autocorrelation
  (similar values cluster together) and values below it indicate spatial
  dispersion.
- **Anselin Local Moran's I (LISA)** identifies local clusters and spatial
  outliers for each feature. Significant positive values are classified as
  `HH` (high value surrounded by high values) or `LL` (low surrounded by
  low); significant negative values are classified as `HL` (high outlier) or
  `LH` (low outlier). Insignificant features are labelled `NS`.
- **Getis-Ord Gi\*** detects statistically significant hot spots (high values
  surrounded by high values, labelled `Hot`) and cold spots (low values
  surrounded by low values, labelled `Cold`), including each feature itself
  in its own neighbourhood.

Observed values are standardized z-scores, and pseudo p-values are obtained
by conditional random permutation of the attribute values (the same
permutations are used for all three statistics). Cluster labels are assigned
at the significance level given by **alpha**.

## NOTES

- Requires **numpy** (bundled with standard GRASS GIS installations); no
  SciPy or external spatial statistics package is needed. The default
  **centroid=geometric** additionally requires the **v.centerpoint** add-on
  (`g.extension extension=v.centerpoint`); **centroid=topological** and
  **weight=adjacency** do not.
- With **weight=adjacency** (default), the spatial weights matrix is built
  from 4-neighbour (rook) shared borders of a rasterized category map at
  resolution `max(width, height) / grid`. Increase **grid** for datasets
  containing many small polygons so that shared borders are not missed. The
  adjacency relation is binary and symmetric before standardization;
  diagonal weights are zero for Moran's I and LISA and one for Gi\*.
- With **weight=knn**, each feature is linked to its **k** nearest
  representative points (asymmetric, no self-weight for Moran's I and LISA).
  For point maps the point coordinates are used directly. For polygon maps,
  **centroid=geometric** (default) delegates to `v.centerpoint acenter=mean`
  for the area-weighted geometric centroid (center of mass), which is the
  standard representative point for distance-based spatial weights;
  **centroid=topological** uses GRASS's own centroid primitives, which are
  guaranteed to lie inside each polygon but are not the center of mass. When
  a geometric centroid falls outside a concave polygon, the module emits a
  warning and falls back to the GRASS topological centroid for that feature.
- **standardize=row** (default) divides each row of the weights matrix by its
  row sum; **standardize=none** keeps binary weights. Features with no
  neighbours have a zero row and are reported as `NS`.
- At least three features with finite, non-constant values are required. The
  analytical variance of global Moran's I uses the Cliff-Ord normal
  approximation and can degenerate on very small samples; the permutation
  z-score and pseudo p-value are the primary inference in that case. Setting
  **permutations=0** skips local significance testing and reports only the
  analytical global test.
- The output vector map is a copy of the input map with nine additional
  attribute columns: `z_score`, `lag_z`, `lisa_i`, `lisa_z`, `lisa_p`,
  `lisa_cl`, `gi_z`, `gi_p`, `gi_cl`. The input map and its attribute table
  are never modified. All column names are at most 10 characters for DBF
  compatibility.
- **stats** writes one CSV row per feature with the same values plus the
  original attribute, and **global_csv** writes one row summarizing global
  Moran's I. With the **-g** flag only global Moran's I is computed and no
  output vector map is created.
- On Windows, `g.extension` cannot install from a local source directory.
  Copy `v.hotspot.py` to
  `%APPDATA%\Roaming\GRASS8\addons\scripts\`, the HTML manual to
  `...\addons\docs\html\`, and create a launcher
  `...\addons\bin\v.hotspot.bat` invoking the Python script. Once merged
  into the official add-ons repository, Windows binaries are distributed by
  GRASS CI and plain `g.extension` installation works.

## EXAMPLE

Hotspot analysis of total population in the North Carolina census sample
dataset (rook adjacency, 999 permutations):

```sh
v.hotspot input=census column=TOTAL_POP output=census_hotspots \
    grid=1024 permutations=999 alpha=0.05 \
    stats=census_hotspot_stats.csv global_csv=census_global_moran.csv
```

Inspect the LISA cluster and Gi\* hotspot classes:

```sh
v.db.select map=census_hotspots columns=cat,TOTAL_POP,lisa_cl,gi_cl,gi_p
```

Compute only global Moran's I with k-nearest-neighbour weights:

```sh
v.hotspot -g input=census column=TOTAL_POP weight=knn k=6 \
    global_csv=census_global_moran_knn.csv
```

## SEE ALSO

*[r.object.spatialautocor](https://grass.osgeo.org/grass-stable/manuals/r.object.spatialautocor.html),
[v.centerpoint](https://grass.osgeo.org/grass-stable/manuals/addons/v.centerpoint.html),
[v.nnstat](https://grass.osgeo.org/grass-stable/manuals/v.nnstat.html),
[v.to.rast](https://grass.osgeo.org/grass-stable/manuals/v.to.rast.html),
[v.report](https://grass.osgeo.org/grass-stable/manuals/v.report.html),
[v.db.select](https://grass.osgeo.org/grass-stable/manuals/v.db.select.html)*

## REFERENCES

Moran, P. A. P. (1950). Notes on continuous stochastic phenomena.
*Biometrika* 37(1/2), 17-23.

Anselin, L. (1995). Local indicators of spatial association - LISA.
*Geographical Analysis* 27(2), 93-115.

Getis, A. & Ord, J. K. (1992). The analysis of spatial association by use
of distance statistics. *Geographical Analysis* 24(3), 189-206.

Ord, J. K. & Getis, A. (1995). Local spatial autocorrelation statistics:
distributional issues and an application. *Geographical Analysis* 27(4),
286-306.

## AUTHORS

曾祥帆 (Xiangfan Zeng)

School of Geography and Environmental Planning, Gannan Normal University

Supervisor: 王德辉 (Dehui Wang)
