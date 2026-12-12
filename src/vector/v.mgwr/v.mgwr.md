## DESCRIPTION

*v.mgwr* calibrates a Multiscale Geographically Weighted Regression (MGWR) or
a standard Geographically Weighted Regression (GWR) model from the attribute
table of a vector map and appends the local results to a new output vector map.

The input vector map is copied to the **output** map. Local fitted values
(**mgwr_yhat**), residuals (**mgwr_resid**) and local coefficients are written
to the attribute table of the output map. The input map itself is never
modified.

## NOTES

The module requires the [mgwr](https://pypi.org/project/mgwr/) and
[pandas](https://pypi.org/project/pandas/) Python packages (the *mgwr* package
also brings *spglm* and *libpysal*). Install them in the Python environment
used by GRASS GIS:

```sh
python -m pip install mgwr pandas
```

An intercept is always added to the model, so the results include a coefficient
for the intercept (shown as `X0` in the text summary) in addition to the
coefficients of the independent variables. The adaptive bisquare bandwidth is
expressed as a number of nearest neighbours. Because the bandwidth search
starts at `40 + 2 * (predictors + 1)` neighbours, at least that many features
are required; the module stops with an error when there are fewer.

MGWR estimates one bandwidth per covariate, while GWR estimates a single
bandwidth for all covariates. The bandwidth search is done by the *mgwr*
package with an adaptive bisquare kernel, using AICc as the selection criterion.

Coordinates are taken from the **x_column** and **y_column** attribute columns
when both are given. Otherwise the coordinates of the feature centroids are
read from *v.to.db -p*, which does not modify the attribute table. Features
without a single centroid (for example multi-part polygons) are reported as
missing. In a latitude-longitude project, spherical distances are used.

With the **-z** flag both the predictors and the dependent variable are
standardized internally. Fitted values and residuals are converted back to the
original units of the dependent variable before they are written to the
attribute table. The coefficients and their standard errors and t-values refer
to the standardized variables, and the text summary (including RSS, AIC and
AICc) is also reported in standardized units. Without **-z** all results are in
the original units.

With the **format=json** option the text summary is replaced by a JSON object
with the model diagnostics (bandwidths, RSS, AIC, AICc, BIC, R-squared and
sigma), which can be parsed by scripts.

The number of processing units used by the bandwidth search and the model fit
is controlled by the **nprocs** option. A value of 0 uses all available cores;
negative values leave that many cores free.

## EXAMPLES

MGWR of the percentage of bachelor's degrees in the Georgia dataset, using the
projected X and Y coordinates stored in the attribute table:

```sh
v.mgwr -z input=georgia_gwr_data@PERMANENT \
    dependent_column=PctBach \
    independent_columns=PctFB,PctBlack,PctRural \
    x_column=X y_column=Y output=georgia_mgwr
```

The Georgia data are not part of the GRASS GIS sample datasets. They are
distributed with the *libpysal* examples as `libpysal.examples.load_example(
"Georgia")` and can be imported with *v.in.ogr*.

The output map contains the original attributes plus local fitted values,
residuals and coefficients:

```sh
v.db.select map=georgia_mgwr \
    columns=PctBach,mgwr_yhat,mgwr_resid,coef_PctFB,coef_t_PctFB
```

Standard GWR instead of MGWR:

```sh
v.mgwr -z input=georgia_gwr_data@PERMANENT \
    dependent_column=PctBach \
    independent_columns=PctFB,PctBlack,PctRural \
    x_column=X y_column=Y output=georgia_gwr model=gwr
```

Print the diagnostics as JSON:

```sh
v.mgwr format=json input=georgia_gwr_data@PERMANENT \
    dependent_column=PctBach \
    independent_columns=PctFB,PctBlack,PctRural \
    x_column=X y_column=Y output=georgia_mgwr
```

## REQUIREMENTS

- [mgwr](https://pypi.org/project/mgwr/) >= 2.2
- [pandas](https://pypi.org/project/pandas/)
- *numpy*, *spglm*, *libpysal*

## REFERENCES

Fotheringham, A. S., Yu, H., Li, Z., and Oshan, T. (2017). Multiscale
geographically weighted regression (MGWR). *Annals of the American
Association of Geographers*, 107(6), 1247-1265.
[doi:10.1080/24694452.2017.1352480](https://doi.org/10.1080/24694452.2017.1352480)

Oshan, T. M., Li, Z., Kang, W., Wolf, L. J., and Fotheringham, A. S. (2019).
mgwr: A Python implementation of multiscale geographically weighted
regression for investigating process spatial heterogeneity and scale.
*Journal of Open Source Software*, 4(40), 1399.
[doi:10.21105/joss.01399](https://doi.org/10.21105/joss.01399)

## SEE ALSO

*[v.to.db](https://grass.osgeo.org/grass-stable/manuals/v.to.db.html)*,
*[v.db.addcolumn](https://grass.osgeo.org/grass-stable/manuals/v.db.addcolumn.html)*,
*[db.execute](https://grass.osgeo.org/grass-stable/manuals/db.execute.html)*

## AUTHOR

Yuhang Zhang
