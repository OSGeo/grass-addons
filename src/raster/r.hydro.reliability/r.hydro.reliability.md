## DESCRIPTION

*r.hydro.reliability* assesses how reliable an extracted stream network is
when both the DEM elevation and the flow-accumulation threshold are uncertain.
Instead of a single deterministic network, it delivers a probability map, an
entropy map, a graded vector network, a swing corridor, ghost valley candidates
and a JSON report containing a threshold stability window.

The module is a native GRASS addon written in pure Python. It needs only
*numpy* (shipped with GRASS GIS) and the *grass.script* API; no scipy, no
external GIS and no subprocess per simulation. All Monte Carlo realisations are
routed in memory with vectorized numpy operations.

## METHOD

The processing chain consists of five steps, matching the five contributions
of the module:

1. **Dual propagation (error modelling).** For each simulation a spatially
   correlated Gaussian error field is generated as
   `sigma * Gaussian(correlation_length)` by convolving white noise with a
   separable Gaussian kernel, then rescaled so its standard deviation equals
   `sigma`. The perturbed DEM is `DEM + error`. At the same time the
   flow-accumulation threshold is drawn from a log-normal distribution with
   relative spread `threshold_uncertainty`. Elevation error and threshold
   uncertainty therefore propagate together.

2. **Batch flow routing.** The DEM is read once into memory. D8 (default) or
   MFD receivers are computed with eight shifted numpy arrays; flow
   accumulation is propagated in a level-synchronous topological order, so no
   external process is started for each realisation.

3. **Statistics.** Per-cell channel frequency gives the probability map `p`;
   binary entropy of `p` gives `H`. A log-spaced threshold scan
   (`threshold_steps`, default 20) produces an ensemble density curve; the
   contiguous interval with the smallest
   `|d(density)/d(log threshold)|` is reported as the **threshold stability
   window**, i.e. the range in which the answer to "which threshold should I
   use" matters least.

4. **Graded vectors.** Core segments (`p >= p_core`) are thinned with
   *r.thin* and converted to lines with *r.to.vect*. Each segment receives
   `p_mean`, `p_min`, `swing_width` (from a distance buffer restricted to the
   transition band), `strahler` (order computed on the receiver graph) and
   `priority` (field-check priority derived from `p_mean`). The transition band
   `p_corridor <= p < p_core` is exported as **swing corridor** polygons.
   **Ghost segments** are cells with very low `p` that are nevertheless
   concave valley bottoms according to a topographic position index
   (`p <= p_ghost` and `TPI <= ghost_tpi`); they flag gullies that the error
   model may have erased.

5. **Delivery.** Rasters `<prefix>_p`, `<prefix>_H`, `<prefix>_core`,
   `<prefix>_corridor`, `<prefix>_ghost`, `<prefix>_strahler`; vectors
   `<prefix>_streams` and `<prefix>_corridor_vect`; and
   `<prefix>_report.json` with the stability window, ensemble statistics,
   dual-propagation diagnostics and full run metadata (seed, command, GRASS
   version, region, runtime).

## NOTES

The computational region is temporarily set to the input DEM and restored at
the end. All output names are derived from `prefix`, which must contain only
letters, digits and underscores.

For large DEMs, cost is roughly linear in `rows * cols * simulations`. Start
with a coarse region or a small `simulations` value and increase it once the
workflow is validated. The `-s` flag skips vector extraction (rasters and JSON
report only) and is useful for parameter tuning; `-k` keeps intermediate
rasters.

Results are reproducible: with the same `seed`, DEM, region and options the
same outputs are produced. The exact command and the seed are stored in the
JSON report.

## EXAMPLES

Set the region to the DEM, then run 40 simulations with 1 m vertical error
correlated over 3 cells and 25 % threshold jitter:

```bash
g.region raster=elevation -p
r.hydro.reliability dem=elevation prefix=rel simulations=40 sigma=1.0 \
    correlation_length=3 threshold=100 threshold_uncertainty=0.25 \
    method=D8 seed=42
```

Inspect the graded network and the stability window:

```bash
v.info -c map=rel_streams
d.vect map=rel_streams width=2
d.vect map=rel_corridor_vect type=boundary
```

Quick check with a synthetic DEM (North Carolina sample dataset):

```bash
g.region raster=elevation res=30 -p
r.hydro.reliability dem=elevation prefix=demo simulations=10 \
    sigma=2 threshold=200 threshold_steps=20 -s
```

## REFERENCES

* Oksanen, J. and Sarjakoski, T. (2005): Error propagation of DEM-based
  surface derivatives. *Computers & Geosciences* 31, 1015-1027.
  doi:10.1016/j.cageo.2005.02.014
* Lindsay, J.B. (2015): Efficient hybrid breaching-filling sink removal
  methods for flow path enforcement in digital elevation models.
  *Hydrological Processes* 30(6), 846-857. doi:10.1002/hyp.10648
  (published online 2015, issue 2016)
* GRASS GIS manual: *r.watershed*, *r.stream.extract*, *r.thin*,
  *r.to.vect*, *v.rast.stats*.

## SEE ALSO

*[r.watershed](https://grass.osgeo.org/grass-stable/manuals/r.watershed.html)*,
*[r.stream.extract](https://grass.osgeo.org/grass-stable/manuals/r.stream.extract.html)*,
*[r.thin](https://grass.osgeo.org/grass-stable/manuals/r.thin.html)*,
*[r.to.vect](https://grass.osgeo.org/grass-stable/manuals/r.to.vect.html)*,
*[v.rast.stats](https://grass.osgeo.org/grass-stable/manuals/v.rast.stats.html)*,
*[r.neighbors](https://grass.osgeo.org/grass-stable/manuals/r.neighbors.html)*

## AUTHOR

GRASS GIS Addon contribution, 2026.
