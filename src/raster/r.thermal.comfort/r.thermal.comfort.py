#!/usr/bin/env python3
#
# MODULE:       r.thermal.comfort
#
# AUTHOR(S):    r.thermal.comfort contributors
#
# PURPOSE:      Compute outdoor mean radiant temperature (MRT), Universal Thermal
#               Climate Index (UTCI), and tree/shade intervention scenarios
#               (delta UTCI) from a DSM and meteorological inputs using only
#               GRASS GIS core modules and NumPy.
#
# COPYRIGHT:    (C) 2026 by r.thermal.comfort contributors
#
#               This program is free software under the GNU General Public
#               License (>=v2). Read the file LICENSE that comes with this
#               distribution for details.

# %module
# % description: Computes outdoor thermal comfort (MRT, UTCI) and tree/shade scenario delta UTCI from DSM and meteorological data.
# % keyword: raster
# % keyword: thermal comfort
# % keyword: UTCI
# % keyword: MRT
# % keyword: urban climate
# % keyword: solar radiation
# %end

# %option G_OPT_R_INPUT
# % key: dsm
# % description: Digital surface model including buildings and tree canopies (meters)
# % required: yes
# %end

# %option G_OPT_R_INPUT
# % key: landcover
# % description: Land cover classification raster used for albedo and surface parameter lookup
# % required: no
# %end

# %option G_OPT_R_INPUT
# % key: lst
# % description: Optional land surface temperature raster (degrees Celsius)
# % required: no
# %end

# %option
# % key: temperature
# % type: double
# % description: Air temperature at 2 m above ground (degrees Celsius)
# % required: yes
# %end

# %option G_OPT_R_INPUT
# % key: temperature_map
# % description: Optional air temperature raster overriding the scalar temperature
# % required: no
# %end

# %option
# % key: relative_humidity
# % type: double
# % description: Relative humidity (percent, 5-100)
# % required: yes
# %end

# %option G_OPT_R_INPUT
# % key: relative_humidity_map
# % description: Optional relative humidity raster overriding the scalar relative_humidity
# % required: no
# %end

# %option
# % key: wind_speed
# % type: double
# % description: Wind speed at 10 m height (m/s; UTCI standard)
# % required: yes
# %end

# %option G_OPT_R_INPUT
# % key: wind_speed_map
# % description: Optional wind speed raster overriding the scalar wind_speed
# % required: no
# %end

# %option
# % key: date
# % type: string
# % description: Analysis date in YYYY-MM-DD format
# % required: yes
# %end

# %option
# % key: time
# % type: string
# % description: Analysis local solar time in HH:MM (or decimal hours) format
# % required: yes
# %end

# %option G_OPT_R_OUTPUT
# % key: output
# % description: Output continuous UTCI raster (degrees Celsius)
# % required: yes
# %end

# %option G_OPT_R_OUTPUT
# % key: mrt_output
# % description: Output mean radiant temperature raster (degrees Celsius)
# % required: no
# %end

# %option G_OPT_R_OUTPUT
# % key: stress_output
# % description: Output 10-level UTCI thermal stress class raster (1 = extreme cold ... 10 = extreme heat)
# % required: no
# %end

# %option G_OPT_R_OUTPUT
# % key: svf_output
# % description: Output sky view factor raster (0-1)
# % required: no
# %end

# %option G_OPT_R_INPUT
# % key: scenario_trees
# % description: Scenario raster where values > 0 mark newly planted tree canopies
# % required: no
# %end

# %option
# % key: tree_height
# % type: double
# % description: Height added to the DSM where scenario_trees > 0 (meters)
# % answer: 6.0
# % required: no
# %end

# %option
# % key: tree_albedo
# % type: double
# % description: Albedo assigned to newly planted tree canopies in the scenario
# % answer: 0.18
# % required: no
# %end

# %option
# % key: tree_lst_reduction
# % type: double
# % description: Fraction by which canopy-shaded LST excess over air temperature is reduced (0-1)
# % answer: 0.4
# % required: no
# %end

# %option G_OPT_R_OUTPUT
# % key: delta_output
# % description: Output cooling raster (baseline UTCI minus scenario UTCI, degrees Celsius; positive = cooling)
# % required: no
# %end

# %option G_OPT_R_OUTPUT
# % key: shade_output
# % description: Output binary raster of newly added canopy and cast shade (1 = newly shaded, 0 = unchanged)
# % required: no
# %end

# %option G_OPT_R_OUTPUT
# % key: scenario_utci_output
# % description: Output UTCI raster for the tree/shade scenario (degrees Celsius)
# % required: no
# %end

# %option
# % key: albedo_table
# % type: string
# % description: Land cover class albedo overrides as class=value pairs separated by commas
# % answer: 1=0.15,2=0.12,3=0.25,4=0.18,5=0.06
# % required: no
# %end

# %option
# % key: default_albedo
# % type: double
# % description: Albedo for land cover classes not present in albedo_table
# % answer: 0.20
# % required: no
# %end

# %option
# % key: obstacle_factor
# % type: double
# % description: Fraction of surface-air temperature excess used for obstacle (building) surface temperature
# % answer: 0.50
# % required: no
# %end

# %option
# % key: horizon_step
# % type: integer
# % description: Angular step for r.horizon and SVF integration (degrees; must divide 360)
# % options: 5-45
# % answer: 15
# % required: no
# %end

# %option
# % key: svf_method
# % type: string
# % description: Method to compute sky view factor; horizon uses r.horizon results directly, r.skyview requires the addon
# % options: horizon,r.skyview
# % answer: horizon
# % required: no
# %end

# %option
# % key: ndir
# % type: integer
# % description: Number of directions for r.skyview when svf_method=r.skyview
# % options: 2-360
# % answer: 16
# % required: no
# %end

# %option
# % key: maxdistance
# % type: double
# % description: Maximum search distance for r.horizon (meters; default is full map extent)
# % required: no
# %end

# %option
# % key: bufferzone
# % type: double
# % description: Buffer zone for r.horizon (meters)
# % required: no
# %end

# %option
# % key: linke_value
# % type: double
# % description: Linke atmospheric turbidity coefficient for r.sun
# % answer: 3.0
# % required: no
# %end

# %option
# % key: civil_time
# % type: double
# % description: Civil time zone offset for r.sun; if omitted, local solar time is assumed
# % required: no
# %end

# %option
# % key: nprocs
# % type: integer
# % description: Number of threads for r.horizon and r.sun (0 = OpenMP default)
# % answer: 0
# % required: no
# %end

import atexit
import datetime as dt
import re
import sys

import numpy as np

try:
    import grass.script as gs
    from grass.script import array as garray
except ImportError:  # Allow importing the numerical core outside GRASS for testing
    gs = None
    garray = None


STEFAN_BOLTZMANN = 5.670374419e-8  # W m-2 K-4 (CODATA 2018)
BODY_ALBEDO = 0.70  # short-wave absorptivity of clothed human / black globe
BODY_EMISSIVITY = 0.97  # long-wave emissivity of human skin / clothing
# Six-directional angle factors for a standing person (Hoppe 1992; Thorsson
# et al. 2007): 0.22 per lateral direction, 0.06 up/down.
SIX_DIR_LATERAL_WEIGHT = 0.22
SIX_DIR_VERTICAL_WEIGHT = 0.06
# Azimuth-averaged projected-area factor of a standing cylinder (0.28) and
# effective hemispherical projection factor for diffuse/reflected short-wave.
DIRECT_PROJECTION = 0.28
DIFFUSE_PROJECTION = 0.50
TREE_OBSTACLE_FACTOR = 0.20  # canopy surface temperature excess relative to air

# UTCI thermal stress classes (Brode et al. 2012): upper UTCI bound, class code,
# English name, RGB color.
STRESS_CLASSES = (
    (-40.0, 1, "extreme cold stress", (59, 15, 112)),
    (-27.0, 2, "very strong cold stress", (82, 24, 141)),
    (-13.0, 3, "strong cold stress", (106, 81, 181)),
    (0.0, 4, "moderate cold stress", (143, 167, 217)),
    (9.0, 5, "slight cold stress", (199, 226, 240)),
    (26.0, 6, "no thermal stress", (255, 255, 191)),
    (32.0, 7, "moderate heat stress", (253, 174, 97)),
    (38.0, 8, "strong heat stress", (244, 109, 67)),
    (46.0, 9, "very strong heat stress", (215, 48, 39)),
    (float("inf"), 10, "extreme heat stress", (120, 0, 0)),
)

# Officially published 6th-order UTCI approximation (Brode et al. 2012),
# expressed as a table of monomial exponents (ta, v, tr - ta, pa) and coefficients.
# v is wind speed at 10 m in m/s (clamped to >= 0.5), pa is water vapour
# pressure in kPa. Coefficients match the reference implementation of
# pythermalcomfort.models.utci (MIT license) and the official UTCI_a002.f90.
_UTCI_TERMS = (
    # Base air temperature and wind speed terms
    (1, 0, 0, 0, 1.0),
    (0, 0, 0, 0, 0.607562052),
    (1, 0, 0, 0, -0.0227712343),
    (2, 0, 0, 0, 8.06470249e-4),
    (3, 0, 0, 0, -1.54271372e-4),
    (4, 0, 0, 0, -3.24651735e-6),
    (5, 0, 0, 0, 7.32602852e-8),
    (6, 0, 0, 0, 1.35959073e-9),
    (0, 1, 0, 0, -2.25836520),
    (1, 1, 0, 0, 0.0880326035),
    (2, 1, 0, 0, 0.00216844454),
    (3, 1, 0, 0, -1.53347087e-5),
    (4, 1, 0, 0, -5.72983704e-7),
    (5, 1, 0, 0, -2.55090145e-9),
    (0, 2, 0, 0, -0.751269505),
    (1, 2, 0, 0, -0.00408350271),
    (2, 2, 0, 0, -5.21670675e-5),
    (3, 2, 0, 0, 1.94544667e-6),
    (4, 2, 0, 0, 1.14099531e-8),
    (0, 3, 0, 0, 0.158137256),
    (1, 3, 0, 0, -6.57263143e-5),
    (2, 3, 0, 0, 2.22697524e-7),
    (3, 3, 0, 0, -4.16117031e-8),
    (0, 4, 0, 0, -0.0127762753),
    (1, 4, 0, 0, 9.66891875e-6),
    (2, 4, 0, 0, 2.52785852e-9),
    (0, 5, 0, 0, 4.56306672e-4),
    (1, 5, 0, 0, -1.74202546e-7),
    (0, 6, 0, 0, -5.91491269e-6),
    # delta_t_tr = MRT - Ta, first power
    (0, 0, 1, 0, 0.398374029),
    (1, 0, 1, 0, 1.83945314e-4),
    (2, 0, 1, 0, -1.73754510e-4),
    (3, 0, 1, 0, -7.60781159e-7),
    (4, 0, 1, 0, 3.77830287e-8),
    (5, 0, 1, 0, 5.43079673e-10),
    (0, 1, 1, 0, -0.0200518269),
    (1, 1, 1, 0, 8.92859837e-4),
    (2, 1, 1, 0, 3.45433048e-6),
    (3, 1, 1, 0, -3.77925774e-7),
    (4, 1, 1, 0, -1.69699377e-9),
    (0, 2, 1, 0, 1.69992415e-4),
    (1, 2, 1, 0, -4.99204314e-5),
    (2, 2, 1, 0, 2.47417178e-7),
    (3, 2, 1, 0, 1.07596466e-8),
    (0, 3, 1, 0, 8.49242932e-5),
    (1, 3, 1, 0, 1.35191328e-6),
    (2, 3, 1, 0, -6.21531254e-9),
    (0, 4, 1, 0, -4.99410301e-6),
    (1, 4, 1, 0, -1.89489258e-8),
    (0, 5, 1, 0, 8.15300114e-8),
    # delta_t_tr squared
    (0, 0, 2, 0, 7.55043090e-4),
    (1, 0, 2, 0, -5.65095215e-5),
    (2, 0, 2, 0, -4.52166564e-7),
    (3, 0, 2, 0, 2.46688878e-8),
    (4, 0, 2, 0, 2.42674348e-10),
    (0, 1, 2, 0, 1.54547250e-4),
    (1, 1, 2, 0, 5.24110970e-6),
    (2, 1, 2, 0, -8.75874982e-8),
    (3, 1, 2, 0, -1.50743064e-9),
    (0, 2, 2, 0, -1.56236307e-5),
    (1, 2, 2, 0, -1.33895614e-7),
    (2, 2, 2, 0, 2.49709824e-9),
    (0, 3, 2, 0, 6.51711721e-7),
    (1, 3, 2, 0, 1.94960053e-9),
    (0, 4, 2, 0, -1.00361113e-8),
    # delta_t_tr cubed
    (0, 0, 3, 0, -1.21206673e-5),
    (1, 0, 3, 0, -2.18203660e-7),
    (2, 0, 3, 0, 7.51269482e-9),
    (3, 0, 3, 0, 9.79063848e-11),
    (0, 1, 3, 0, 1.25006734e-6),
    (1, 1, 3, 0, -1.81584736e-9),
    (2, 1, 3, 0, -3.52197671e-10),
    (0, 2, 3, 0, -3.36514630e-8),
    (1, 2, 3, 0, 1.35908359e-10),
    (0, 3, 3, 0, 4.17032620e-10),
    # delta_t_tr^4 and ^5
    (0, 0, 4, 0, -1.30369025e-9),
    (1, 0, 4, 0, 4.13908461e-10),
    (2, 0, 4, 0, 9.22652254e-12),
    (0, 1, 4, 0, -5.08220384e-9),
    (1, 1, 4, 0, -2.24730961e-11),
    (0, 2, 4, 0, 1.17139133e-10),
    (0, 0, 5, 0, 6.62154879e-10),
    (1, 0, 5, 0, 4.03863260e-13),
    (0, 1, 5, 0, 1.95087203e-12),
    (0, 0, 6, 0, -4.73602469e-12),
    # pa^1 terms
    (0, 0, 0, 1, 5.12733497),
    (1, 0, 0, 1, -0.312788561),
    (2, 0, 0, 1, -0.0196701861),
    (3, 0, 0, 1, 9.99690870e-4),
    (4, 0, 0, 1, 9.51738512e-6),
    (5, 0, 0, 1, -4.66426341e-7),
    (0, 1, 0, 1, 0.548050612),
    (1, 1, 0, 1, -0.00330552823),
    (2, 1, 0, 1, -0.00164119440),
    (3, 1, 0, 1, -5.16670694e-6),
    (4, 1, 0, 1, 9.52692432e-7),
    (0, 2, 0, 1, -0.0429223622),
    (1, 2, 0, 1, 0.00500845667),
    (2, 2, 0, 1, 1.00601257e-6),
    (3, 2, 0, 1, -1.81748644e-6),
    (0, 3, 0, 1, -1.25813502e-3),
    (1, 3, 0, 1, -1.79330391e-4),
    (2, 3, 0, 1, 2.34994441e-6),
    (0, 4, 0, 1, 1.29735808e-4),
    (1, 4, 0, 1, 1.29064870e-6),
    (0, 5, 0, 1, -2.28558686e-6),
    (0, 0, 1, 1, -0.0369476348),
    (1, 0, 1, 1, 0.00162325322),
    (2, 0, 1, 1, -3.14279680e-5),
    (3, 0, 1, 1, 2.59835559e-6),
    (4, 0, 1, 1, -4.77136523e-8),
    (0, 1, 1, 1, 8.64203390e-3),
    (1, 1, 1, 1, -6.87405181e-4),
    (2, 1, 1, 1, -9.13863872e-6),
    (3, 1, 1, 1, 5.15916806e-7),
    (0, 2, 1, 1, -3.59217476e-5),
    (1, 2, 1, 1, 3.28696511e-5),
    (2, 2, 1, 1, -7.10542454e-7),
    (0, 3, 1, 1, -1.24382300e-5),
    (1, 3, 1, 1, -7.38584400e-9),
    (0, 4, 1, 1, 2.20609296e-7),
    (0, 0, 2, 1, -7.32469180e-4),
    (1, 0, 2, 1, -1.87381964e-5),
    (2, 0, 2, 1, 4.80925239e-6),
    (3, 0, 2, 1, -8.75492040e-8),
    (0, 1, 2, 1, 2.77862930e-5),
    (1, 1, 2, 1, -5.06004592e-6),
    (2, 1, 2, 1, 1.14325367e-7),
    (0, 2, 2, 1, 2.53016723e-6),
    (1, 2, 2, 1, -1.72857035e-8),
    (0, 3, 2, 1, -3.95079398e-8),
    (0, 0, 3, 1, -3.59413173e-7),
    (1, 0, 3, 1, 7.04388046e-7),
    (2, 0, 3, 1, -1.89309167e-8),
    (0, 1, 3, 1, -4.79768731e-7),
    (1, 1, 3, 1, 7.96079978e-9),
    (0, 2, 3, 1, 1.62897058e-9),
    (0, 0, 4, 1, 3.94367674e-8),
    (1, 0, 4, 1, -1.18566247e-9),
    (0, 1, 4, 1, 3.34678041e-10),
    (0, 0, 5, 1, -1.15606447e-10),
    # pa^2 terms
    (0, 0, 0, 2, -2.80626406),
    (1, 0, 0, 2, 0.548712484),
    (2, 0, 0, 2, -0.00399428410),
    (3, 0, 0, 2, -9.54009191e-4),
    (4, 0, 0, 2, 1.93090978e-5),
    (0, 1, 0, 2, -0.308806365),
    (1, 1, 0, 2, 0.0116952364),
    (2, 1, 0, 2, 4.95271903e-4),
    (3, 1, 0, 2, -1.90710882e-5),
    (0, 2, 0, 2, 0.00210787756),
    (1, 2, 0, 2, -6.98445738e-4),
    (2, 2, 0, 2, 2.30109073e-5),
    (0, 3, 0, 2, 4.17856590e-4),
    (1, 3, 0, 2, -1.27043871e-5),
    (0, 4, 0, 2, -3.04620472e-6),
    (0, 0, 1, 2, 0.0514507424),
    (1, 0, 1, 2, -0.00432510997),
    (2, 0, 1, 2, 8.99281156e-5),
    (3, 0, 1, 2, -7.14663943e-7),
    (0, 1, 1, 2, -2.66016305e-4),
    (1, 1, 1, 2, 2.63789586e-4),
    (2, 1, 1, 2, -7.01199003e-6),
    (0, 2, 1, 2, -1.06823306e-4),
    (1, 2, 1, 2, 3.61341136e-6),
    (0, 3, 1, 2, 2.29748967e-7),
    (0, 0, 2, 2, 3.04788893e-4),
    (1, 0, 2, 2, -6.42070836e-5),
    (2, 0, 2, 2, 1.16257971e-6),
    (0, 1, 2, 2, 7.68023384e-6),
    (1, 1, 2, 2, -5.47446896e-7),
    (0, 2, 2, 2, -3.59937910e-8),
    (0, 0, 3, 2, -4.36497725e-6),
    (1, 0, 3, 2, 1.68737969e-7),
    (0, 1, 3, 2, 2.67489271e-8),
    (0, 0, 4, 2, 3.23926897e-9),
    # pa^3 terms
    (0, 0, 0, 3, -0.0353874123),
    (1, 0, 0, 3, -0.221201190),
    (2, 0, 0, 3, 0.0155126038),
    (3, 0, 0, 3, -2.63917279e-4),
    (0, 1, 0, 3, 0.0453433455),
    (1, 1, 0, 3, -0.00432943862),
    (2, 1, 0, 3, 1.45389826e-4),
    (0, 2, 0, 3, 2.17508610e-4),
    (1, 2, 0, 3, -6.66724702e-5),
    (0, 3, 0, 3, 3.33217140e-5),
    (0, 0, 1, 3, -0.00226921615),
    (1, 0, 1, 3, 3.80261982e-4),
    (2, 0, 1, 3, -5.45314314e-9),
    (0, 1, 1, 3, -7.96355448e-4),
    (1, 1, 1, 3, 2.53458034e-5),
    (0, 2, 1, 3, -6.31223658e-6),
    (0, 0, 2, 3, 3.02122035e-4),
    (1, 0, 2, 3, -4.77403547e-6),
    (0, 1, 2, 3, 1.73825715e-6),
    (0, 0, 3, 3, -4.09087898e-7),
    # pa^4, pa^5, pa^6 terms
    (0, 0, 0, 4, 0.614155345),
    (1, 0, 0, 4, -0.0616755931),
    (2, 0, 0, 4, 0.00133374846),
    (0, 1, 0, 4, 0.00355375387),
    (1, 1, 0, 4, -5.13027851e-4),
    (0, 2, 0, 4, 1.02449757e-4),
    (0, 0, 1, 4, -0.00148526421),
    (1, 0, 1, 4, -4.11469183e-5),
    (0, 1, 1, 4, -6.80434415e-6),
    (0, 0, 2, 4, -9.77675906e-6),
    (0, 0, 0, 5, 0.0882773108),
    (1, 0, 0, 5, -0.00301859306),
    (0, 1, 0, 5, 0.00104452989),
    (0, 0, 1, 5, 2.47090539e-4),
    (0, 0, 0, 6, 0.00148348065),
)

_TMP_MAPS = []


def _register_tmp(name):
    """Register an intermediate GRASS raster map for automatic cleanup."""
    if name and name not in _TMP_MAPS:
        _TMP_MAPS.append(name)
    return name


def cleanup():
    """Remove all intermediate raster maps created by this module."""
    if gs is None or not _TMP_MAPS:
        return
    try:
        gs.run_command(
            "g.remove",
            flags="f",
            type="raster",
            name=_TMP_MAPS,
            quiet=True,
        )
    except Exception:
        pass
    _TMP_MAPS[:] = []


def saturation_vapor_pressure_hpa(ta):
    """Saturation vapour pressure [hPa] over water for Ta [deg C].

    Uses the WMO/GOFF-GRATCH polynomial also used by the official UTCI code.
    """
    tk = np.asarray(ta, dtype=float) + 273.15
    g = (
        -2836.5744,
        -6028.076559,
        19.54263612,
        -0.02737830188,
        0.000016261698,
        7.0229056e-10,
        -1.8680009e-13,
    )
    es = 2.7150305 * np.log(tk)
    for count, coeff in enumerate(g):
        es = es + coeff * np.power(tk, count - 2)
    return np.exp(es) * 0.01


def utci(ta, mrt, wind_speed=0.5, relative_humidity=50.0):
    """Universal Thermal Climate Index [deg C] from the Brode et al. (2012) polynomial.

    Parameters
    ----------
    ta : float or ndarray
        Air temperature [deg C].
    mrt : float or ndarray
        Mean radiant temperature [deg C].
    wind_speed : float or ndarray
        Wind speed at 10 m [m/s]; clamped to the model minimum of 0.5 m/s.
    relative_humidity : float or ndarray
        Relative humidity [%].

    Returns
    -------
    float or ndarray
        UTCI [deg C]. Returns a scalar only when all inputs are scalars.
    """
    ta = np.asarray(ta, dtype=float)
    mrt = np.asarray(mrt, dtype=float)
    v = np.maximum(np.asarray(wind_speed, dtype=float), 0.5)
    rh = np.asarray(relative_humidity, dtype=float)

    pa = saturation_vapor_pressure_hpa(ta) * (rh / 100.0) / 10.0  # kPa
    dt = mrt - ta

    ta_p = tuple(np.power(ta, i) for i in range(7))
    v_p = tuple(np.power(v, i) for i in range(7))
    dt_p = tuple(np.power(dt, i) for i in range(7))
    pa_p = tuple(np.power(pa, i) for i in range(7))

    result = np.zeros(np.broadcast(ta, mrt, v, rh).shape, dtype=float)
    for ia, iv, idt, ipa, coeff in _UTCI_TERMS:
        result = result + coeff * ta_p[ia] * v_p[iv] * dt_p[idt] * pa_p[ipa]
    if result.ndim == 0:
        return float(result)
    return result


def utci_domain_mask(ta, mrt, wind_speed, relative_humidity):
    """Boolean mask of inputs inside the official UTCI applicability domain."""
    ta = np.asarray(ta, dtype=float)
    mrt = np.asarray(mrt, dtype=float)
    v = np.asarray(wind_speed, dtype=float)
    rh = np.asarray(relative_humidity, dtype=float)
    pa_hpa = saturation_vapor_pressure_hpa(ta) * (rh / 100.0)
    return (
        (ta >= -50.0)
        & (ta <= 50.0)
        & (mrt - ta >= -30.0)
        & (mrt - ta <= 70.0)
        & (v >= 0.5)
        & (v <= 17.0)
        & (rh >= 5.0)
        & (rh <= 100.0)
        & (pa_hpa <= 50.0)
    )


def utci_stress_class(utci_values):
    """Map UTCI [deg C] to the 10-level thermal stress class (1..10)."""
    values = np.asarray(utci_values, dtype=float)
    classes = np.ones(values.shape, dtype=np.int32)
    for upper, code, _, _ in STRESS_CLASSES[:-1]:  # last upper bound is +inf
        classes = np.where(values >= upper, code + 1, classes)
    return classes


def effective_sky_temperature(ta, relative_humidity):
    """Effective sky temperature [deg C] from Brutsaert (1975) sky emissivity."""
    ta = np.asarray(ta, dtype=float)
    rh = np.asarray(relative_humidity, dtype=float)
    ta_k = ta + 273.15
    ea_hpa = saturation_vapor_pressure_hpa(ta) * (rh / 100.0)
    emissivity = np.clip(1.24 * np.power(ea_hpa / ta_k, 1.0 / 7.0), 0.0, 1.0)
    return ta_k * np.power(emissivity, 0.25) - 273.15


def estimate_surface_temperature(
    ta, relative_humidity, wind_speed, albedo, global_rad, emissivity=0.95
):
    """Empirical surface temperature [deg C] when no LST raster is supplied.

    Simplified surface energy balance: absorbed short-wave radiation is balanced
    by forced convection (5.7 + 3.8 * v) and net long-wave emission linearised
    around air temperature. ``global_rad`` is the *incoming* short-wave
    irradiance (beam + diffuse); ground-reflected radiation is outgoing and is
    therefore excluded here.
    """
    ta = np.asarray(ta, dtype=float)
    v = np.maximum(np.asarray(wind_speed, dtype=float), 0.5)
    albedo = np.clip(np.asarray(albedo, dtype=float), 0.0, 1.0)
    global_rad = np.maximum(np.asarray(global_rad, dtype=float), 0.0)
    h_conv = 5.7 + 3.8 * v
    h_rad = 4.0 * emissivity * STEFAN_BOLTZMANN * np.power(ta + 273.15, 3)
    # Absorbed short-wave radiation is (1 - albedo) * global_rad.
    return ta + ((1.0 - albedo) * global_rad) / (h_conv + h_rad)


def compute_mrt(
    ta,
    relative_humidity,
    wind_speed,
    svf,
    beam_rad,
    diff_rad,
    refl_rad,
    albedo,
    lst=None,
    obstacle_factor=0.5,
    body_albedo=BODY_ALBEDO,
    body_emissivity=BODY_EMISSIVITY,
):
    """Mean radiant temperature [deg C] from six-directional radiation fluxes.

    The standing human is represented by the six-directional angle factors of
    Hoppe (1992) and Thorsson et al. (2007): 0.22 for each of the four lateral
    directions (0.88 total), 0.06 upward, and 0.06 downward. The upward
    directions see a mixture of sky and obstacles according to SVF; lateral
    directions see obstacle surfaces; downward directions see the ground:

        F_sky    = 0.06 * SVF
        F_built  = 0.06 * (1 - SVF) + 0.88
        F_ground = 0.06

    where SVF is the terrain/building sky view factor (Zaksek et al. 2011;
    r.horizon / r.skyview). The radiative balance (ISO 7726; Thorsson et al.
    2007) is

        MRT_K = [ F_sky * T_sky^4 + F_built * T_built^4 + F_ground * T_g^4
                  + a_body * (0.28 * I_beam + 0.5 * (I_diff + I_refl))
                    / (eps_body * sigma) ]^(1/4)

    All irradiance inputs are in W m-2. The beam projection factor 0.28 is the
    azimuth-averaged projected-area factor of a standing cylinder (Holmer et
    al. 2015); 0.50 is the effective hemispherical projection factor. Surface
    temperature T_g uses the supplied LST when available, otherwise the
    empirical energy-balance estimate. Obstacle surface temperature
    T_b = Ta + obstacle_factor * (T_g - Ta).
    """
    ta = np.asarray(ta, dtype=float)
    svf = np.clip(np.asarray(svf, dtype=float), 0.0, 1.0)
    beam_rad = np.maximum(np.asarray(beam_rad, dtype=float), 0.0)
    diff_rad = np.maximum(np.asarray(diff_rad, dtype=float), 0.0)
    refl_rad = np.maximum(np.asarray(refl_rad, dtype=float), 0.0)
    albedo = np.asarray(albedo, dtype=float)
    obstacle_factor = np.asarray(obstacle_factor, dtype=float)

    f_sky = SIX_DIR_VERTICAL_WEIGHT * svf
    f_built = SIX_DIR_VERTICAL_WEIGHT * (1.0 - svf) + 4.0 * SIX_DIR_LATERAL_WEIGHT
    f_ground = SIX_DIR_VERTICAL_WEIGHT

    t_sky_k = effective_sky_temperature(ta, relative_humidity) + 273.15
    if lst is None:
        t_ground_c = estimate_surface_temperature(
            ta, relative_humidity, wind_speed, albedo, beam_rad + diff_rad
        )
    else:
        t_ground_c = np.asarray(lst, dtype=float)
    t_ground_k = t_ground_c + 273.15
    t_built_k = ta + obstacle_factor * (t_ground_c - ta) + 273.15

    absorbed_shortwave = body_albedo * (
        DIRECT_PROJECTION * beam_rad + DIFFUSE_PROJECTION * (diff_rad + refl_rad)
    )

    mrt_k = np.power(
        f_sky * np.power(t_sky_k, 4)
        + f_built * np.power(t_built_k, 4)
        + f_ground * np.power(t_ground_k, 4)
        + absorbed_shortwave / (body_emissivity * STEFAN_BOLTZMANN),
        0.25,
    )
    return mrt_k - 273.15


def parse_date(date_str):
    """Parse YYYY-MM-DD into the day of year (1..366)."""
    try:
        parsed = dt.date.fromisoformat(date_str.strip())
    except ValueError as exc:
        raise ValueError("date must be in YYYY-MM-DD format") from exc
    return parsed.timetuple().tm_yday


def parse_time(time_str):
    """Parse HH:MM or decimal hours into decimal local solar time (0..24)."""
    text = time_str.strip()
    if ":" in text:
        try:
            hours, minutes = text.split(":", 1)
            value = int(hours) + int(minutes) / 60.0
        except ValueError as exc:
            raise ValueError("time must be in HH:MM or decimal hours format") from exc
    else:
        try:
            value = float(text)
        except ValueError as exc:
            raise ValueError("time must be in HH:MM or decimal hours format") from exc
    if not 0.0 <= value <= 24.0:
        raise ValueError("time must be between 00:00 and 24:00")
    return value


def parse_albedo_table(text, default_albedo=0.20):
    """Parse 'class=albedo,class=albedo' or 'start-end=albedo' into a lookup table."""
    table = {}
    if not text:
        return table
    for item in text.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError("albedo_table entries must be in class=value form")
        key, value = item.split("=", 1)
        albedo = float(value)
        if not 0.0 <= albedo <= 1.0:
            raise ValueError("albedo values must be between 0 and 1")
        key = key.strip()
        if "-" in key:
            start, end = (int(part.strip()) for part in key.split("-", 1))
            for code in range(start, end + 1):
                table[code] = albedo
        else:
            table[int(key)] = albedo
    return table


def _raster_info(name):
    """Return (north, south, east, west, nsres, ewres) for a raster map."""
    return gs.parse_command("r.info", flags="g", map=name)


def check_metric_projection():
    """Verify that the current location uses metric units."""
    # g.proj -p uses an indented "key : value" layout which parse_command()
    # does not reliably split into key/value pairs (especially on Windows).
    text = gs.read_command("g.proj", flags="p") or ""
    match = re.search(r"^\s*units\s*:\s*(\S+)", text, re.IGNORECASE | re.MULTILINE)
    units = match.group(1).lower() if match else ""
    if "xy location" in text.lower() or "meter" not in units:
        gs.fatal(
            "Metric projection is required (r.horizon and r.sun work in meters); "
            "current location units: <%s>. Reproject the data into a metric "
            "projected location (e.g. UTM)." % (units or "unprojected")
        )


def check_alignment(name, region, label):
    """Ensure an input raster has the same resolution and grid origin as the DSM."""
    info = _raster_info(name)
    tol = 1e-5
    for key in ("nsres", "ewres"):
        if abs(float(info[key]) - float(region[key])) > tol:
            gs.fatal(
                f"{label} <{name}> resolution ({key}={info[key]}) does not match the DSM grid ({key}={region[key]}). "
                "Align inputs with g.region/r.resample first."
            )
    # Grid alignment: the difference between origins must be an integer number of cells
    for ikey, rkey, reskey in (("north", "n", "nsres"), ("west", "w", "ewres")):
        offset = abs(float(info[ikey]) - float(region[rkey])) / float(region[reskey])
        if abs(offset - round(offset)) > tol:
            gs.fatal(
                f"{label} <{name}> is not aligned to the DSM cell grid. "
                "Align inputs with g.region/r.resample first."
            )
    if (
        float(info["north"]) < float(region["n"]) - tol
        or float(info["south"]) > float(region["s"]) + tol
        or float(info["east"]) < float(region["e"]) - tol
        or float(info["west"]) > float(region["w"]) + tol
    ):
        gs.fatal(
            f"{label} <{name}> does not cover the full DSM extent. "
            "Align inputs with g.region/r.resample first."
        )


def read_raster(name):
    """Read a raster map into a float64 NumPy array matching the current region.

    GRASS NULL cells are returned as NaN (both floating point NaN and integer
    INT_MIN sentinels from CELL maps are normalized).
    """
    arr = garray.array(mapname=name)
    values = np.asarray(arr, dtype=float).copy()
    return np.where(np.isfinite(values) & (values > -1e8), values, np.nan)


def write_raster(values, name, dsm, overwrite=False, integer=False):
    """Write a NumPy array as a GRASS raster clipped to the DSM NULL mask."""
    tmp = _register_tmp(gs.tempname(8))
    out = garray.array()
    out[...] = np.asarray(values, dtype=np.int32 if integer else float)
    if out.write(tmp, overwrite=True):
        gs.fatal(f"Unable to write intermediate raster <{tmp}>")
    expression = f"{name} = if(isnull({dsm}), null(), {tmp})"
    if integer:
        expression = f"{name} = int({expression})"
    gs.run_command("r.mapcalc", expression=expression, overwrite=overwrite)


def compute_svf(
    dsm, horizon_step, maxdistance, bufferzone, nprocs, method, ndir, overwrite
):
    """Compute sky view factor [0-1]; return (SVF array, temporary SVF map name)."""
    if method == "r.skyview":
        svf_map = _register_tmp(gs.tempname(8))
        kwargs = {"input": dsm, "output": svf_map, "ndir": ndir, "overwrite": True}
        if maxdistance is not None:
            kwargs["maxdistance"] = maxdistance
        if nprocs > 0:
            kwargs["nprocs"] = nprocs
        gs.run_command("r.skyview", **kwargs)
        svf = np.clip(read_raster(svf_map), 0.0, 1.0)
        return svf, svf_map

    base = gs.tempname(8)
    kwargs = {
        "elevation": dsm,
        "step": horizon_step,
        "start": 0,
        "end": 360,
        "output": base,
        "overwrite": True,
    }
    if maxdistance is not None:
        kwargs["maxdistance"] = maxdistance
    if bufferzone is not None:
        kwargs["bufferzone"] = bufferzone
    if nprocs > 0:
        kwargs["nprocs"] = nprocs
    gs.run_command("r.horizon", **kwargs)

    angles = list(range(0, 360, horizon_step))
    sin_sum = None
    for angle in angles:
        # r.horizon zero-pads the azimuth suffix (e.g. <base>_000); some
        # versions use a shorter suffix, so probe the actual map names.
        horizon_map = None
        for fmt in ("%03d", "%d", "%02d", "%04d"):
            candidate = f"{base}_{fmt % angle}"
            if gs.find_file(candidate)["file"]:
                horizon_map = candidate
                break
        if horizon_map is None:
            gs.fatal(
                "Horizon raster for azimuth %d was not created by r.horizon" % angle
            )
        _register_tmp(horizon_map)
        elevation_angle = np.deg2rad(read_raster(horizon_map))
        # r.skyview clamps negative horizon angles to 0 before taking sin().
        term = np.nan_to_num(np.sin(np.maximum(elevation_angle, 0.0)), nan=0.0)
        sin_sum = term if sin_sum is None else sin_sum + term

    # Zaksek et al. (2011), Eq. 4: SVF = 1 - (1 / n) * sum_i sin(gamma_i).
    # Identical to the relation used by r.skyview.
    svf = np.clip(1.0 - sin_sum / len(angles), 0.0, 1.0)
    svf_map = _register_tmp(gs.tempname(8))
    write_raster(svf, svf_map, dsm, overwrite=True)
    return svf, svf_map


def compute_radiation(
    dsm,
    day,
    decimal_time,
    albedo_map,
    albedo_value,
    linke_value,
    civil_time,
    nprocs,
):
    """Run r.sun in mode 1 (instantaneous irradiance [W m-2]).

    ``albedo_map`` (raster from land cover) is passed as ``albedo`` when
    available; otherwise ``albedo_value`` is passed as ``albedo_value`` so that
    the reflected component computed by r.sun always matches the albedo array
    used for the surface energy balance and MRT.
    """
    slope_map = _register_tmp(gs.tempname(8))
    aspect_map = _register_tmp(gs.tempname(8))
    gs.run_command(
        "r.slope.aspect",
        elevation=dsm,
        slope=slope_map,
        aspect=aspect_map,
        format="degrees",
        overwrite=True,
    )
    beam = _register_tmp(gs.tempname(8))
    diff = _register_tmp(gs.tempname(8))
    refl = _register_tmp(gs.tempname(8))
    kwargs = {
        "elevation": dsm,
        "slope": slope_map,
        "aspect": aspect_map,
        "day": day,
        "time": decimal_time,
        "beam_rad": beam,
        "diff_rad": diff,
        "refl_rad": refl,
        "linke_value": linke_value,
        "overwrite": True,
    }
    if albedo_map:
        kwargs["albedo"] = albedo_map
    else:
        kwargs["albedo_value"] = float(albedo_value)
    if civil_time is not None:
        kwargs["civil_time"] = civil_time
    if nprocs > 0:
        from grass.exceptions import CalledModuleError

        try:
            gs.run_command("r.sun", **{**kwargs, "nprocs": nprocs})
        except CalledModuleError:
            # GRASS 8.6+ renamed r.sun's nprocs option to npartitions.
            gs.run_command("r.sun", **{**kwargs, "npartitions": nprocs})
    else:
        gs.run_command("r.sun", **kwargs)
    return read_raster(beam), read_raster(diff), read_raster(refl)


def stress_color_rules():
    """Return r.colors rules text for UTCI thermal stress classes."""
    lines = []
    for upper, code, _, rgb in STRESS_CLASSES:
        color = "%d:%d:%d" % rgb
        if np.isinf(upper):
            lines.append(f"1000 {color}")
        else:
            lines.append(f"{upper:g} {color}")
    return "\n".join(lines) + "\n"


def class_color_rules():
    """Return r.colors rules text for the discrete 1..10 class raster."""
    lines = []
    for _, code, _, rgb in STRESS_CLASSES:
        color = "%d:%d:%d" % rgb
        lines.append("%d %s" % (code, color))
        if code < 10:
            lines.append(f"{code + 0.999:g} {color}")
    return "\n".join(lines) + "\n"


def apply_colors(map_name, rules):
    """Assign a color table from rules text."""
    gs.write_command("r.colors", map=map_name, rules="-", stdin=rules)


def _scalar_or_map(scalar_value, map_name, label):
    """Return an array from a raster map if given, else a scalar broadcast value."""
    if map_name:
        values = read_raster(map_name)
        return np.where(np.isfinite(values), values, float(scalar_value))
    return float(scalar_value)


def main():
    options, _flags = gs.parser()

    dsm = options["dsm"]
    landcover = options["landcover"] or None
    lst_map = options["lst"] or None
    scenario_trees = options["scenario_trees"] or None

    output = options["output"]
    mrt_output = options["mrt_output"] or None
    stress_output = options["stress_output"] or None
    svf_output = options["svf_output"] or None
    delta_output = options["delta_output"] or None
    shade_output = options["shade_output"] or None
    scenario_utci_output = options["scenario_utci_output"] or None

    overwrite = gs.overwrite()
    atexit.register(cleanup)

    try:
        day = parse_date(options["date"])
        decimal_time = parse_time(options["time"])
        horizon_step = int(options["horizon_step"])
        if horizon_step <= 0 or 360 % horizon_step != 0:
            gs.fatal(
                "horizon_step must be a divisor of 360 (e.g. 5, 10, 15, 20, 30, 45)"
            )
        default_albedo = float(options["default_albedo"])
        if not 0.0 <= default_albedo <= 1.0:
            gs.fatal("default_albedo must be between 0 and 1")
        albedo_table = parse_albedo_table(options["albedo_table"], default_albedo)
        tree_height = float(options["tree_height"])
        tree_albedo = float(options["tree_albedo"])
        tree_lst_reduction = float(options["tree_lst_reduction"])
        if tree_height < 0:
            gs.fatal("tree_height must be non-negative")
        if not 0.0 <= tree_albedo <= 1.0:
            gs.fatal("tree_albedo must be between 0 and 1")
        if not 0.0 <= tree_lst_reduction <= 1.0:
            gs.fatal("tree_lst_reduction must be between 0 and 1")
        if not 0.0 <= float(options["obstacle_factor"]) <= 1.0:
            gs.fatal("obstacle_factor must be between 0 and 1")

        check_metric_projection()
        gs.run_command("g.region", raster=dsm)
        region = gs.parse_command("g.region", flags="g")

        for name, label in (
            (landcover, "landcover"),
            (lst_map, "lst"),
            (options["temperature_map"], "temperature_map"),
            (options["relative_humidity_map"], "relative_humidity_map"),
            (options["wind_speed_map"], "wind_speed_map"),
            (scenario_trees, "scenario_trees"),
        ):
            if name:
                check_alignment(name, region, label)

        dsm_arr = read_raster(dsm)
        ta = _scalar_or_map(
            options["temperature"], options["temperature_map"], "temperature"
        )
        rh = _scalar_or_map(
            options["relative_humidity"],
            options["relative_humidity_map"],
            "relative_humidity",
        )
        wind = _scalar_or_map(
            options["wind_speed"], options["wind_speed_map"], "wind_speed"
        )

        obstacle_factor = float(options["obstacle_factor"])

        if landcover:
            lc = read_raster(landcover)
            albedo_arr = np.full(lc.shape, default_albedo, dtype=float)
            obstacle_arr = np.full(lc.shape, obstacle_factor, dtype=float)
            for code, value in albedo_table.items():
                albedo_arr = np.where(lc == code, value, albedo_arr)
            # Land cover class 4 (tree / canopy) has a cooler surface than buildings
            obstacle_arr = np.where(
                lc == 4, min(obstacle_factor, TREE_OBSTACLE_FACTOR), obstacle_arr
            )
            albedo_map = _register_tmp(gs.tempname(8))
            write_raster(albedo_arr, albedo_map, dsm, overwrite=True)
        else:
            albedo_arr = np.full(dsm_arr.shape, default_albedo, dtype=float)
            obstacle_arr = np.full(dsm_arr.shape, obstacle_factor, dtype=float)
            albedo_map = None

        lst_arr = read_raster(lst_map) if lst_map else None
        maxdistance = float(options["maxdistance"]) if options["maxdistance"] else None
        bufferzone = float(options["bufferzone"]) if options["bufferzone"] else None
        civil_time = float(options["civil_time"]) if options["civil_time"] else None
        nprocs = int(options["nprocs"])
        linke_value = float(options["linke_value"])

        # --- Baseline radiation and thermal comfort ---
        gs.message("Computing baseline sky view factor and solar irradiance...")
        svf, _ = compute_svf(
            dsm,
            horizon_step,
            maxdistance,
            bufferzone,
            nprocs,
            options["svf_method"],
            int(options["ndir"]),
            overwrite,
        )
        beam, diff, refl = compute_radiation(
            dsm,
            day,
            decimal_time,
            albedo_map,
            default_albedo,
            linke_value,
            civil_time,
            nprocs,
        )
        if lst_arr is not None:
            # Replace NULL cells in an optional LST map with the empirical estimate
            fallback_lst = estimate_surface_temperature(
                ta, rh, wind, albedo_arr, beam + diff
            )
            lst_arr = np.where(np.isfinite(lst_arr), lst_arr, fallback_lst)
        mrt = compute_mrt(
            ta,
            rh,
            wind,
            svf,
            beam,
            diff,
            refl,
            albedo_arr,
            lst=lst_arr,
            obstacle_factor=obstacle_arr,
        )
        utci_base = utci(ta, mrt, wind, rh)

        domain = utci_domain_mask(ta, mrt, wind, rh)
        if not np.all(domain):
            gs.warning(
                "%d of %d cells are outside the official UTCI applicability domain "
                "(Ta -50..50 C, MRT-Ta -30..70 K, wind 0.5..17 m/s, RH 5..100%%, "
                "vapour pressure <= 50 hPa); results there are extrapolations."
                % (int(np.count_nonzero(~domain)), domain.size)
            )

        write_raster(utci_base, output, dsm, overwrite=overwrite)
        apply_colors(output, stress_color_rules())

        if svf_output:
            write_raster(svf, svf_output, dsm, overwrite=overwrite)
        if mrt_output:
            write_raster(mrt, mrt_output, dsm, overwrite=overwrite)
        if stress_output:
            write_raster(
                utci_stress_class(utci_base),
                stress_output,
                dsm,
                overwrite=overwrite,
                integer=True,
            )
            apply_colors(stress_output, class_color_rules())

        # --- Tree / shade intervention scenario ---
        if scenario_trees:
            gs.message("Computing tree/shade intervention scenario...")
            trees = read_raster(scenario_trees)
            tree_mask = np.isfinite(trees) & (trees > 0)
            dsm_scen = dsm_arr + tree_height * tree_mask
            dsm_scen_map = _register_tmp(gs.tempname(8))
            write_raster(dsm_scen, dsm_scen_map, dsm, overwrite=True)

            albedo_scen = np.where(tree_mask, tree_albedo, albedo_arr)
            albedo_scen_map = _register_tmp(gs.tempname(8))
            write_raster(albedo_scen, albedo_scen_map, dsm, overwrite=True)
            obstacle_scen = np.where(tree_mask, TREE_OBSTACLE_FACTOR, obstacle_arr)

            if lst_arr is not None:
                lst_scen = np.where(
                    tree_mask,
                    ta + (lst_arr - ta) * (1.0 - tree_lst_reduction),
                    lst_arr,
                )
            else:
                lst_scen = None

            svf_scen, _ = compute_svf(
                dsm_scen_map,
                horizon_step,
                maxdistance,
                bufferzone,
                nprocs,
                options["svf_method"],
                int(options["ndir"]),
                overwrite,
            )
            beam_scen, diff_scen, refl_scen = compute_radiation(
                dsm_scen_map,
                day,
                decimal_time,
                albedo_scen_map,
                default_albedo,
                linke_value,
                civil_time,
                nprocs,
            )
            mrt_scen = compute_mrt(
                ta,
                rh,
                wind,
                svf_scen,
                beam_scen,
                diff_scen,
                refl_scen,
                albedo_scen,
                lst=lst_scen,
                obstacle_factor=obstacle_scen,
            )
            utci_scen = utci(ta, mrt_scen, wind, rh)
            delta = utci_base - utci_scen  # positive = cooling

            if delta_output:
                write_raster(delta, delta_output, dsm, overwrite=overwrite)
            if scenario_utci_output:
                write_raster(utci_scen, scenario_utci_output, dsm, overwrite=overwrite)
                apply_colors(scenario_utci_output, stress_color_rules())
            if shade_output:
                new_shade = tree_mask | ((beam > 1.0) & (beam_scen <= 1.0))
                write_raster(
                    new_shade.astype(float), shade_output, dsm, overwrite=overwrite
                )

        gs.message("r.thermal.comfort finished successfully.")
    except Exception as exc:
        if gs:
            gs.fatal(f"Failed to compute thermal comfort: {exc}")
        raise


if __name__ == "__main__":
    if gs is None:
        sys.exit("ERROR: r.thermal.comfort must be run inside a GRASS GIS session.")
    main()
