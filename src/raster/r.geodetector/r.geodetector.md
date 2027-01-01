## DESCRIPTION

*r.geodetector* implements the Geodetector family of statistics
  (Wang and Xu, 2017) for GRASS raster maps. It measures spatial
  stratified heterogeneity of a response raster *Y* and attributes it to
  explanatory factor rasters *X1, X2, ...* through four detectors:

  * **factor detector**: the q-statistic of each factor, with an F-test of
    significance;
  * **interaction detector**: whether two factors act independently,
    reinforce, or weaken each other when their strata are combined;
  * **risk detector**: pairwise Welch t-tests between stratum means of *Y*
    for each factor, with multiple-testing adjustment;
  * **ecological detector**: pairwise F-tests comparing the explanatory
    power of two factors.

The q-statistic is defined as

```text
q = 1 - SSW / SST = 1 - sum_h(N_h * sigma_h^2) / (N * sigma^2)
```

where *h* indexes the strata of a factor, *N_h* and *N* are the number of
co-valid cells in stratum *h* and in the whole region, and *sigma_h^2* and
*sigma^2* are the population variances of *Y*. A value of `0` indicates no
explanatory power and `1` indicates perfect stratification.

Parameter **response** is the raster map holding *Y* (integer or
floating-point). Parameter **factors** is a comma-separated list of raster
maps holding the candidate drivers. All input rasters are evaluated on the
same set of cells: cells that are NULL in **response** or in any required
stratum are excluded (inner join), so every detector uses an identical
sample size.

## NOTES

### Streaming computation and GRASS integration

The module reads co-valid cell values through the native
*r.stats* module in row-wise streaming mode. Memory use scales with the
number of strata rather than with the number of raster cells, allowing
large rasters to be processed without loading full maps into Python.
Moments are accumulated with Welford's online algorithm and combined with
Chan's parallel formula to avoid catastrophic cancellation.

The current computational region (*g.region*) and any active raster mask
(*r.mask*) are respected. The module never changes the region or the
global mask. Temporary stratum rasters are created in the current mapset
with unique names and removed on exit. All output maps are written to the
current mapset.

### Discretization

Geodetector requires categorical explanatory variables. Integer factor
rasters can be used directly with **method**=`categorical`. Continuous
factors are discretized with **classes** strata by one of the following
methods: `quantile`, `equal`, `natural` (Fisher-Jenks dynamic
programming), `geometric` (strictly positive values only), or `stddev`.
Custom upper bounds can be supplied with **breaks**: one semicolon-separated
group per factor, with groups separated by a pipe, for example
`breaks="10;20;30|0.4;0.8"`.

The default **method**=`auto` implements the optimal-parameter
Geodetector approach: for every candidate method and class count from `2`
to **classes**, it evaluates the resulting q-statistic and selects the
stratification minimizing a parsimony score

```text
score = N * ln(1 - q) + L * ln(N)
```

where *L* is the number of strata. Integer factors with at most **classes**
distinct categories are also evaluated without discretization. This score
balances explanatory gain against model complexity and reduces the risk of
overfitting from excessive classes. Automatic selection requires one raster
scan per candidate; use an explicit method to reduce runtime on large
rasters.

Breakpoints are derived from a fixed-seed reservoir sample of at most
`100000` cells; the Fisher-Jenks method uses at most `1000` sample values
because its dynamic program is quadratic in the number of points.
When a stratum has fewer than **min_strata_n** cells it is flagged in the
CSV details column as `low_support_strata` (and skipped by `auto`).

### Significance tests

Parameter **test** selects the test applied to q:

* `central` (default): *F = (N - L)/(L - 1) * q/(1 - q)* compared against
  the central *F(L - 1, N - L)* distribution;
* `noncentral`: the non-central F-test of Wang and Xu (2017), whose
  non-centrality parameter is
  `lambda = (1 / sigma^2) * [sum_h(N_h * Ybar_h^2) - (1/N) *
  (sum_h(N_h * Ybar_h))^2] = N * q`. The tail probability is computed as a
  Poisson mixture of central F distributions, with summation centered on
  the mode of the Poisson weights so that large *N* remains stable;
* `none`: no p-value is computed.

Risk detector comparisons use Welch's two-sided t-test with
Welch-Satterthwaite degrees of freedom. Parameter **padjust** applies
`holm` (default), `bonferroni`, or `none` correction separately within
each factor's set of pairwise comparisons.

Ecological detector tests use
`F = N1 * (N2 - 1) * SSW1 / (N2 * (N1 - 1) * SSW2)` with
`df = (N1 - 1, N2 - 1)` and a two-sided p-value.

Interaction detector classification follows the five categories of
Wang and Xu (2017), comparing `q(X1 and X2)` with `q(X1)`, `q(X2)`,
`max(q1, q2)`, and `q1 + q2`: `nonlinear weaken`,
`single-factor nonlinear weaken`, `independent`, `bi-factor enhance`, and
`nonlinear enhance`. Comparisons use a relative tolerance of `1e-9`;
boundary cases are marked with `boundary=True` in CSV/JSON output.

### Output and risk raster

Parameter **format** selects `csv` (a single tidy table with a `detector`
column and a `details` column of semicolon-separated key-value pairs),
`json` (nested detector arrays plus settings), or `markdown` (human-readable
report). If **output** is omitted the report is written to standard output.
The summary of q-values is written to the GRASS message log unless the
**-s** flag is given.

If **risk_raster** is specified, the module writes a raster containing the
mean of *Y* in each stratum of the factor with the highest q-value.
Cells that are NULL in the response or in the stratum map remain NULL.
As with any output map, an existing map is only replaced when `--overwrite`
is given.

## EXAMPLES

Using the North Carolina sample dataset, analyze the spatial
heterogeneity of elevation against geology, soil type, and slope:

```sh
g.region raster=elevation -p
r.slope.aspect elevation=elevation slope=slope

r.geodetector response=elevation \
    factors=geology,soil,slope \
    method=auto classes=6 \
    format=markdown output=geodetector_report.md
```

Compute only the factor and interaction detectors with the non-central
F-test, and save a risk raster:

```sh
r.geodetector response=elevation factors=geology,soil,landuse \
    method=categorical test=noncentral \
    detectors=factor,interaction \
    format=csv output=geodetector.csv \
    risk_raster=elevation_risk
```

Supply explicit breakpoints for two continuous factors from a prepared
export and use Bonferroni correction for the risk detector:

```sh
r.geodetector response=ndvi factors=rainfall,temperature \
    method=custom breaks="400;800;1200|10;15;20" \
    padjust=bonferroni format=json output=ndvi_geodetector.json
```

Reproducible synthetic example on a small XY project (no external data
required):

```sh
g.region n=10 s=0 e=10 w=0 res=1
r.mapcalc "Y = row() + col()"
r.mapcalc "X1 = if(row() <= 5, 1, 2)"
r.mapcalc "X2 = if(col() <= 5, 10, 20)"
r.geodetector response=Y factors=X1,X2 method=categorical format=csv
```

In this example `q(X1) = q(X2) = 0.378788` and
`q(X1 and X2) = 0.757576 = q(X1) + q(X2)`, so the two factors are
classified as `independent`.

## REFERENCES

* Wang, J., Xu, C. (2017). Geodetector: Principle and prospective.
  *Acta Geographica Sinica*, 72(1), 116-134.
  DOI: 10.11821/dlxb201701010
* Wang, J., Christakos, G., Hu, M. (2010). Modeling spatial means of
  surfaces with stratified non-homogeneity. *International Journal of
  Geographical Information Science*, 24(11), 1609-1624.
* Xu, C., Wang, J. (2016). Modeling temporal and spatial variations of
  house prices with spatial stratification heterogeneity. In: *Progress
  of Geoinformatics*.

## SEE ALSO

*[g.region](g.region.md), [r.mask](r.mask.md), [r.mapcalc](r.mapcalc.md),
[r.stats](r.stats.md), [r.univar](r.univar.md)*

## AUTHORS

沙漏 <2671285532@qq.com>
