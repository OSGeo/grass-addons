# d.plot.html

## DESCRIPTION

*d.plot.html* generates a **self-contained, offline interactive HTML dashboard of statistical charts** from GRASS raster maps, vector attribute tables, or space-time raster datasets. The generated page supports hover tooltips, box zoom and reset, legend filtering, PNG/SVG export, and (with the `-c` flag) cross-filtering linkage between charts.

This module fills a gap in GRASS GIS: the existing display tools cover desktop interactive plots (*wxGUI.iscatt*, *g.gui.tplot*) and static matplotlib image exports (*d.histogram*, *d.vect.chart*, *r.boxplot*, *v.boxplot*, *v.scatterplot*, *t.rast.line*), but no core or addon module produces HTML/JavaScript interactive statistical charts.

Supported chart types (`charts=`): `histogram`, `boxplot`, `scatter`, `bar`, `pie`, `line`.

Statistical computations use the Python standard library with deterministic algorithms: equal-width histogram bins over `[min, max]`, linear-interpolation percentiles (R type 7, consistent with NumPy), Tukey 1.5×IQR boxplot fences, and ordinary least squares trendline. Since the embedded JavaScript uses the exact bin edges and category order computed by Python, the rendered charts and the `csv=` summary share the same numeric basis.

## NOTES

- The output HTML embeds the Plotly cartesian bundle (~1.3 MB) and the data JSON; it requires no network connection and no web server.
- Input exceeding `max_records` is deterministically sampled using `seed` (default 42); the page header marks the input as sampled.
- NULL and non-numeric values are excluded from numeric charts and reported as the `NULL` category in `bar`/`pie` charts.
- For vector maps, at least one of `x=` or `group=` should be given. If neither is supplied, the first numeric attribute column is used automatically.
- For raster maps, category counts are read with *r.stats* (`-cn`, `format=json` where available, with plain-text fallback for GRASS 8.4). With `zones=`, *r.univar* zonal statistics are used.
- For space-time raster datasets, *t.rast.univar* provides per-time-step statistics; `y=` defaults to `mean` and `x=` to `start_time`.
- Cross-filtering (`-c`) applies a selection made on one chart to all other charts while keeping the source chart intact; click **重置筛选** to restore the full dataset.
- All text is UTF-8 encoded; Chinese titles and labels are supported.
- Runs on GRASS GIS 8.4/8.5 with Python 3; no third-party Python packages are required.

## EXAMPLES

Interactive histogram and boxplot of a vector attribute column:

```bash
d.plot.html map=towns@PERMANENT charts=histogram,boxplot \
  x=POP_2000 output=towns_charts.html -c csv=towns_stats.csv
```

Scatter plot with OLS trendline and grouped bar chart:

```bash
d.plot.html map=towns@PERMANENT charts=scatter,bar \
  x=POP_2000 y=ZIP code=FIPS output=towns_explore.html -c -l
```

Raster category distribution from the North Carolina sample dataset:

```bash
d.plot.html map=landuse@PERMANENT charts=bar,pie \
  group=value output=landuse_charts.html
```

Batch-friendly execution with statistical summary printed to stdout:

```bash
d.plot.html map=geology@PERMANENT charts=bar \
  group=GA92_CODE output=geology.html -s --quiet
```

Installation from a local source directory:

```bash
g.extension extension=d.plot.html url=/path/to/d.plot.html
```

## SEE ALSO

*d.histogram*, *d.vect.chart*, *d.correlate*, *d.linegraph*, *d.out.file*, *g.gui.tplot*, *wxGUI.iscatt*, *r.boxplot*, *r.stats*, *r.univar*, *v.histogram*, *v.boxplot*, *v.scatterplot*, *v.db.select*, *t.rast.univar*, *g.extension*

## VERIFICATION

A reproducible acceptance check is provided in `testsuite/`:

```bash
python testsuite/test_d_plot_html.py
python testsuite/verify_qgis_baseline.py \
  --grass-csv grass.csv --qgis-csv baseline_qgis.csv --tol 1e-6
```

Export the same dataset to QGIS, generate the equivalent charts with the Data Plotly plugin, and use `baseline_qgis.csv` as the reference for numeric comparison (tolerance 1e-6) plus the interactive checklist (hover, zoom, legend, cross-filter, PNG/SVG export, offline open).

## AUTHORS

付凯, 赣南师范大学地理与环境学院 (2026)

## ACKNOWLEDGMENTS

指导老师 / Supervisor: 王德辉副教授 (Associate Professor Wang Dehui)
