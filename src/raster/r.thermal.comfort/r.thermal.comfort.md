# r.thermal.comfort

## NAME

**r.thermal.comfort** - Computes outdoor thermal comfort (MRT, UTCI) and tree/shade
scenario delta UTCI from a DSM and meteorological data.

## KEYWORDS

raster, thermal comfort, UTCI, MRT, urban climate, solar radiation, scenario analysis

## SYNOPSIS

```bash
r.thermal.comfort [-c] dsm=name [landcover=name] [lst=name]
  temperature=float [temperature_map=name] relative_humidity=float
  [relative_humidity_map=name] wind_speed=float [wind_speed_map=name]
  date=string time=string output=name [mrt_output=name]
  [stress_output=name] [svf_output=name] [scenario_trees=name]
  [tree_height=float] [tree_albedo=float] [tree_lst_reduction=float]
  [delta_output=name] [shade_output=name] [scenario_utci_output=name]
  [albedo_table=string] [default_albedo=float] [obstacle_factor=float]
  [horizon_step=integer] [svf_method=string] [ndir=integer]
  [maxdistance=float] [bufferzone=float] [linke_value=float]
  [civil_time=float] [nprocs=integer] [--overwrite] [--help] [--verbose] [--quiet]
```

## DESCRIPTION

*r.thermal.comfort* is a GRASS GIS native raster module for urban outdoor thermal
comfort mapping. Starting from a digital surface model (DSM) containing buildings
and tree canopies plus meteorological conditions, it computes:

1. Terrain/obstacle horizon angles and sky view factor (SVF),
2. Instantaneous short-wave irradiance (beam, diffuse, reflected) with terrain
   and obstacle shading,
3. Mean radiant temperature (MRT),
4. Universal Thermal Climate Index (UTCI) and its 10-level thermal stress class,
5. Optionally, a tree/shade intervention scenario with delta UTCI (cooling)
   and newly shaded area.

The module uses only GRASS GIS core modules (`r.horizon`, `r.sun`, `r.mapcalc`,
`r.colors`, `r.info`, `g.region`, `g.proj`) and NumPy, which ships with GRASS
GIS. No additional pip packages are required at runtime.

The computational region and NULL mask are aligned to `dsm`; all outputs are
clipped to the DSM NULL mask.

## PARAMETERS

### Required

* **dsm** = *name*
    Digital surface model including buildings and tree canopies, in meters.
    1-2 m resolution is recommended for street-canyon scale studies.

* **temperature** = *float*
    Air temperature at 2 m above ground [deg C]. Can be overridden cell by cell
    with `temperature_map`.

* **relative_humidity** = *float*
    Relative humidity [%], 5-100. Can be overridden with `relative_humidity_map`.

* **wind_speed** = *float*
    Wind speed at 10 m height [m/s], following the UTCI standard. Can be
    overridden with `wind_speed_map`. No CFD is performed; a scalar or raster
    wind field is prescribed directly.

* **date** = *string*
    Analysis date in `YYYY-MM-DD` format; converted to day of year for `r.sun`.

* **time** = *string*
    Analysis time in `HH:MM` or decimal hours. By default this is **local solar
    time**; set `civil_time` to interpret it as wall-clock time.

* **output** = *name*
    Output continuous UTCI raster [deg C], colored by the 10-level thermal
    stress palette.

### Optional inputs

* **landcover** = *name*
    Land cover classification raster providing surface albedo and obstacle
    temperature weights. See `albedo_table` and `default_albedo`.

* **lst** = *name*
    Optional land surface temperature raster [deg C], e.g. from
    `i.landsat8.swlst`. When omitted, surface temperature is estimated from air
    temperature and incoming short-wave radiation.

* **temperature_map**, **relative_humidity_map**, **wind_speed_map** = *name*
    Optional raster fields overriding the corresponding scalar meteorological
    parameter. NULL cells fall back to the scalar value.

* **scenario_trees** = *name*
    Intervention raster where values greater than 0 mark newly planted tree
    canopies. The scenario raises the DSM by `tree_height` over these cells,
    updates their albedo to `tree_albedo`, and recomputes horizon, SVF,
    irradiance, MRT and UTCI.

* **tree_height** = *float*
    Canopy height added to the DSM in the scenario [m]; default `6.0`.

* **tree_albedo** = *float*
    Albedo assigned to newly planted canopies (0-1); default `0.18`.

* **tree_lst_reduction** = *float*
    When `lst` is supplied, fraction by which the canopy-induced LST excess
    over air temperature is reduced (0-1); default `0.4`.

* **albedo_table** = *string*
    Land cover class albedo overrides in `class=value` form, comma separated;
    ranges such as `1-3=0.2` are also supported. Default:
    `1=0.15,2=0.12,3=0.25,4=0.18,5=0.06` (1 = buildings, 2 = paved,
    3 = grass/soil, 4 = tree canopy, 5 = water).

* **default_albedo** = *float*
    Albedo (0-1) for classes not listed in `albedo_table`; default `0.20`.
    Also passed to `r.sun` as `albedo_value` when no `landcover` is given.

* **obstacle_factor** = *float*
    Fraction of the surface-air temperature excess used to approximate the
    temperature of obstructing surfaces; default `0.50`. Class 4 (tree canopy)
    is capped at `0.20` to reflect evaporative cooling.

* **horizon_step** = *integer*
    Angular step [degrees] of `r.horizon` and SVF integration; must divide 360.
    Default `15` (24 directions). Smaller values are more accurate but slower.

* **svf_method** = *string*
    `horizon` (default): compute SVF directly from the `r.horizon` output maps
    using the Zaksek et al. (2011) relation, requiring no additional addon.
    `r.skyview`: call the `r.skyview` addon with `ndir` directions.

* **ndir** = *integer*
    Direction count used when `svf_method=r.skyview`; default `16`.

* **maxdistance**, **bufferzone** = *float*
    Optional maximum horizon search distance and buffer zone [m] passed to
    `r.horizon` (or `r.skyview` for `maxdistance`).

* **linke_value** = *float*
    Linke atmospheric turbidity coefficient passed to `r.sun`; default `3.0`.

* **civil_time** = *float*
    Time zone offset [h] passed to `r.sun`. When omitted, `time` is treated as
    local solar time.

* **nprocs** = *integer*
    Number of threads for `r.horizon` and `r.sun`; `0` uses the OpenMP default.

### Optional outputs

* **mrt_output** = *name*
    Mean radiant temperature raster [deg C].

* **stress_output** = *name*
    Integer raster with 10 thermal stress classes (1 = extreme cold stress ...
    10 = extreme heat stress), colored with the UTCI palette.

* **svf_output** = *name*
    Sky view factor raster [0-1].

* **delta_output** = *name*
    Scenario cooling raster, `UTCI_baseline - UTCI_scenario` [deg C]. Positive
    values indicate cooling. Only written when `scenario_trees` is given.

* **shade_output** = *name*
    Binary raster: 1 where the scenario adds tree canopy or casts new shade
    (baseline beam irradiance > 1 W/m2 and scenario beam <= 1 W/m2), 0 elsewhere.

* **scenario_utci_output** = *name*
    Continuous UTCI raster for the intervention scenario [deg C].

## METHOD

### Sky view factor

For each of `360 / horizon_step` azimuths, `r.horizon` yields the horizon
elevation angle `gamma_i`. Following Zaksek et al. (2011, Eq. 4), the sky view
factor is

```text
SVF = 1 - (1 / N) * sum_i sin(max(gamma_i, 0))
```

Negative horizon angles are clamped to zero, exactly as in the `r.skyview`
addon, so `svf_method=horizon` and `svf_method=r.skyview` implement the same
relation. `SVF` is 1 for an unobstructed horizontal surface and approaches 0
in a deeply enclosed canyon.

### Short-wave radiation

`r.sun` is executed in **mode 1** (instantaneous irradiance, W/m2) at the
specified `day` and `time`, using `dsm` as elevation, slope and aspect derived
from `dsm` by `r.slope.aspect` (slope in degrees), and the ground albedo either
as the land-cover albedo raster (`albedo`, when `landcover` is given) or as the
scalar `albedo_value=default_albedo` otherwise. Passing slope and aspect avoids
the horizontal-surface default (`slope_value=0`, `aspect_value=270`), so beam
irradiance accounts for slope orientation and ground-reflected irradiance
(`refl_rad`) is computed for the actual terrain geometry with the same albedo
that drives the surface energy balance and MRT. Mode 1 is required because this
module maps a specific date/time; mode 2 of `r.sun` integrates over the entire
day and returns Wh/m2/day, which cannot represent a single-hour condition.
Terrain and obstacle shadowing is enabled by default in `r.sun`.

### Mean radiant temperature

The standing human is represented by the six-directional angle factors of
Hoppe (1992) and Thorsson et al. (2007): 0.22 for each
of the four lateral directions (0.88 total), 0.06 upward, and 0.06 downward.
The upward directions see a mixture of sky and obstacles according to SVF,
lateral directions see obstacle surfaces, and downward directions see the
ground:

```text
F_sky    = 0.06 * SVF
F_built  = 0.06 * (1 - SVF) + 0.88
F_ground = 0.06
```

Surface temperature `T_g` is taken from `lst` if provided; otherwise it is
estimated from a simplified surface energy balance:

```text
T_g = T_a + ((1 - a_g) * (I_beam + I_diff)) / (5.7 + 3.8 * v + 4 * eps_g * sigma * (T_a + 273.15)^3)
```

where `a_g` is albedo (absorbed short-wave is `(1 - a_g) * (I_beam + I_diff)`);
`I_refl` is excluded because ground-reflected radiation is outgoing from the
surface, not an incoming load on it. `eps_g = 0.95`, `v` is wind speed [m/s], and
`sigma = 5.670374419e-8 W m-2 K-4`. Obstacle surface temperature is
approximated as `T_b = T_a + f_obstacle * (T_g - T_a)`. Effective sky
temperature uses Brutsaert (1975) sky emissivity:

```text
eps_sky = min(1, 1.24 * (e_a / T_aK)^(1/7))
T_sky   = T_aK * eps_sky^(1/4)
```

with vapour pressure `e_a` [hPa] derived from `T_a` and `RH` using the WMO
saturation vapour pressure polynomial.

Following ISO 7726 and Thorsson et al. (2007), MRT [K] is obtained by
combining long-wave view-factor terms and absorbed short-wave radiation:

```text
MRT_K = [ F_sky * T_sky^4 + F_built * T_b^4 + F_ground * T_g^4
          + a_body * (0.28 * I_beam + 0.5 * (I_diff + I_refl))
            / (eps_body * sigma) ]^(1/4)
MRT   = MRT_K - 273.15
```

with `a_body = 0.70` (short-wave absorptivity) and `eps_body = 0.97`
(long-wave emissivity). The 0.28 factor is the azimuth-averaged
projected-area factor of a standing cylinder (Holmer et al. 2015); 0.50 is the
effective hemispherical projection factor for diffuse and ground-reflected
short-wave radiation.

### UTCI and thermal stress classes

UTCI is evaluated with the official 6th-order approximation polynomial of
Brode et al. (2012), using `T_a`, `MRT`, wind speed at 10 m (clamped to the
model minimum of 0.5 m/s), and vapour pressure derived from `T_a` and `RH`.
The polynomial is embedded in the module (211 monomial terms); no external
Python package is required. It reproduces `pythermalcomfort.models.utci` to
within floating-point rounding.

UTCI values are classified into the 10 standard thermal stress levels:

| Class | UTCI range [deg C] | Stress category |
| ---: | --- | --- |
| 1 | < -40 | extreme cold stress |
| 2 | -40 to -27 | very strong cold stress |
| 3 | -27 to -13 | strong cold stress |
| 4 | -13 to 0 | moderate cold stress |
| 5 | 0 to 9 | slight cold stress |
| 6 | 9 to 26 | no thermal stress |
| 7 | 26 to 32 | moderate heat stress |
| 8 | 32 to 38 | strong heat stress |
| 9 | 38 to 46 | very strong heat stress |
| 10 | >= 46 | extreme heat stress |

### Scenario simulation

When `scenario_trees` is supplied, a modified DSM is constructed as
`DSM_scenario = DSM + tree_height * (scenario_trees > 0)`. The full radiation
and comfort chain is repeated on the modified DSM (and updated albedo/LST).
Delta UTCI is defined as `UTCI_baseline - UTCI_scenario`; positive values
represent cooling. The wind field is held constant, so the scenario isolates
radiative effects of shading.

## NOTES

* **Applicability domain.** The UTCI polynomial is valid for
  `T_a` in [-50, 50] deg C, `MRT - T_a` in [-30, 70] K, wind speed in
  [0.5, 17] m/s, RH in [5, 100] %, and vapour pressure <= 50 hPa. Cells
  outside this domain trigger a warning and are extrapolations.
* **Resolution.** Street-canyon applications require 1-2 m DSM data. Coarse
  DEMs only support regional macro-scale estimates; the view-factor
  approximation does not resolve sub-grid geometry.
* **Memory.** Raster arrays are read into memory for the current computational
  region. For large cities, split the analysis into smaller regions with
  `g.region` to bound memory use.
* **Projection.** A metric projected location (e.g. UTM, units = meters) is
  required because `r.horizon` and `r.sun` interpret elevations, distances and
  solar geometry in meters / projected coordinates. Unprojected XY locations
  and geographic (lat/lon) locations are rejected.
* **Methodological scope.** The MRT model is a simplified view-factor and
  energy-balance approximation, not a full 3D radiative transfer or CFD
  solver. For validation, compare against SOLWEIG or micrometeorological
  measurements on a small benchmark site before policy use.
* **Units.** `time` is local solar time unless `civil_time` is specified;
  `wind_speed` is defined at 10 m height.

## EXAMPLES

Basic summer afternoon comfort map and stress classes:

```bash
g.region raster=city_dsm
r.thermal.comfort dsm=city_dsm landcover=lc \
  temperature=32.5 relative_humidity=60 wind_speed=1.5 \
  date=2026-07-15 time=14:00 \
  output=utci_1400 mrt_output=mrt_1400 stress_output=stress_1400
```

Baseline plus tree-planting intervention:

```bash
r.thermal.comfort dsm=city_dsm@PERMANENT landcover=lc@PERMANENT \
  temperature=32.5 relative_humidity=60 wind_speed=1.5 \
  date=2026-07-15 time=14:00 \
  output=utci_1400 mrt_output=mrt_1400 \
  scenario_trees=new_trees@PERMANENT tree_height=7 \
  delta_output=dutci_trees shade_output=shade_trees
```

Interpreting the cooling map:

```bash
r.univar map=dutci_trees
r.colors map=dutci_trees color=gyr
```

## SEE ALSO

*r.sun*, *r.horizon*, *r.skyview*, *r.mapcalc*, *r.colors*, *r.bioclim*

## REFERENCES

* Brode, P., Fiala, D., Blazejczyk, K., et al. (2012). Deriving the operational
  procedure for the Universal Thermal Climate Index (UTCI).
  *International Journal of Biometeorology*, 56, 481-494.
* Brutsaert, W. (1975). On a derivable formula for long-wave radiation from
  clear skies. *Water Resources Research*, 11(5), 742-748.
* Holmer, B., Lindberg, F., Rayner, D., & Thorsson, S. (2015). How to transform
  the standing man from a box to a cylinder - a modified methodology to
  calculate mean radiant temperature in field studies and models. *9th
  International Conference on Urban Climate (ICUC9)*, Toulouse, France.
* Hoppe, P. (1992). Ein neues Verfahren zur Bestimmung der mittleren
  Strahlungstemperatur im Freien. *Wetter und Leben*, 44, 147-151.
* ISO 7726:1998. Ergonomics of the thermal environment - Instruments for
  measuring physical quantities (2nd ed.). International Organization for
  Standardization, Geneva.
* Thorsson, S., Lindberg, F., Eliasson, I., & Holmer, B. (2007). Different
  methods for estimating the mean radiant temperature in an outdoor urban
  setting. *International Journal of Climatology*, 27(14), 1983-1993.
* Zaksek, K., Ostir, K., & Kokalj, Z. (2011). Sky-view factor as a relief
  visualization technique. *Remote Sensing*, 3(2), 398-415.

## AUTHORS

r.thermal.comfort contributors

## LICENSE

GPL-2.0-or-later; see the LICENSE file in the repository root.
