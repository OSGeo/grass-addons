## DESCRIPTION

*v.mgwr* calibrates a Multiscale Geographically Weighted Regression (MGWR) or
a standard Geographically Weighted Regression (GWR) model from the attribute
table of a vector map and appends the local results to a new output vector map.

The input vector map is copied to the **output** map. The fitted values
(**mgwr_yhat**) and the residuals (**mgwr_resid**) are then written to the
attribute table of the output map. The input map itself is never modified.

## NOTES

The module requires the [mgwr](https://pypi.org/project/mgwr/) Python package
(together with *spglm*, *libpysal*, *pandas* and *numpy*). Install it in the
Python environment used by GRASS GIS:

```sh
python -m pip install mgwr
```

MGWR estimates one bandwidth per covariate, while GWR estimates a single
bandwidth for all covariates. The bandwidth search is done by the *mgwr*
package with an adaptive bisquare kernel, using AICc as the selection
criterion.

Coordinates are taken from the **xcoord** and **ycoord** attribute columns
when both are given. Otherwise the centroids of the input features are
computed with *v.to.db* in the output map.

With the **-z** flag both the predictors and the dependent variable are
standardized internally. Fitted values and residuals are converted back to
the original units of the dependent variable before they are written to the
attribute table, so the values in **mgwr_yhat** and **mgwr_resid** are always
expressed in the units of the dependent variable.

Fitted values are obtained from the results object as *res.mu*. The
*MGWRResults.predictions* property of the *mgwr* package is not implemented
and would raise *NotImplementedError*.

## EXAMPLES

MGWR of the percentage of bachelor's degrees in the Georgia dataset, using the
projected X and Y coordinates stored in the attribute table:

```sh
v.mgwr -z map=georgia_gwr_data@PERMANENT ycol=PctBach \
    xcols=PctFB,PctBlack,PctRural xcoord=X ycoord=Y \
    output=georgia_mgwr
```

The resulting map *georgia_mgwr* contains the original attributes plus the
columns *mgwr_yhat* and *mgwr_resid*:

```sh
v.db.select map=georgia_mgwr columns=PctBach,mgwr_yhat,mgwr_resid
```

Standard GWR instead of MGWR:

```sh
v.mgwr mode=gwr map=georgia_gwr_data@PERMANENT ycol=PctBach \
    xcols=PctFB,PctBlack,PctRural xcoord=X ycoord=Y \
    output=georgia_gwr
```

## REQUIREMENTS

- [mgwr](https://pypi.org/project/mgwr/) >= 2.2
- *numpy*, *pandas*, *spglm*, *libpysal*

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

YY-qimian
