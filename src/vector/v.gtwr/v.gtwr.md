## DESCRIPTION

*v.gtwr* calibrates a Geographically and Temporally Weighted Regression (GTWR)
model from the attribute table of a vector map and appends the local results to
a new output vector map. The input vector map is copied to **output** and is
never modified.

The model extends geographically weighted regression (GWR) with a temporal
dimension:

```text
y_i = b_0(u_i, v_i, t_i) + sum_k b_k(u_i, v_i, t_i) * x_ik + e_i
```

where `(u_i, v_i, t_i)` is the space-time location of observation `i`, and the
local coefficient vector is estimated by weighted least squares

```text
b(u_i, v_i, t_i) = (X' W_i X)^(-1) X' W_i y
```

The spatiotemporal distance between observations `i` and `j` is

```text
d_ST(i, j) = sqrt( d_S(i, j)^2 + (tau * |t_i - t_j|)^2 )
```

where `d_S` is the spatial distance and `tau` is the time-to-space scale ratio
(map units per time unit). `tau = 0` reduces the model to ordinary GWR using
only spatial distance. Weights are `W_ij = K(d_ST(i, j) / b)` for a fixed
bandwidth `b` in map units, or `W_ij = K(d_ST(i, j) / h_i)` with `h_i` being
the distance to the k-th nearest spatiotemporal neighbour when **adaptive** is
used. Available kernels `K` are *gaussian* (default), *bisquare*,
*epanechnikov*, and *tricubic*; the compact kernels assign zero weight beyond
the bandwidth.

## NOTES

The module requires only *numpy* in addition to GRASS GIS itself. If *numpy*
is missing, install it with:

```sh
python -m pip install numpy
```

An intercept is always included in the model. The **time_column** must contain
either numeric values (for example years or time steps) or ISO-formatted dates
and date-times (for example `2020-01-01` or `2020-01-01 12:00:00`). Date values
are converted to days since the earliest observation; **ratio** is then
expressed in map units per day (or km per day in a latitude-longitude project).
NULL or mixed numeric/date values are rejected. A time column without variation
cannot be used with GTWR; use *v.mgwr* with `model=gwr` instead.

Coordinates are taken from **x_column** and **y_column** when both are given.
Otherwise the coordinates of feature centroids are read from *v.to.db -p*,
which does not modify the attribute table. In a latitude-longitude project,
great-circle (Haversine) distances in kilometres are used.

If **bandwidth** or **ratio** is not specified, it is estimated automatically
by minimizing **criterion**: leave-one-out cross-validation (*cv*, default) or
the corrected Akaike information criterion (*aicc*). A coarse logarithmic grid
over the free parameters is followed by local refinement. When **nprocs** is
greater than one, candidate bandwidths are evaluated in parallel. Providing
both **bandwidth** and **ratio** skips the search entirely.

The output vector map receives the following attribute columns:

- **gtwr_yhat**, **gtwr_resid**: local fitted values and residuals
- `gtwr_b_intercept`, `gtwr_b_<xcol>`: local coefficient estimates
- `gtwr_b_se_<name>`, `gtwr_b_t_<name>`: local standard errors
  and t-values based on the sandwich covariance estimator with the global
  error variance `sigma^2 = RSS / (n - tr(S))`

The **coefficient_prefix** option changes the `gtwr_b_` prefix of the
coefficient, standard error and t-value columns.

With the **-z** flag the predictors and the dependent variable are standardized
internally before estimation. Fitted values and residuals are converted back to
the original units of the dependent variable, while coefficients, standard
errors, t-values, AIC and AICc refer to the standardized variables (the same
convention as *v.mgwr*). Without **-z**, all results are in original units.

With **format=json**, diagnostics are printed as a JSON object containing the
sample size, effective number of parameters `tr(S)`, selected bandwidth and
ratio, RSS, CV score, AIC, AICc, R-squared, adjusted R-squared and sigma.

## EXAMPLES

GTWR of a dependent variable `y` on predictors `x1` and `x2`, with observation
year stored in `year`, using automatically estimated bandwidth and time scale:

```sh
v.gtwr input=panel_points \
    dependent_column=y \
    independent_columns=x1,x2 \
    time_column=year \
    output=panel_gtwr
```

Fixing the spatiotemporal bandwidth and time-to-space ratio (in map units per
year), and printing diagnostics as JSON:

```sh
v.gtwr format=json input=panel_points \
    dependent_column=y independent_columns=x1,x2 \
    time_column=year x_column=X y_column=Y \
    kernel=bisquare bandwidth=500 ratio=100 \
    output=panel_gtwr_fixed
```

Adaptive k-nearest-neighbour bandwidth with standardized variables and AICc
bandwidth selection:

```sh
v.gtwr -z input=panel_points \
    dependent_column=y independent_columns=x1,x2 \
    time_column=year adaptive=30 criterion=aicc \
    output=panel_gtwr_adaptive
```

Inspect the estimated coefficients through time:

```sh
v.db.select map=panel_gtwr \
    columns=cat,year,gtwr_yhat,gtwr_resid,gtwr_b_x1,gtwr_b_t_x1
```

## REQUIREMENTS

- *numpy*

## REFERENCES

Fotheringham, A. S., Crespo, R., and Yao, J. (2015). Geographical and
temporal weighted regression (GTWR). *Geographical Analysis*, 47(4), 431-452.
[doi:10.1111/gean.12071](https://doi.org/10.1111/gean.12071)

Huang, B., Wu, B., and Barry, M. (2010). Geographically and temporally
weighted regression for modeling spatio-temporal variation in house prices.
*International Journal of Geographical Information Science*, 24(3), 383-401.
[doi:10.1080/13658810802672469](https://doi.org/10.1080/13658810802672469)

Brunsdon, C., Fotheringham, A. S., and Charlton, M. E. (1996).
Geographically weighted regression: a method for exploring spatial
nonstationarity. *Geographical Analysis*, 28(4), 281-298.
[doi:10.1111/j.1538-4632.1996.tb00936.x](https://doi.org/10.1111/j.1538-4632.1996.tb00936.x)

## SEE ALSO

*[v.mgwr](https://grass.osgeo.org/grass-stable/manuals/addons/v.mgwr.html)*,
*[r.gwr](https://grass.osgeo.org/grass-stable/manuals/addons/r.gwr.html)*,
*v.to.db*, *v.db.addcolumn*, *db.execute*

## AUTHOR

Song Chenyang (宋晨阳)
