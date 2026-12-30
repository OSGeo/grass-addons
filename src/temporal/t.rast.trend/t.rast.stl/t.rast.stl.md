## DESCRIPTION

t.rast.stl extracts a time series from a space-time raster dataset (STRDS),
either at a single user-selected point or as the mean or median value within a
user-selected area. Next, it carries out a **STL** (Seasonal-Trend decomposition
using LOESS) analysis and produces a multi-panel plot of the observed series
together with its *trend*, *seasonal* and *residual* (remainder) components.
Optionally, one or more trend regressions can be fitted to the deseasonalized
series and drawn on the trend panel, including an ordinary least-squares (OLS)
line, a robust Theil-Sen line, and/or a Generalized Additive Model (GAM) curve,
shape-constrained (monotone) by default.

The module accepts strds with absolute (calendar-dated) or relative
(integer-stepped) time. For a point (**coordinates**) it samples the pixel value
at every registered timestep. For an area (**zone** or **raster**) it takes for
each registered step the average or median value of all the pixels in the area.
The resulting series is regularized onto an evenly, user-defined, spaced time
axis, and then run through
[statsmodels.tsa.seasonal.STL](https://www.statsmodels.org/stable/generated/statsmodels.tsa.seasonal.STL.html).

### About STL

Environmental time series of e.g., a vegetation index, land surface temperature,
snow cover, or soil moisture, are normally composed of:

- A repeating **seasonal** pattern, e.g. vegetation greening up every spring and
  senescing every autumn;
- A slower **trend**, e.g. a multi-year changes such as recovery after a
  disturbance, or climate change;
- Short-term **residual** variation that is left over once season and trend are
  removed. These include normal day-to-day variation, sensor noise, residual
  cloud contamination, or one-off events such as a fire or a flood.

STL is a procedure that separates these three temporal patterns. It models the
observed value at each date as `observed = trend + seasonal + residual`.

It estimates the trend and seasonal patterns by repeatedly fitting **LOESS**
(LOcally Estimated Scatterplot Smoothing) curves. These are flexible local
regressions that do not assume a fixed global functional shape. STL is robust,
handles long seasonal cycles, and (in its robust variant) can down-weight
outliers such as undetected clouds.

The module can be run with default settings to explore patterns. The minimum
input is the strds and point coordinates. If the maps in the strds are not
regularly spaced, you will need to provide the required frequency as well. For
more information about this parameter and other fine-tune options, see the next
section.

### Sampling area

The series is sampled either at a single point (**coordinates**) or pooled over
an area, defined either by a vector map (**zone**) or a raster map (**raster**).
These three options are mutually exclusive.

**coordinates=east,north** defines the point, always in the coordinate system of
the current GRASS project. When the module dialog is launched from within the
GRASS GUI, the coordinates field can also be filled by clicking a location in
the map display (when launched from the terminal, clicking a location will not
work).

**zone** is a vector map (points, lines or polygons) defining the sampling area.
All of its features are rasterized and pooled into a single sample.

**raster** is a raster map defining the sampling area: every *non-null* cell is
pooled into a single sample, the raster counterpart of **zone**. The map can be
of any type (CELL, FCELL or DCELL).

The module respects the *current computational region*'s resolution. Set the
region with *[g.region](g.region.md)* before running if needed. The point, or at
least part of the zone or raster, must fall inside the current region.

With **zone** or **raster**, the per-timestep pixel values within the area are
summarized by **statistic**: `mean` (the default), `median`, `min`, `max` or
`percentile`. `percentile` requires **percentile_value** (0-100). Note that
`median` and `percentile` require *t.rast.univar*'s extended-statistics mode,
which can require a lot of memory if used with large rasters.

The **-d** flag additionally shades a band around the Observed series showing
the spread of pixel values at each timestep: ±1 standard deviation for `mean`,
or the interquartile range (25th-75th percentile) for `median`. It is only valid
with `statistic=mean` or `statistic=median`. Gaps in the band (missing
timesteps, or dates excluded by **temporal_outliers**) are always filled by
linear interpolation, regardless of the **interpolation** option, so a
curvature-fitting method chosen for the series itself cannot overshoot and push
the band past the actual local range.

A standard deviation or interquartile range estimated from very few pixels is
unreliable and can spike far past the genuine spread, typically on a
near-total-cloud timestep where only a handful of pixels survive. **min_pixels**
guards against this: at timesteps with fewer non-null pixels than this, the band
is left out there too and filled the same way as any other gap.

### Comparing two datasets

A second space-time raster dataset can be supplied with **strds2**. When given,
the full analysis (regularization, STL decomposition and trend regression) is
run on both datasets and the two are drawn together on the same four panels
(Observed, Trend, Seasonal, Residual).

By default, the first dataset is plotted against the left y-axis and the second
against its own twin right y-axis on each panel, so two quantities with very
different units or ranges (for example, temperature and precipitation) can be
compared on a shared time axis. The two series are distinguished by color, with
the y-axis tick numbers colored to match and a single legend in the Observed
panel naming each dataset. But, when the two datasets are in comparable units,
the **-y** flag forces them onto a single common y-axis range per panel, making
the values directly comparable. This flag has no effect unless **strds2** is
given.

The trend regression lines requested with **-o**, **-s** and **-g** are drawn on
the Trend panel for both datasets. Each dataset's regression lines use a color
family matching its series, while different line styles are used for the
different regression types (OLS dashed, Theil-Sen dash-dot, GAM dotted). The
**-t** flag adds the slope/R²/*p* statistics to it. The full statistics for each
dataset are always printed to the terminal regardless.

The series line colors can be set with **color** (for **strds**) and **color2**
(for **strds2**). Each accepts a standard GRASS color name (such as `blue` or
`aqua`), an `R:G:B` triplet with each component in 0-255 (such as `0:0:255`),
hex code (`#1f77b4`) or a `tab:` name. The trend regression lines for a dataset
are drawn in a darker family derived from its series color. In the
single-dataset case **color** sets the series color while the OLS/Theil-Sen/GAM
lines keep their default (red/green/purple).

Both datasets must share the same temporal type (both absolute or both
relative). The second series is extracted at the same point and regularized with
the same **frequency**/**step** and **interpolation** settings as the first.

### Absolute vs. relative time

The tool handles both temporal types of strds. For **absolute-time** datasets
the x-axis of the plot is labelled with dates. For **relative-time** datasets
the x-axis is labelled "Time step".

### Regularization

STL requires an evenly spaced, gap-free series. The series is therefore
resampled onto a regular axis and any gaps are then filled in. Four options
control this:

**frequency** sets the spacing of the regular axis for absolute-time datasets.
It is a [pandas offset
alias](https://pandas.pydata.org/docs/user_guide/timeseries.html#time-span-representation).
Common choices are `D` (daily), `W` (weekly), `MS` (month start), or e.g., `16D`
for a 16-day composite series. For absolute-time datasets that are already
regularly spaced, **frequency** may be omitted, and the spacing is inferred. For
irregular data, you should set it explicitly to fit the desired / intended
spacing.

**step** sets the spacing for relative-time datasets, as an integer in the
dataset's own time unit (**frequency** is ignored for relative-time datasets).
If **step** is omitted, the dataset granularity reported by `t.info` is used,
and the extent of the regular axis is taken from the data. Observations that do
not fall on a grid node are snapped to the nearest node (with a warning), and
two observations landing on the same node are averaged.

**interpolation** chooses how gaps left after resampling are filled. The default
is a `linear` interpolation. If gaps are uneven, you might want to use the
`time` option, which takes into account the actual time distance between
observations. For the other options, `nearest`, `pchip`, `akima`, `cubic`,
`quadratic`, `spline` and `polynomial`, see the manual page of the Pandas
[Series.interpolate](https://pandas.pydata.org/docs/reference/api/pandas.Series.interpolate.html)
function, which this module uses for the gap filling.

Only gaps between observations are filled. Steps before the first and after the
last observation, e.g., when the dataset starts or ends with NULL maps, are left
out, so the series used covers the observed period only. The module reports the
number of left-out steps, the number of interpolated steps, and the length of
the longest gap. A warning is given when a gap spans one seasonal period or
more, as the seasonal component over that gap is then interpolated rather than
observed. **max_gap** sets the longest run of consecutive missing steps that may
be interpolated; a longer gap stops the module with the dates of that gap. By
default, gaps of any length are interpolated.

You will normally want to make sure the **frequency** (or **step**) matches the
real sampling of your data. If these are not matching, your data will be
resampled. For example, setting data that is actually 16-day composites to `D`
(daily) will create many interpolated points and smoothen the data series.

**temporal_outliers** (and **temporal_outliers2** for `strds2`) detects and
excludes short-lived spikes and dips before the analysis. It takes
`threshold,window`: **threshold** is the minimum size of an excursion, in the
data's own units (e.g., 0.3 NDVI units), and **window** the longest time it may
last (calendar days for absolute-time data, time steps for relative-time data).

Dips are found by following the series in time while keeping track of the
highest value reached so far (the running peak). Once the series falls below
that peak, the following observations belong to a possible dip, until the series
comes back to within half the **threshold** of the peak. If it comes back within
**window** of the peak, and the lowest value in between is at least
**threshold** below the peak, the observations between the peak and the return
are excluded. Shallower dips are kept. A drop that does not come back within
**window**, or that is still open at the end of the series, is kept as a
possibly genuine, sustained change, and the running peak starts again from
there. Spikes are found in the same way, with a running trough.

Excluded observations are treated as missing and always filled by linear
interpolation in time (regardless of **interpolation**, which governs the other
gaps) before STL decomposition and trend regression. An excursion can span many
steps, and a curvature-fitting method bridging a gap that wide can overshoot
past either neighbor, replacing the outlier with a different, possibly larger
artefact. Excluded observations are shown as lighter-colored markers in the
Observed panel, unless **-e** is given, in which case the markers are left out
and the Observed panel's y-axis autoscales to the gap-filled series alone,
rather than being stretched to also fit the excluded values. The excluded
outliers are also excluded when computing the pixel-value spread band (**-d**).

The option to exclude outliers can help to identify potential data artefacts,
such as cloud contamination or sensor errors, that STL's robust fitting (**-r**)
and the Theil-Sen trend estimator (**-s**) may not adequately handle. However,
use it with caution. Rapid changes can also be genuine, and removing
observations can affect estimated trends and their statistical significance,
particularly in short time series. Choose the **threshold** and **window** based
on the expected behavior of the data, not to obtain a particular result. Avoid
introducing bias or *p-hacking*.

### Decomposition (STL)

The decomposition wraps `statsmodels.tsa.seasonal.STL`. Its most important
parameter is **period**, which is tied to the regularized frequency (or, for
relative-time data, the step / granularity). It is the number of observations in
one full seasonal cycle. For example, 12 for monthly data, 23 for a 16-day
composite series (≈ 365 / 16), or 365 for daily data with an annual cycle. If
**period** is not given, it is estimated from the resampled frequency (or, for
relative-time data, the dataset granularity): an annual cycle for daily and
longer steps, and a daily cycle for hourly and shorter steps (e.g., 24 for
hourly data). Set it explicitly whenever you are unsure the inference will be
right, or when your cycle is different.

The remaining STL options fine-tune the LOESS smoothers. For users familiar with
[R's stl()](https://stat.ethz.ch/R-manual/R-devel/library/stats/html/stl.html)
function, many of these parameters are similar or identical, although the
defaults may differ.

**seasonal**: length of the seasonal smoother (odd integer ≥ 7). Smaller values
let the seasonal shape change quickly from cycle to cycle; larger values force a
more stable, near-constant season. The equivalent parameter in R's stl()
function is `s.window`.

**trend**: length of the trend smoother (odd integer). Larger values give a
smoother, stiffer trend that ignores short wiggles; smaller values let the trend
bend more. If left empty, statsmodels derives a default from the period and
seasonal window. The equivalent parameter in R's stl() function is `t.window`.

**low_pass**: length of the low-pass smoother (odd integer ≥ 3). This is an
internal step separating season from trend. The default (the smallest odd number
larger than **period**) is almost always fine. The equivalent parameter in R's
stl() function is `l.window`.

**seasonal_degree**, **trend_degree**, **low_pass_degree**: the degree of the
local polynomial each LOESS uses (0 = locally constant, 1 = locally linear).
statsmodels defaults to 1. R's `stl()` also uses 1 for the trend (`t.degree`)
and low-pass (`l.degree`) smoothers, but 0 for the seasonal smoother
(`s.degree`).

**seasonal_jump**, **trend_jump**, **low_pass_jump**: control the trade-off
between speed and accuracy. The LOESS is evaluated every jump observations and
interpolated in between. With 1 (the default), the LOESS is evaluated at every
point, which is the most exact.

**-r** (robust flag): turns on robust fitting, which iteratively down-weights
outliers. This is worth enabling when residual cloud or sensor spikes are
distorting the fit.

### Seasonal amplitude envelope

The **seasonal_envelope** option draws a rolling envelope of the seasonal
component on the Seasonal panel: a moving window one seasonal **period** wide,
centered on each point, tracks the local extremes of the seasonal cycle. It can
be used to show a decrease or increase in the amplitude over time (for example,
a vegetation index whose greening/senescence amplitude strengthens or dampens
across years).

The value is the fraction trimmed off each end of the window before taking the
envelope: `seasonal_envelope=0` uses the plain min/max of the window, while e.g.
`seasonal_envelope=0.1` uses its 10th/90th percentile instead, so that one
unusually extreme cycle doesn't dominate the envelope. A window that doesn't
fully fit (the first/last half-period of the series) is left as a gap rather
than computed from a partial window.

With **csv**, the envelope is written as `seasonal_lower`/`seasonal_upper`
columns.

### Trend lines

The tool can quantify the long-term change by fitting regressions to the
**deseasonalized observed** series and drawing them on the trend panel. The
deseasonalized series is `trend + residual`, which is equivalent to
`observed - seasonal`.

Three fits are available. The first is an ordinary least-squares (OLS) line,
reported with its **slope** and **R²**. The second is a robust Theil-Sen line
(SciPy's
[theilslopes](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.theilslopes.html)),
reported with its slope and a monotonic-trend *p*-value from Kendall's
rank-correlation test (SciPy's
[kendalltau](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.kendalltau.html)).
This option is more resistant to outliers and does not assume normal residuals.

The **mk_test** option offers alternative methods that correct for serial
autocorrelation, computed with the
[pymannkendall](https://github.com/mmhs013/pyMannKendall) package:

- `kendall` (default): Kendall's rank correlation test (SciPy), no correction
  for autocorrelation;
- `hamed_rao`: the Hamed–Rao modified test, which inflates the variance of the
  test statistic based on the significant autocorrelation lags of the ranks of
  the detrended series;
- `yue_wang`: the Yue–Wang modified test, a similar variance correction based on
  the autocorrelation of the detrended series;
- `prewhiten`: the test applied to the pre-whitened series, i.e., with the lag-1
  autocorrelation removed.

The variants only change the Mann-Kendall tau and *p*-value; the Theil-Sen slope
is the same. For these variants, tau is pymannkendall's estimate (the
Mann-Kendall *S* statistic divided by the number of pairs), which for the
pre-whitening variant is computed on the pre-whitened series. It can therefore
differ from the default tau. The OLS *p*-value is never corrected for
autocorrelation.

The third fit, enabled with **-g**, is a **Generalized Additive Model** fitted
with [pyGAM](https://pygam.readthedocs.io/). This gives you a smooth, flexible
curve. By default it is shape-constrained to a monotone curve that never
reverses direction; the **gam_direction** option sets the constraint direction:
`increasing`, `decreasing`, `auto` (the default, which picks the direction from
the sign of the Theil-Sen slope), or `none`, which fits an unconstrained curve
free to change direction. For the latter, smoothing is chosen by
cross-validation. The GAM is summarized by its **net change** (fitted value at
the last point minus the first, over the fitted span) and the **explained
deviance**. Note that for an unconstrained (`none`) fit, net change describes
only the overall shift between the endpoints, not the shape of the curve in
between. The **-b** flag additionally shades the GAM's 95% confidence band.

Which line(s) appear on the trend panel is controlled by flags: **-o** draws the
OLS line, **-s** draws the Theil-Sen line, and **-g** draws a GAM curve (see
below). The **-t** flag adds the trend-line statistics (slope, R², Mann-Kendall
*p*-value, and GAM net change) to the legend. The statistics are always printed
to the terminal regardless of this flag.

The OLS and Theil-Sen slopes are reported as a change per time unit, set with
**slope_unit**. The default, `auto`, picks the largest of day, week, month and
year that the series spans at least three times, so a multi-year series is
reported per year. Set `day`, `week`, `month` or `year` to choose the unit
yourself, or `step` to report the change per observation of the regularized
series, i.e., per step of the chosen **frequency** (absolute series) or **step**
(relative series), e.g., per 16-day step for a 16D series. For a relative-time
series, the calendar units are only available when its time unit is days, weeks,
months or years. Otherwise, the slopes are reported per step. The GAM net change
is the total change over the fitted span, in the units of the data.

The STL trend LOESS has to **extrapolate** at both ends of the series because,
near the boundaries, it can only use data from one side. The corresponding ends
of the deseasonalized series are therefore the least reliable and can
disproportionately influence the fitted regressions. The **trend_trim** option
reduces this edge effect by dropping a portion of each end before fitting. The
same trim is applied to all three fits (OLS, Theil-Sen and GAM) so they describe
the same span. The trimming amount is specified as a fraction of the effective
trend window:

- `none` (default) uses the whole series;
- `0.1` / `0.25` remove only the outermost, most biased points;
- `0.5` removes the entire theoretically-extrapolated zone (about half the trend
  window at each end);
- `1` is the most conservative.

If you see a fitted line or curve being pulled by an upswing or downswing right
at the edge of the plot, increasing **trend_trim** is the appropriate fix.

### Trend breakpoints

A single OLS/Theil-Sen slope over the whole series averages away a real turning
point, such as a rise, a decline, or a renewed rise. The **breakpoints** option
splits the OLS/Theil-Sen fit into separate segments instead: one or more dates
(absolute-time) or time steps (relative-time), each starting a new segment, with
the series' own start and end as the outer boundaries. Each segment is reported
with its date (or step) range and its own slope/R²/*p*, and drawn as a separate
line, numbered in the plot legend. With **csv** also given, these results are
written to a companion CSV file (see **csv** below). The GAM curve (**-g**) is
still fitted on the whole series. Combine **breakpoints** with matching
**vlines** values to also mark them on the plot. A segment left with too few
observations after trimming (fewer than 4) is rejected with an error naming it.

### Vertical reference lines

The **vlines** option draws one or more dashed vertical reference lines across
every panel. This can be used to mark, for example, a known event (a fire,
flood, land-use change, or similar) against the decomposition. Give one or more
dates (*vlines=2019-08-15*) for absolute-time **strds**, or one or more integer
time steps for relative-time **strds**; separate multiple values with commas
(*vlines=2015-01-01,2019-08-15*). Optional text labels for each line can be
given with **vlines_labels**, in the same order and count as **vlines**
(*vlines_labels=Fire,Flood*); they are shown above the top panel.

### Output

By default the multi-panel plot is shown in an interactive window. If **output**
is given, the plot is instead saved to that file. The image format is taken from
the file extension (`.png`, `.pdf`, `.svg`, ...). Plot appearance is controlled
by **dpi** (resolution, default 300) and **plot_dimensions** (width,height in
inches). The **style** option applies a Matplotlib
[style sheet](https://matplotlib.org/stable/gallery/style_sheets/style_sheets_reference.html)
to the plot, e.g. *style=ggplot*. It also accepts the path to a custom
[.mplstyle file](https://matplotlib.org/stable/tutorials/introductory/customizing.html#defining-your-own-style).

The **plots** option selects which of the four panels (observed, trend,
seasonal, residual) are drawn. By default all four are shown; list a subset to
leave the others out, for example, *plots=observed,trend* to draw only the
observed series and its trend. At least one panel is required. The trend
regression lines (**-o**, **-s**, **-g**) are only drawn when the trend panel is
included. When **plot_dimensions** is not set, the default figure height scales
with the number of selected panels (about 2 inches each, so the full four-panel
figure is 8x8 inches).

The **backend** option selects the matplotlib rendering backend. You rarely need
it: `Agg` is chosen automatically when writing to a file, and `WXAgg` (an
interactive window) when no output file is given. Override it only if your
system needs a different interactive backend (e.g. `TkAgg`, `Qt5Agg`).

The **csv** option additionally writes the observed, trend, seasonal and
residual components per date, so they can be replotted or analysed in your
software tool of choice. It has one row per dataset and date, with the dataset
name in the `strds` column, so with **strds2** both datasets are in the same
file. The `interpolated` column is 1 where the date had no observation and the
value was interpolated, and 0 otherwise. With **zone** or **raster** and **-d**,
the dispersion band is included too: a `sd` column for `statistic=mean`, or
`first_quartile`/`third_quartile` columns for `statistic=median`. With
**seasonal_envelope**, the seasonal amplitude envelope is included as
`seasonal_lower`/`seasonal_upper` columns.

When **breakpoints** is also given, the trend regression of each segment is
written to a second CSV file alongside **csv**, named after it with
`_segment` appended before the extension (*csv=out.csv* writes
`out_segment.csv`). It has one row per dataset and segment: the dataset
(`strds`), the segment number, the first and last date of the regression
(`start`, `end`), the number of observations (`n_obs`), and the same statistics
as the **vector** attributes, except the GAM.

The **vector** option creates a point vector layer carrying the whole-series
trend regression results (OLS slope, R², *p*-value, Theil-Sen slope,
Mann-Kendall tau and *p*-value, the **mk_test** variant used, and the slope
unit) as attributes. When a GAM was fitted (**-g**), its net change and
explained deviance are stored as well. There is one point per dataset, with the
dataset name in the `strds` column: category 1 for **strds** and 2 for
**strds2**. With **coordinates** the points are at the selected location; with
**zone** or **raster** they are placed at the center of the zone's or raster's
bounding box.

### Subsetting and performance

The **where** option accepts a temporal WHERE clause (as used by other `t.*`
modules) to restrict the analysis to a subset of timestamps, for example a
particular range of years.

The **nprocs** option sets the number of parallel processes used during
sampling: by *[t.rast.what](t.rast.what.md)* for a point (**coordinates**), or
by *[t.rast.univar](t.rast.univar.md)*'s zonal extraction for an area (**zone**
or **raster**).

### Acknowledgement

This tool was developed for the
[Save the tiger! Save the Grasslands! Save the Water!](https://savethetiger.nl/)
project, funded by the Dutch Research Council (NWO) under award
<https://doi.org/10.61686/UYHYF97856>.

## NOTES

This addon requires the following Python packages:

- **pandas** builds the time-indexed series, resamples it onto the regular axis
  (`Series.resample`) and fills gaps (`Series.interpolate`).
- **statsmodels** performs the STL decomposition
  ([statsmodels.tsa.seasonal.STL](https://www.statsmodels.org/stable/generated/statsmodels.tsa.seasonal.STL.html)),
  splitting the series into trend, seasonal and residual components.
- **scipy** fits the trend regressions: the OLS line
  ([scipy.stats.linregress](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.linregress.html)),
  the robust Theil-Sen line
  ([scipy.stats.theilslopes](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.theilslopes.html)),
  and the monotonic-trend *p*-value from Kendall's rank correlation
  ([scipy.stats.kendalltau](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.kendalltau.html)).
- **pygam** fits the optional GAM curve, by default shape-constrained
  (monotone)
  ([LinearGAM](https://pygam.readthedocs.io/en/latest/reference/_autosummary/pygam.pygam.LinearGAM.html)).
- **pymannkendall** computes the optional autocorrelation-corrected Mann-Kendall
  tests selected with **mk_test**
  ([pymannkendall](https://github.com/mmhs013/pymannkendall)).
- **numpy** provides the array operations underlying the above, and
  **matplotlib** renders the multi-panel plot.

They are all pip-installable, e.g.

```sh
pip install numpy pandas scipy matplotlib statsmodels
```

If a dependency is missing, the module exits with a message indicating which
package to install. Exceptions are *pygam* and *pymannkendall*, which are
optional dependencies (`pip install pygam pymannkendall`). *pygam* is imported
only when **-g** is used, and *pymannkendall* only when **mk_test** is set to
another value than `kendall`, so the rest of the module works without them.

## EXAMPLES

The examples use the North Carolina mapset with climatic data time series
(nc_climate_spm_2000_2012), which you can download from the
[GRASS sample data](https://grass.osgeo.org/download/data/) page.

### Data preparation

The following is borrowed from the
[NSCU-Geoforall](https://ncsu-geoforall-lab.github.io/grass-temporal-workshop/)
tutorial. We create temporal datasets, which serve as containers for the time
series. First step is to create empty datasets of type strds (space-time raster
dataset). Note, that we use absolute time.

```sh
t.create output=tempmean type=strds temporaltype=absolute \
title="Average temperature" description="Monthly temperature average in NC [deg C]"
```

Now we register raster maps into the space-time raster datasets we just created.
We use `g.list` to list separately temperature and precipitation maps. Note that
`g.list` lists maps alphabetically, which in this case orders the maps
chronologically, which is what we need. Using backticks to pass the maps directly
to t.register

```sh
t.register -i input=tempmean type=raster start=2000-01-01 increment="1 months"
maps=`g.list type=raster pattern="*tempmean" separator=comma --quiet`
```

### Decompose monthly temperature series

Decompose the monthly temperature series at a point and save the outcome as PNG:

```sh
g.region raster=2000_01_tempmean -p

t.rast.stl strds=tempmean coordinates=636000,221000 output=t_rast_stl_02.png
```

Resulting image:

![Decomposed monthly temperature series for location 636000,221000](t_rast_stl_01.png)

### Fine tune

The trend line shows inter-annual variation, with the years 2002, 2007 and 2012
being warmer than the surrounding years. To emphasize the longer term trend
rather than the inter-annual swings, set trend= to something larger. For
example, set the trend to 85.

```sh
t.rast.stl strds=tempmean coordinates=636000,221000 trend=85 output=t_rast_stl_02.png
```

Resulting image:

![Decomposed monthly temperature series for location 636000,221000, with trend set at 85.](t_rast_stl_02.png)

### Add linear trend lines

The previous result suggests a steady increase in temperatures between 2000 and
2012. To further explore this, the OLS and Theil-Sen trend lines can be added
with **-o** and **-s**, and the **-t** flag shows their statistics in the legend.

```sh
t.rast.stl -ost strds=tempmean coordinates=636000,221000 \
output=t_rast_stl_03.png
```

Resulting image:

![Decomposed monthly temperature series for location 636000,221000, with OLS and Theil-Sen trend lines.](t_rast_stl_03.png)

### Choose the slope reporting unit

By default the reported OLS and Theil-Sen slopes are expressed per a calendar
unit chosen automatically from the series span (here, with a multi-year monthly
series, per year). Use **slope_unit** to force a specific unit, for example to
report the warming rate per year explicitly, or per month to match the sampling:

```sh
t.rast.stl -ost strds=tempmean coordinates=636000,221000 slope_unit=month \
output=t_rast_stl_04.png
```

Resulting image:

![Decomposed monthly temperature series for location 636000,221000, with OLS and Theil-Sen trend lines. Slopes are expressed as change per month.](t_rast_stl_04.png)

Note, the fitted lines on the plot are identical regardless of **slope_unit**;
only the slope numbers in the legend (shown with **-t**) and the terminal report
change.

### Add a monotone GAM trend curve

Where a one-directional change is expected, a shape-constrained GAM curve can
summarise the trajectory. The **-g** flag adds it (with **-b** to shade its 95%
confidence band); the direction is chosen automatically from the Theil-Sen slope
unless **gam_direction** is set. Drop the outer values before fitting the trend
lines seting `trend_trim=0.25`.

```sh
t.rast.stl -sgb strds=tempmean coordinates=636000,221000 trend_trim=0.25 \
output=t_rast_stl_05.png
```

Resulting image:

![Decomposed monthly temperature series for location 636000,221000, with Theil-Sen and GAM trend line.](t_rast_stl_05.png)

The trend regressions, including the GAM, are fitted on the deseasonalized
series (`trend + residual`), so the confidence band reflects the genuine
short-term scatter. Keep in mind that, by default, the reported *p*-values do
not account for serial autocorrelation (see the note on significance above).

When the trajectory is not expected to be one-directional, set
`gam_direction=none` to drop the monotonicity constraint and let the curve
follow reversals in the data:

```sh
t.rast.stl -gb strds=tempmean coordinates=636000,221000 gam_direction=none \
output=t_rast_stl_05b.png
```

### Mark known events with vertical reference lines

Use **vlines** (with **vlines_labels**) to mark one or more known dates, such as
a land-use change or extreme event, across all panels:

```sh
t.rast.stl strds=tempmean coordinates=636000,221000 \
vlines=2007-01-01,2012-01-01 vlines_labels="Warm 2007,Warm 2012" \
output=t_rast_stl_vlines.png
```

This draws a dashed vertical line at each date on every panel, labelled at the
top. Dates can be given without labels (*vlines=2007-01-01,2012-01-01*); for a
relative-time strds, give integer time steps instead of dates.

### Sample over an area instead of a point

Instead of a single point, pass a vector map with **zone** to pool pixels over
an area. For example, a county boundary polygon:

```sh
t.rast.stl strds=tempmean zone=county_boundary -d output=t_rast_stl_zone.png
```

This decomposes the mean temperature across the whole polygon, and (with **-d**)
shades a ±1 SD band on the Observed panel showing how much the pixel values
within the county varied at each timestep. For a statistic more resistant to
outlier pixels, use `statistic=median` instead (the **-d** band then becomes the
interquartile range); keep in mind this requires t.rast.univar's
extended-statistics mode, which is more memory-intensive on large rasters than
the `mean` default. `statistic=min`, `max` or `percentile` (with
**percentile_value**) are also available, but **-d** is not meaningful with them
and is rejected.

A raster map can be used the same way with **raster**, pooling over its non-null
cells instead of a vector map's features. For example, a forest mask (1 inside
the forest, null outside):

```sh
t.rast.stl strds=tempmean raster=forest_mask -d output=t_rast_stl_raster.png
```

### Compare two datasets

Supply a second strds with **strds2** to decompose and analyze it alongside the
first. Both are drawn on the same panels, the second on its own (right) y-axis
(here temperature against precipitation). Set the line colors with
**color**/**color2** (for example, comparing minimum and maximum temperature):

```sh
t.rast.stl -s strds=tempmean strds2=precip_sum coordinates=636000,221000 \
color=127:191:123 color2=#af8dc3 output=t_rast_stl_06.svg
```

Resulting image:

![Decomposed monthly temperature and rainfall series for location 636000,221000, with Theil-Sen trend line.](t_rast_stl_06.png)

And reported (excerpt) on the console:

```text
[tempmean] Trend (Theil-Sen / Mann-Kendall): slope=0.07793 /year, tau=0.156,
p=0.00389

[precip_sum] Trend (Theil-Sen / Mann-Kendall): slope=-0.07590 /year,
tau=-0.006, p=0.917
```

The trend lines are drawn for both datasets; their slopes and statistics are
printed to the terminal (prefixed with each dataset's name). Tip: write as a svg
file to make it easier to improve the plot, like placing legends, etc., manually
in e.g., Inkscape.

When the two datasets are in comparable units, add **-y** to put them on one
shared y-axis.

## SEE ALSO

*[t.rast.trend](t.rast.trend.md), [t.rast.stl.zonal](t.rast.stl.zonal.md),
[t.rast.line](t.rast.line.md),
[t.rast.what](t.rast.what.md),[t.rast.univar](t.rast.univar.md)*

## REFERENCES

- Cleveland, R. B., Cleveland, W. S., McRae, J. E., & Terpenning, I. (1990).
  STL: a seasonal-trend decomposition procedure based on loess. *Journal of
  Official Statistics*, 6, 3–73:
  [STL paper (PDF)](https://www.math.unm.edu/~lil/Stat581/STL.pdf).
- Dasari, N. (2025a). Time Series Forecasting Made Simple (Part 1):
  Decomposition and Baseline Models. *Towards Data Science*
  [Part I article](https://towardsdatascience.com/time-series-forecasting-made-simple-part-1-decomposition-baseline-models).
- Dasari, N. (2025b). Time Series Forecasting Made Simple (Part 2): Customizing
  Baseline Models. *Towards Data Science*
  [Part II article](https://towardsdatascience.com/time-series-forecasting-made-simple-part-2-customizing-baseline-models/).
- Hamed, K. H., & Rao, A. R. (1998). A modified Mann-Kendall trend test for
  autocorrelated data. *Journal of Hydrology*, 204(1–4), 182–196.
- Hussain, M. M., & Mahmud, I. (2019). pyMannKendall: a python package for non
  parametric Mann Kendall family of trend tests. *Journal of Open Source
  Software*, 4(39), 1556.
- Local regression. (2026). In *Wikipedia*
  [Wikipedia local regression article](https://en.wikipedia.org/wiki/Local_regression).
- Seabold, S., & Perktold, J. (2010). Statsmodels: Econometric and Statistical
  Modeling with Python. SciPy 2010.
  <https://doi.org/10.25080/Majora-92bf1922-011>
- Servén, D., & Brummitt, C. (2018). pyGAM: Generalized Additive Models in
  Python. *Zenodo*. [pyGAM documentation](https://pygam.readthedocs.io/).
- statsmodels. (2025). *Statsmodels* (Version 0.14.6) [Python]
  [statsmodels repository](https://github.com/statsmodels/statsmodels/).
- Virtanen, P., Gommers, R., Oliphant, T. E., Haberland, M., Reddy, T.,
  Cournapeau, D., Burovski, E., Peterson, P., Weckesser, W., Bright, J., Van Der
  Walt, S. J., Brett, M., Wilson, J., Millman, K. J., Mayorov, N., Nelson, A. R.
  J., Jones, E., Kern, R., Larson, E., … Vázquez-Baeza, Y. (2020). SciPy 1.0:
  Fundamental algorithms for scientific computing in Python. Nature Methods,
  17(3), 261–272. <https://doi.org/10.1038/s41592-019-0686-2>
- Yue, S., & Wang, C. Y. (2004). The Mann-Kendall test modified by effective
  sample size to detect trend in serially correlated hydrological series. *Water
  Resources Management*, 18(3), 201–218.

## AUTHOR

[Paulo van Breugel](https://ecodiv.earth),
[Innovative Biomonitoring](https://www.has.nl/en/research/professorships/innovative-bio-monitoring-professorship/)
and
[Climate-robust Landscapes](https://www.has.nl/en/research/professorships/climate-robust-landscapes-professorship/)
research groups at the [HAS green academy](https://has.nl)
