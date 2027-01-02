#!/usr/bin/env python3
##############################################################################
# MODULE: r.geodetector
#
# AUTHOR(S): 沙漏 <2671285532@qq.com>
#
# PURPOSE: Compute factor, interaction, risk, and ecological Geodetector
#          statistics from GRASS raster maps.
#
# SPDX-FileCopyrightText: 2026 沙漏
# SPDX-FileCopyrightText: GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later
##############################################################################

# %module
# % label: Geodetector analysis of spatial stratified heterogeneity.
# % description: Computes factor, interaction, risk, and ecological detectors with q-statistics from GRASS raster maps.
# % keyword: raster
# % keyword: geodetector
# % keyword: spatial statistics
# % keyword: stratified heterogeneity
# % keyword: q-statistic
# %end
# %option G_OPT_R_INPUT
# % key: response
# % label: Name of raster map with the dependent variable Y
# % description: Continuous or binary response raster; NULL cells are excluded
# %end
# %option
# % key: factors
# % type: string
# % required: yes
# % multiple: yes
# % key_desc: name
# % label: Names of explanatory factor raster maps
# % description: Comma-separated list of categorical or continuous factor rasters
# % gisprompt: old,cell,raster
# %end
# %option
# % key: method
# % type: string
# % required: no
# % options: auto,custom,quantile,equal,natural,geometric,stddev,categorical
# % answer: auto
# % label: Discretization method for factor rasters
# % description: Method 'categorical' keeps original integer categories; 'auto' evaluates discretization methods and class counts using a parsimony criterion
# %end
# %option
# % key: classes
# % type: integer
# % required: no
# % options: 2-20
# % answer: 5
# % label: Number of strata for continuous factors
# % description: Maximum number of strata when method=auto
# %end
# %option
# % key: breaks
# % type: string
# % required: no
# % label: Custom breakpoints for continuous factors
# % description: Upper bounds per factor separated by semicolons, with factors separated by pipes (e.g. "10;20;30|0.4;0.8")
# %end
# %option
# % key: test
# % type: string
# % required: no
# % options: central,noncentral,none
# % answer: central
# % label: Significance test for the q-statistic
# % description: Central F test, non-central F test after Wang and Xu (2017), or no test
# %end
# %option
# % key: padjust
# % type: string
# % required: no
# % options: none,bonferroni,holm
# % answer: holm
# % label: Multiple-testing correction for risk detector t-tests
# % description: Applied to pairwise comparisons within each factor
# %end
# %option
# % key: alpha
# % type: double
# % required: no
# % options: 0.001-0.2
# % answer: 0.05
# % description: Significance level
# %end
# %option
# % key: detectors
# % type: string
# % required: yes
# % multiple: yes
# % options: factor,interaction,risk,ecological
# % answer: factor,interaction,risk,ecological
# % description: Detectors to compute
# %end
# %option
# % key: format
# % type: string
# % required: no
# % options: csv,json,markdown
# % answer: csv
# % description: Output format of the statistical report
# %end
# %option
# % key: output
# % type: string
# % required: no
# % gisprompt: new,file,file
# % key_desc: filename
# % label: Name of output report file
# % description: Write the report to a file instead of standard output
# %end
# %option G_OPT_R_OUTPUT
# % key: risk_raster
# % required: no
# % label: Name for output risk raster map
# % description: Raster of stratum mean Y values for the strongest explanatory factor
# %end
# %option
# % key: min_strata_n
# % type: integer
# % required: no
# % options: 1-100000
# % answer: 5
# % label: Minimum number of valid cells per stratum
# % description: Strata below this size are flagged in the report as having low support
# %end
# %flag
# % key: s
# % description: Suppress the summary table written to the GRASS message log
# %end

"""Geodetector: factor, interaction, risk, and ecological detectors for rasters."""

import atexit
import csv
import io
import json
import math
import os
import random
import subprocess
import sys

try:
    import grass.script as gs
except ModuleNotFoundError:  # Allows testing the statistical core outside GRASS.
    gs = None


MAX_FACTORS = 20
DISCRETIZATION_SAMPLE = 100000
JENKS_SAMPLE = 1000
TOL = 1e-9


class Accumulator:
    """Online mean and sum of squared deviations using Welford's method."""

    def __init__(self):
        """Initialize an empty accumulator."""
        self.n = 0
        self.mean = 0.0
        self.m2 = 0.0

    def add(self, value):
        """Add one observation.

        :param float value: Observation value
        """
        self.n += 1
        delta = value - self.mean
        self.mean += delta / self.n
        self.m2 += delta * (value - self.mean)

    def merge(self, other):
        """Merge another accumulator using Chan's parallel formula.

        :param Accumulator other: Accumulator to merge into this one
        """
        if other.n == 0:
            return
        if self.n == 0:
            self.n, self.mean, self.m2 = other.n, other.mean, other.m2
            return
        count = self.n + other.n
        delta = other.mean - self.mean
        self.mean += delta * other.n / count
        self.m2 += other.m2 + delta * delta * self.n * other.n / count
        self.n = count

    def variance_population(self):
        """Return the population variance (denominator n)."""
        return self.m2 / self.n if self.n > 0 else 0.0

    def variance_sample(self):
        """Return the unbiased sample variance (denominator n - 1)."""
        return self.m2 / (self.n - 1) if self.n > 1 else 0.0


class StreamAccumulator:
    """Streaming accumulator for one response and one or more stratifications."""

    def __init__(self):
        """Initialize total and per-stratum accumulators."""
        self.total = Accumulator()
        self.strata = {}

    def add(self, key, value):
        """Add a co-valid pair of response value and stratum key.

        :param key: Integer stratum code or tuple of integer codes
        :param float value: Response value
        """
        self.total.add(value)
        stratum = self.strata.get(key)
        if stratum is None:
            stratum = Accumulator()
            self.strata[key] = stratum
        stratum.add(value)

    @property
    def sst(self):
        """Return total sum of squares."""
        return self.total.m2

    @property
    def ssw(self):
        """Return within-stratum sum of squares."""
        return sum(item.m2 for item in self.strata.values())

    @property
    def ssb(self):
        """Return between-stratum sum of squares."""
        return self.sst - self.ssw


def betacf(a, b, x):
    """Evaluate the continued fraction for the incomplete beta function.

    :param float a: First shape parameter, positive
    :param float b: Second shape parameter, positive
    :param float x: Argument in (0, 1)
    :return: Continued fraction value
    :rtype: float
    """
    tiny = 1e-300
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-14:
            break
    return h


def betainc(a, b, x):
    """Return the regularized incomplete beta function I_x(a, b).

    :param float a: First shape parameter, positive
    :param float b: Second shape parameter, positive
    :param float x: Argument in [0, 1]
    :return: Regularized incomplete beta value
    :rtype: float
    """
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_bt = (
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log1p(-x)
    )
    bt = math.exp(log_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * betacf(a, b, x) / a
    return 1.0 - bt * betacf(b, a, 1.0 - x) / b


def f_sf(x, df1, df2):
    """Return the upper-tail probability of the central F distribution.

    :param float x: Statistic value
    :param float df1: Numerator degrees of freedom
    :param float df2: Denominator degrees of freedom
    :return: P(F > x)
    :rtype: float
    """
    if x <= 0.0:
        return 1.0
    return betainc(df2 / 2.0, df1 / 2.0, df2 / (df2 + df1 * x))


def noncentral_f_sf(x, df1, df2, ncp):
    """Return the upper-tail probability of the non-central F distribution.

    The distribution is evaluated as a Poisson mixture of central F
    distributions. Summation starts at the mode of the Poisson weights, which
    remains numerically stable for large non-centrality parameters.

    :param float x: Statistic value
    :param float df1: Numerator degrees of freedom
    :param float df2: Denominator degrees of freedom
    :param float ncp: Non-centrality parameter
    :return: P(F > x)
    :rtype: float
    """
    if x <= 0.0:
        return 1.0
    if ncp <= TOL:
        return f_sf(x, df1, df2)

    mu = ncp / 2.0

    def tail(j):
        df1_j = df1 + 2.0 * j
        return f_sf(x * df1 / df1_j, df1_j, df2)

    start = int(mu)
    log_weight = -mu + start * math.log(mu) - math.lgamma(start + 1.0)
    weight = math.exp(log_weight)
    total = weight * tail(start)
    limit = int(mu + 40.0 * math.sqrt(mu) + 200)
    weight_up = weight
    for j in range(start + 1, limit):
        weight_up *= mu / j
        total += weight_up * tail(j)
        if weight_up < 1e-18 and j > mu:
            break
    weight_down = weight
    for j in range(start - 1, -1, -1):
        weight_down *= (j + 1) / mu
        total += weight_down * tail(j)
        if weight_down < 1e-18:
            break
    return min(1.0, max(0.0, total))


def t_two_sided_sf(t_stat, df):
    """Return the two-sided tail probability of Student's t distribution.

    :param float t_stat: t statistic
    :param float df: Degrees of freedom
    :return: P(|T| > |t_stat|)
    :rtype: float
    """
    if df <= 0.0:
        return 1.0
    return betainc(df / 2.0, 0.5, df / (df + t_stat * t_stat))


def adjust_pvalues(pvalues, method):
    """Adjust p-values for multiple comparisons.

    :param list pvalues: Unadjusted p-values
    :param str method: One of 'none', 'bonferroni', 'holm'
    :return: Adjusted p-values in the original order
    :rtype: list[float]
    """
    m = len(pvalues)
    if method == "none" or m == 0:
        return list(pvalues)
    if method == "bonferroni":
        return [min(1.0, p * m) for p in pvalues]
    order = sorted(range(m), key=lambda i: pvalues[i])
    adjusted = [0.0] * m
    running = 0.0
    for rank, idx in enumerate(order):
        value = (m - rank) * pvalues[idx]
        running = max(running, value)
        adjusted[idx] = min(1.0, running)
    return adjusted


def welch_t(first, second):
    """Perform Welch's two-sample t-test between two strata.

    :param Accumulator first: Accumulator of the first stratum
    :param Accumulator second: Accumulator of the second stratum
    :return: Tuple (t statistic, Welch-Satterthwaite df, two-sided p-value)
    :rtype: tuple[float, float, float]
    """
    v1 = first.variance_sample() / first.n
    v2 = second.variance_sample() / second.n
    se2 = v1 + v2
    if se2 <= 0.0:
        if abs(first.mean - second.mean) <= TOL:
            return 0.0, max(1.0, first.n + second.n - 2.0), 1.0
        return math.copysign(1e12, first.mean - second.mean), 1.0, 0.0
    t_stat = (first.mean - second.mean) / math.sqrt(se2)
    denom = (
        (v1 * v1 / (first.n - 1) + v2 * v2 / (second.n - 1))
        if (first.n > 1 and second.n > 1)
        else 0.0
    )
    df = se2 * se2 / denom if denom > 0.0 else 1.0
    return t_stat, df, t_two_sided_sf(t_stat, df)


def q_statistics(acc, test="central"):
    """Compute the q-statistic and its significance from a stream accumulator.

    :param StreamAccumulator acc: Accumulated response and strata values
    :param str test: 'central', 'noncentral', or 'none'
    :return: Dictionary of q-statistic results
    :rtype: dict
    """
    sst = acc.sst
    if sst <= 0.0:
        raise ValueError("Response variance is zero; q-statistic is undefined")
    ssw = acc.ssw
    q = max(0.0, min(1.0, 1.0 - ssw / sst))
    n = acc.total.n
    layers = len(acc.strata)
    df1 = layers - 1
    df2 = n - layers
    result = {
        "n": n,
        "layers": layers,
        "sst": sst,
        "ssw": ssw,
        "ssb": acc.ssb,
        "q": q,
        "df1": df1,
        "df2": df2,
        "f_stat": None,
        "p_value": None,
        "ncp": None,
    }
    if df1 <= 0 or df2 <= 0 or q >= 1.0:
        return result
    f_stat = (df2 / df1) * (q / (1.0 - q))
    result["f_stat"] = f_stat
    if test == "central":
        result["p_value"] = f_sf(f_stat, df1, df2)
    elif test == "noncentral":
        ncp = n * q
        result["ncp"] = ncp
        result["p_value"] = noncentral_f_sf(f_stat, df1, df2, ncp)
    return result


def classify_interaction(q1, q2, q12, tol=TOL):
    """Classify the interaction between two factors per Wang and Xu (2017).

    :param float q1: q-statistic of the first factor
    :param float q2: q-statistic of the second factor
    :param float q12: q-statistic of the combined stratification
    :param float tol: Numerical tolerance for boundary comparisons
    :return: Tuple (code, English type label, boundary flag)
    :rtype: tuple[str, str, bool]
    """
    q_min = min(q1, q2)
    q_max = max(q1, q2)
    q_sum = q1 + q2
    if q12 < q_min - tol:
        return "nonlinear_weaken", "nonlinear weaken", False
    if q12 < q_max - tol:
        return "single_factor_nonlinear_weaken", "single-factor nonlinear weaken", False
    if abs(q12 - q_sum) <= tol:
        return "independent", "independent", True
    if q12 > q_sum + tol:
        return "nonlinear_enhance", "nonlinear enhance", False
    if abs(q12 - q_max) <= tol:
        return "bi_factor_enhance", "bi-factor enhance (boundary)", True
    return "bi_factor_enhance", "bi-factor enhance", False


def ecological_f(acc1, acc2):
    """Compare the explanatory power of two factors with an F-test.

    :param StreamAccumulator acc1: Accumulator of the first factor
    :param StreamAccumulator acc2: Accumulator of the second factor
    :return: Tuple (F statistic, df1, df2, two-sided p-value)
    :rtype: tuple[float, float, float, float]
    """
    n1 = acc1.total.n
    n2 = acc2.total.n
    ssw1 = acc1.ssw
    ssw2 = acc2.ssw
    if ssw1 <= 0.0 or ssw2 <= 0.0 or n1 <= 1 or n2 <= 1:
        if ssw1 <= 0.0 and ssw2 > 0.0:
            return float("inf"), n1 - 1, n2 - 1, 0.0
        if ssw2 <= 0.0 and ssw1 > 0.0:
            return 0.0, n1 - 1, n2 - 1, 0.0
        return 1.0, n1 - 1, n2 - 1, 1.0
    f_stat = (n1 * (n2 - 1) * ssw1) / (n2 * (n1 - 1) * ssw2)
    df1, df2 = n1 - 1, n2 - 1
    upper = f_sf(f_stat, df1, df2)
    lower = f_sf(1.0 / f_stat, df2, df1)
    return f_stat, df1, df2, min(1.0, 2.0 * min(upper, lower))


def sample_values(values, limit):
    """Return up to limit deterministic, evenly spaced sample values.

    :param list values: Ordered sample population
    :param int limit: Maximum number of returned values
    :return: Sampled values
    :rtype: list[float]
    """
    size = len(values)
    if size <= limit:
        return list(values)
    step = size / float(limit)
    return [values[min(size - 1, int(i * step))] for i in range(limit)]


def quantile_breaks(values, classes):
    """Compute evenly spaced quantile breakpoints.

    :param list values: Sorted sample values
    :param int classes: Requested number of strata
    :return: Strictly increasing upper bounds
    :rtype: list[float]
    """
    breaks = []
    for k in range(1, classes):
        pos = (len(values) - 1) * k / classes
        low = int(math.floor(pos))
        high = min(len(values) - 1, low + 1)
        frac = pos - low
        breaks.append(values[low] + frac * (values[high] - values[low]))
    return unique_breaks(breaks)


def equal_breaks(values, classes):
    """Compute equal-interval breakpoints.

    :param list values: Sorted sample values
    :param int classes: Requested number of strata
    :return: Strictly increasing upper bounds
    :rtype: list[float]
    """
    low, high = values[0], values[-1]
    if high <= low:
        return []
    step = (high - low) / classes
    return unique_breaks([low + step * k for k in range(1, classes)])


def geometric_breaks(values, classes):
    """Compute geometric-interval breakpoints for strictly positive values.

    :param list values: Sorted sample values
    :param int classes: Requested number of strata
    :return: Strictly increasing upper bounds, or empty if values are not positive
    :rtype: list[float]
    """
    if values[0] <= 0.0:
        return []
    low, high = values[0], values[-1]
    if high <= low:
        return []
    ratio = (high / low) ** (1.0 / classes)
    return unique_breaks([low * (ratio**k) for k in range(1, classes)])


def stddev_breaks(values, classes):
    """Compute standard-deviation breakpoints centered on the sample mean.

    :param list values: Sorted sample values
    :param int classes: Requested number of strata
    :return: Strictly increasing upper bounds
    :rtype: list[float]
    """
    mean = sum(values) / len(values)
    var = sum((x - mean) ** 2 for x in values) / len(values)
    std = math.sqrt(var)
    if std <= 0.0:
        return []
    step = 2.0 * std / classes
    start = mean - std
    return unique_breaks([start + step * k for k in range(1, classes)])


def natural_breaks(values, classes):
    """Compute Fisher-Jenks natural breakpoints by dynamic programming.

    :param list values: Sorted sample values
    :param int classes: Requested number of strata
    :return: Strictly increasing upper bounds
    :rtype: list[float]
    """
    n = len(values)
    classes = min(classes, n)
    if classes <= 1:
        return []
    prefix = [0.0] * (n + 1)
    prefix_sq = [0.0] * (n + 1)
    for i, value in enumerate(values):
        prefix[i + 1] = prefix[i] + value
        prefix_sq[i + 1] = prefix_sq[i] + value * value

    def sse(start, stop):
        count = stop - start
        total = prefix[stop] - prefix[start]
        return max(0.0, prefix_sq[stop] - prefix_sq[start] - total * total / count)

    variance = [[float("inf")] * (classes + 1) for _ in range(n + 1)]
    split = [[0] * (classes + 1) for _ in range(n + 1)]
    variance[0][0] = 0.0
    for k in range(1, classes + 1):
        for end in range(k, n - (classes - k) + 1):
            best = float("inf")
            best_start = k - 1
            for start in range(k - 1, end):
                cost = variance[start][k - 1] + sse(start, end)
                if cost < best:
                    best = cost
                    best_start = start
            variance[end][k] = best
            split[end][k] = best_start
    bounds = []
    end = n
    for k in range(classes, 1, -1):
        start = split[end][k]
        bounds.append(values[start - 1])
        end = start
    bounds.reverse()
    return unique_breaks(bounds)


def unique_breaks(breaks):
    """Drop non-increasing and non-finite breakpoints.

    :param list breaks: Candidate upper bounds
    :return: Strictly increasing finite breakpoints
    :rtype: list[float]
    """
    result = []
    for value in breaks:
        if math.isfinite(value) and (not result or value > result[-1] + TOL):
            result.append(value)
    return result


def compute_breaks(values, method, classes):
    """Compute breakpoints for the requested discretization method.

    :param list values: Unsorted sample values
    :param str method: One of quantile, equal, natural, geometric, stddev
    :param int classes: Requested number of strata
    :return: Strictly increasing upper bounds
    :rtype: list[float]
    """
    ordered = sorted(values)
    if len(ordered) < 2 or ordered[0] == ordered[-1]:
        return []
    if method == "natural":
        ordered = sample_values(ordered, JENKS_SAMPLE)
    functions = {
        "quantile": quantile_breaks,
        "equal": equal_breaks,
        "natural": natural_breaks,
        "geometric": geometric_breaks,
        "stddev": stddev_breaks,
    }
    return functions[method](ordered, classes)


def encode_expression(raster_name, breaks):
    """Build a GRASS mapcalc expression assigning integer stratum codes.

    :param str raster_name: Name of the factor raster map
    :param list breaks: Strictly increasing upper bounds
    :return: Nested mapcalc conditional expression
    :rtype: str
    """
    if not breaks:
        return f"if(isnull({raster_name}), null(), 1)"
    clause = str(len(breaks) + 1)
    for code in range(len(breaks), 0, -1):
        clause = f"if({raster_name} <= {breaks[code - 1]:.12g}, {code}, {clause})"
    return f"if(isnull({raster_name}), null(), {clause})"


def attempt(message):
    """Print a translatable message when GRASS is available.

    :param str message: Message text
    """
    if gs is not None:
        gs.message(message)


def warning(message):
    """Print a translatable warning when GRASS is available.

    :param str message: Warning text
    """
    if gs is not None:
        gs.warning(message)


def fatal(message):
    """Abort with a translatable error when GRASS is available.

    :param str message: Error text
    :raises RuntimeError: If GRASS is not loaded
    """
    if gs is None:
        raise RuntimeError(message)
    gs.fatal(message)


def check_map(map_name):
    """Verify that a raster map exists in the current GRASS session.

    :param str map_name: Raster map name, optionally with mapset
    :return: Fully qualified map name
    :rtype: str
    """
    found = gs.find_file(map_name, element="raster")
    if not found["file"]:
        fatal(_("Raster map <{}> not found.").format(map_name))
    return found["fullname"]


def decode_process_output(value):
    """Decode subprocess output independently of GRASS text-mode defaults.

    GRASS 8.6 sets text mode by default in grass.script.Popen, whereas older
    releases return bytes. Both forms are accepted here.

    :param value: A line or stdout/stderr buffer from a subprocess
    :return: Decoded text
    :rtype: str
    """
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value if isinstance(value, str) else ""


def stream_factor_values(map_name, limit=DISCRETIZATION_SAMPLE):
    """Stream up to limit deterministically sampled values from a raster map.

    :param str map_name: Raster map name
    :param int limit: Maximum number of values to return
    :return: Sampled non-NULL cell values
    :rtype: list[float]
    """
    proc = gs.start_command(
        "r.stats",
        flags="1n",
        input=map_name,
        separator="pipe",
        quiet=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    values = []
    rng = random.Random(20261230)
    seen = 0
    assert proc.stdout is not None
    for raw_line in proc.stdout:
        line = decode_process_output(raw_line).strip()
        if not line:
            continue
        value = float(line.split("|")[0])
        seen += 1
        if len(values) < limit:
            values.append(value)
        else:
            candidate = rng.randrange(seen)
            if candidate < limit:
                values[candidate] = value
    proc.wait()
    if proc.returncode:
        stderr = decode_process_output(proc.stderr.read()) if proc.stderr else ""
        fatal(
            _("Failed to read values from raster map <{}>: {}").format(map_name, stderr)
        )
    values.sort()
    return values


def stream_accumulate(map_names):
    """Stream co-valid response and stratum cell values into an accumulator.

    All input maps are read by r.stats row by row inside GRASS, so the memory
    footprint is proportional to the number of strata rather than to the
    number of cells. The user's current region and mask are respected.

    :param list map_names: First map is Y, remaining maps are stratum codes
    :return: Populated accumulator
    :rtype: StreamAccumulator
    """
    acc = StreamAccumulator()
    proc = gs.start_command(
        "r.stats",
        flags="1n",
        input=map_names,
        separator="pipe",
        quiet=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    expected = len(map_names)
    assert proc.stdout is not None
    for raw_line in proc.stdout:
        fields = decode_process_output(raw_line).rstrip("\n").split("|")
        if len(fields) != expected:
            continue
        try:
            value = float(fields[0])
            keys = tuple(int(field) for field in fields[1:])
        except ValueError:
            continue
        acc.add(keys[0] if len(keys) == 1 else keys, value)
    proc.wait()
    if proc.returncode:
        stderr = decode_process_output(proc.stderr.read()) if proc.stderr else ""
        fatal(
            _("Failed to aggregate raster maps <{}>: {}").format(
                ", ".join(map_names), stderr
            )
        )
    return acc


def temporary_name(prefix):
    """Create a unique temporary raster map name registered for cleanup.

    :param str prefix: Name prefix
    :return: Temporary map name
    :rtype: str
    """
    name = gs.append_node_pid(prefix)
    atexit.register(remove_raster, name)
    return name


def remove_raster(name):
    """Remove a temporary raster map if it exists.

    :param str name: Raster map name
    """
    if gs is None:
        return
    gs.run_command("g.remove", flags="f", type="raster", name=name, quiet=True)


def stratify_factor(map_name, method, classes, custom_breaks, response, min_strata_n):
    """Build an integer stratum-code raster for a continuous or categorical factor.

    :param str map_name: Fully qualified factor raster name
    :param str method: Discretization method
    :param int classes: Number of strata
    :param list custom_breaks: Custom breakpoints or None
    :param str response: Fully qualified response raster name
    :param int min_strata_n: Minimum cell support per stratum for auto selection
    :return: Tuple (stratum map name, method used, breakpoints, warning text)
    :rtype: tuple[str, str, list[float], str | None]
    """
    info = gs.raster_info(map_name)
    is_integer = info["datatype"] == "CELL"
    note = None
    if custom_breaks is not None:
        breaks = custom_breaks
        used_method = "custom"
    elif method == "categorical":
        if not is_integer:
            fatal(
                _(
                    "Factor <{}> is not an integer raster; "
                    "categorical discretization requires integer categories."
                ).format(map_name)
            )
        return map_name, "categorical", [], None
    elif method == "auto":
        return auto_stratify(map_name, classes, response, min_strata_n, is_integer)
    else:
        limit = JENKS_SAMPLE if method == "natural" else DISCRETIZATION_SAMPLE
        values = stream_factor_values(map_name, limit=limit)
        if method == "geometric" and values and min(values) <= 0.0:
            note = _("Non-positive values found; falling back to equal interval.")
            method = "equal"
        breaks = compute_breaks(values, method, classes)
        used_method = method
        if not breaks:
            note = _("No distinct breakpoints found; using a single stratum.")
    stratum_map = temporary_name("tmp_gdet_stratum")
    gs.mapcalc(f"{stratum_map} = {encode_expression(map_name, breaks)}", overwrite=True)
    return stratum_map, used_method, breaks, note


def auto_stratify(map_name, max_classes, response, min_strata_n, is_integer):
    """Select discretization method and class count with a parsimony criterion.

    :param str map_name: Fully qualified factor raster name
    :param int max_classes: Maximum number of strata to evaluate
    :param str response: Fully qualified response raster name
    :param int min_strata_n: Minimum cell support per stratum
    :param bool is_integer: Whether the factor raster stores integer categories
    :return: Tuple (stratum map name, 'auto:<method>:<k>', breakpoints, note)
    :rtype: tuple[str, str, list[float], str | None]
    """
    candidates = ("quantile", "equal", "natural", "geometric")
    values = stream_factor_values(map_name, limit=DISCRETIZATION_SAMPLE)
    best = None
    best_score = float("inf")
    trial = temporary_name("tmp_gdet_auto")

    def consider(candidate_map, label, breaks):
        nonlocal best, best_score
        acc = stream_accumulate([response, candidate_map])
        if acc.total.n == 0 or acc.sst <= 0.0 or len(acc.strata) < 2:
            return
        if min(item.n for item in acc.strata.values()) < min_strata_n:
            return
        q = max(0.0, min(1.0, 1.0 - acc.ssw / acc.sst))
        layers = len(acc.strata)
        score = acc.total.n * math.log(max(1.0 - q, 1e-300)) + layers * math.log(
            acc.total.n
        )
        if score < best_score:
            best_score = score
            best = (label, list(breaks), layers)

    if is_integer:
        info = gs.raster_info(map_name)
        distinct_count = int(info["max"]) - int(info["min"]) + 1
        if 2 <= distinct_count <= max_classes:
            consider(map_name, "categorical", [])
    for class_count in range(2, min(max_classes, 20) + 1):
        for method in candidates:
            if method == "geometric" and values and min(values) <= 0.0:
                continue
            breaks = compute_breaks(values, method, class_count)
            if len(breaks) != class_count - 1:
                continue
            gs.mapcalc(
                f"{trial} = {encode_expression(map_name, breaks)}", overwrite=True
            )
            consider(trial, f"{method}:{class_count}", breaks)
    if best is None:
        stratum_map = temporary_name("tmp_gdet_stratum")
        gs.mapcalc(f"{stratum_map} = 1", overwrite=True)
        return (
            stratum_map,
            "auto:none",
            [],
            _(
                "Automatic discretization found no valid stratification; using one stratum."
            ),
        )
    label, breaks, layers = best
    if label == "categorical":
        stratum_map = map_name
    else:
        stratum_map = temporary_name("tmp_gdet_stratum")
        gs.mapcalc(
            f"{stratum_map} = {encode_expression(map_name, breaks)}", overwrite=True
        )
    note = _("Automatic discretization selected {} with {} strata.").format(
        label, layers
    )
    return stratum_map, f"auto:{label}", breaks, note


def build_factor_results(names, factor_meta, accs, test):
    """Assemble factor detector results.

    :param list names: Factor names
    :param dict factor_meta: Per-factor method and breakpoint metadata
    :param dict accs: Per-factor StreamAccumulator
    :param str test: Significance test name
    :return: List of factor result dictionaries
    :rtype: list[dict]
    """
    results = []
    for name in names:
        stats = q_statistics(accs[name]["acc"], test=test)
        meta = factor_meta[name]
        stats.update(
            {
                "factor": name,
                "method": meta["method"],
                "breaks": meta["breaks"],
                "low_support_strata": sum(
                    1
                    for item in accs[name]["acc"].strata.values()
                    if item.n < meta["min_strata_n"]
                ),
            }
        )
        results.append(stats)
    return results


def build_interaction_results(names, accs, response):
    """Assemble interaction detector results for all unique factor pairs.

    :param list names: Factor names
    :param dict accs: Per-factor StreamAccumulator
    :param str response: Response raster name
    :return: List of interaction result dictionaries
    :rtype: list[dict]
    """
    results = []
    for i, first in enumerate(names):
        for second in names[i + 1 :]:
            acc = stream_accumulate(
                [response, accs[first]["stratum_map"], accs[second]["stratum_map"]]
            )
            pair = q_statistics(acc, test="none")
            q1 = accs[first]["q"]
            q2 = accs[second]["q"]
            q12 = pair["q"]
            code, label, boundary = classify_interaction(q1, q2, q12)
            results.append(
                {
                    "factor_1": first,
                    "factor_2": second,
                    "q1": q1,
                    "q2": q2,
                    "q12": q12,
                    "combined_layers": pair["layers"],
                    "combined_n": pair["n"],
                    "interaction": code,
                    "label": label,
                    "boundary": boundary,
                }
            )
    return results


def build_risk_results(names, accs, padjust, alpha):
    """Assemble risk detector pairwise Welch t-tests for each factor.

    :param list names: Factor names
    :param dict accs: Per-factor StreamAccumulator
    :param str padjust: Multiple-testing correction method
    :param float alpha: Significance level
    :return: List of risk result dictionaries
    :rtype: list[dict]
    """
    results = []
    for name in names:
        strata = accs[name]["acc"].strata
        keys = sorted(strata)
        pairs = [(a, b) for idx, a in enumerate(keys) for b in keys[idx + 1 :]]
        raw = [welch_t(strata[a], strata[b]) for a, b in pairs]
        adjusted = adjust_pvalues([item[2] for item in raw], padjust)
        for (a, b), (t_stat, df, p_value), p_adj in zip(pairs, raw, adjusted):
            results.append(
                {
                    "factor": name,
                    "stratum_a": a,
                    "stratum_b": b,
                    "mean_a": strata[a].mean,
                    "mean_b": strata[b].mean,
                    "n_a": strata[a].n,
                    "n_b": strata[b].n,
                    "t_stat": t_stat,
                    "df": df,
                    "p_value": p_value,
                    "p_adjust": p_adj,
                    "significant": p_adj < alpha,
                }
            )
    return results


def build_ecological_results(names, accs, alpha):
    """Assemble ecological detector F-tests for all unique factor pairs.

    :param list names: Factor names
    :param dict accs: Per-factor StreamAccumulator
    :param float alpha: Significance level
    :return: List of ecological result dictionaries
    :rtype: list[dict]
    """
    results = []
    for i, first in enumerate(names):
        for second in names[i + 1 :]:
            f_stat, df1, df2, p_value = ecological_f(
                accs[first]["acc"], accs[second]["acc"]
            )
            results.append(
                {
                    "factor_1": first,
                    "factor_2": second,
                    "f_stat": f_stat,
                    "df1": df1,
                    "df2": df2,
                    "p_value": p_value,
                    "significant": p_value < alpha,
                    "different": p_value < alpha,
                }
            )
    return results


def format_number(value, digits=6):
    """Format a float for reports, preserving special values.

    :param value: Numeric value or None
    :param int digits: Number of decimals
    :return: Formatted string
    :rtype: str
    """
    if value is None:
        return ""
    if isinstance(value, float) and math.isinf(value):
        return "inf" if value > 0 else "-inf"
    return f"{value:.{digits}g}"


def report_csv(results):
    """Render all detector results as a single tidy CSV table.

    :param dict results: Dictionary with keys factor, interaction, risk, ecological
    :return: CSV text
    :rtype: str
    """
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "detector",
            "factor",
            "factor_2",
            "stratum_a",
            "stratum_b",
            "statistic",
            "value",
            "p_value",
            "p_adjust",
            "significant",
            "details",
        ]
    )
    for item in results.get("factor", []):
        details = (
            f"method={item['method']};L={item['layers']};N={item['n']};"
            f"F={format_number(item['f_stat'])};df1={item['df1']};df2={item['df2']};"
            f"ncp={format_number(item['ncp'])};low_support_strata="
            f"{item['low_support_strata']};breaks="
            f"{','.join(format_number(b) for b in item['breaks'])}"
        )
        writer.writerow(
            [
                "factor",
                item["factor"],
                "",
                "",
                "",
                "q",
                format_number(item["q"], 9),
                format_number(item["p_value"]),
                "",
                item["p_value"] < results["alpha"]
                if item["p_value"] is not None
                else "",
                details,
            ]
        )
    for item in results.get("interaction", []):
        details = (
            f"q1={format_number(item['q1'], 9)};q2={format_number(item['q2'], 9)};"
            f"combined_layers={item['combined_layers']};combined_n={item['combined_n']};"
            f"type_en={item['label']};boundary={item['boundary']}"
        )
        writer.writerow(
            [
                "interaction",
                item["factor_1"],
                item["factor_2"],
                "",
                "",
                "q12",
                format_number(item["q12"], 9),
                "",
                "",
                "",
                details,
            ]
        )
    for item in results.get("risk", []):
        details = (
            f"mean_a={format_number(item['mean_a'], 9)};"
            f"mean_b={format_number(item['mean_b'], 9)};"
            f"n_a={item['n_a']};n_b={item['n_b']};df={format_number(item['df'])}"
        )
        writer.writerow(
            [
                "risk",
                item["factor"],
                "",
                item["stratum_a"],
                item["stratum_b"],
                "t",
                format_number(item["t_stat"], 9),
                format_number(item["p_value"]),
                format_number(item["p_adjust"]),
                item["significant"],
                details,
            ]
        )
    for item in results.get("ecological", []):
        details = f"df1={item['df1']};df2={item['df2']};different={item['different']}"
        writer.writerow(
            [
                "ecological",
                item["factor_1"],
                item["factor_2"],
                "",
                "",
                "F",
                format_number(item["f_stat"], 9),
                format_number(item["p_value"]),
                "",
                item["significant"],
                details,
            ]
        )
    return buf.getvalue()


def json_safe(value):
    """Convert non-finite floats into JSON-safe strings.

    :param value: Arbitrary result value
    :return: JSON-serializable value
    """
    if isinstance(value, float):
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        if math.isnan(value):
            return None
        return value
    if isinstance(value, dict):
        return {key: json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_safe(item) for item in value]
    return value


def report_json(results):
    """Render all detector results as structured JSON.

    :param dict results: Dictionary with detector results
    :return: JSON text
    :rtype: str
    """
    payload = {
        key: results.get(key, [])
        for key in ("factor", "interaction", "risk", "ecological")
    }
    payload["settings"] = {
        "alpha": results["alpha"],
        "test": results["test"],
        "padjust": results["padjust"],
    }
    return json.dumps(json_safe(payload), indent=2, allow_nan=False) + "\n"


def report_markdown(results):
    """Render all detector results as a readable Markdown report.

    :param dict results: Dictionary with detector results
    :return: Markdown text
    :rtype: str
    """
    lines = [
        "# Geodetector report",
        "",
        (
            f"Significance test: `{results['test']}`, alpha: `{results['alpha']}`, "
            f"risk p-adjustment: `{results['padjust']}`."
        ),
        "",
    ]
    if results.get("factor"):
        lines.extend(
            [
                "## Factor detector",
                "",
                "| Factor | Method | L | N | q | F | p |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for item in results["factor"]:
            lines.append(
                f"| `{item['factor']}` | `{item['method']}` | {item['layers']} | "
                f"{item['n']} | {format_number(item['q'], 6)} | "
                f"{format_number(item['f_stat'])} | {format_number(item['p_value'])} |"
            )
        lines.append("")
    if results.get("interaction"):
        lines.extend(
            [
                "## Interaction detector",
                "",
                "| Factor 1 | Factor 2 | q1 | q2 | q(X1 and X2) | Interaction |",
                "| --- | --- | ---: | ---: | ---: | --- |",
            ]
        )
        for item in results["interaction"]:
            lines.append(
                f"| `{item['factor_1']}` | `{item['factor_2']}` | "
                f"{format_number(item['q1'], 6)} | {format_number(item['q2'], 6)} | "
                f"{format_number(item['q12'], 6)} | {item['label']} |"
            )
        lines.append("")
    if results.get("risk"):
        lines.extend(
            [
                "## Risk detector",
                "",
                "| Factor | Stratum A | Stratum B | Mean A | Mean B | t | p adj | Significant |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
            ]
        )
        for item in results["risk"]:
            lines.append(
                f"| `{item['factor']}` | {item['stratum_a']} | {item['stratum_b']} | "
                f"{format_number(item['mean_a'], 6)} | {format_number(item['mean_b'], 6)} | "
                f"{format_number(item['t_stat'])} | {format_number(item['p_adjust'])} | "
                f"{'yes' if item['significant'] else 'no'} |"
            )
        lines.append("")
    if results.get("ecological"):
        lines.extend(
            [
                "## Ecological detector",
                "",
                "| Factor 1 | Factor 2 | F | p | Difference |",
                "| --- | --- | ---: | ---: | --- |",
            ]
        )
        for item in results["ecological"]:
            lines.append(
                f"| `{item['factor_1']}` | `{item['factor_2']}` | "
                f"{format_number(item['f_stat'])} | {format_number(item['p_value'])} | "
                f"{'yes' if item['different'] else 'no'} |"
            )
        lines.append("")
    return "\n".join(lines)


def write_risk_raster(output_name, stratum_map, acc, response):
    """Write stratum mean response values to a raster map.

    :param str output_name: Output raster name
    :param str stratum_map: Stratum-code raster name
    :param StreamAccumulator acc: Accumulator with stratum means
    :param str response: Response raster name, used for history metadata
    """
    keys = sorted(acc.strata)
    inner = "null()"
    for code in reversed(keys):
        mean = acc.strata[code].mean
        inner = f"if({stratum_map} == {code}, {mean:.12g}, {inner})"
    expression = (
        f"{output_name} = if(isnull({stratum_map}) || isnull({response}), "
        f"null(), {inner})"
    )
    gs.mapcalc(expression, overwrite=os.environ.get("GRASS_OVERWRITE") == "1")
    gs.raster_history(output_name, overwrite=True)


def parse_custom_breaks(text, count):
    """Parse semicolon-separated breakpoints per factor.

    :param str text: Custom breakpoints string
    :param int count: Number of factors
    :return: List of breakpoint lists, or None if not provided
    :rtype: list[list[float]] | None
    """
    if not text:
        return None
    groups = text.split("|")
    if len(groups) != count:
        fatal(
            _(
                "Custom breaks must provide one group per factor ({} expected, {} given)."
            ).format(count, len(groups))
        )
    result = []
    for group in groups:
        group = group.strip()
        if not group:
            result.append([])
            continue
        try:
            values = [float(item.strip()) for item in group.split(";") if item.strip()]
        except ValueError:
            fatal(_("Custom breaks must contain numeric values only."))
        result.append(unique_breaks(values))
    return result


def main():
    """Run the Geodetector analysis."""
    options, flags = gs.parser()
    response = check_map(options["response"])
    names = [item.strip() for item in options["factors"].split(",") if item.strip()]
    if not names:
        fatal(_("At least one factor raster map is required."))
    if len(names) > MAX_FACTORS:
        fatal(_("At most {} factor maps are supported.").format(MAX_FACTORS))
    factors = [check_map(name) for name in names]
    if len(set(factors)) != len(factors):
        fatal(_("Factor raster maps must be distinct."))
    if response in factors:
        fatal(_("Response raster map must not be listed as a factor."))

    method = options["method"]
    classes = int(options["classes"])
    test = options["test"]
    padjust = options["padjust"]
    alpha = float(options["alpha"])
    min_strata_n = int(options["min_strata_n"])
    detectors = set(options["detectors"].split(","))
    report_format = options["format"]
    output_file = options["output"]
    risk_output = options["risk_raster"]
    custom = parse_custom_breaks(options["breaks"], len(names))

    overwrite = os.environ.get("GRASS_OVERWRITE") == "1"
    if output_file and os.path.exists(output_file) and not overwrite:
        fatal(
            _("Output file <{}> already exists. Use --overwrite to replace it.").format(
                output_file
            )
        )
    if (
        risk_output
        and gs.find_file(risk_output, element="raster")["file"]
        and not overwrite
    ):
        fatal(
            _("Raster map <{}> already exists. Use --overwrite to replace it.").format(
                risk_output
            )
        )

    factor_meta = {}
    accs = {}
    for idx, (name, factor) in enumerate(zip(names, factors)):
        stratum_map, used_method, breaks, note = stratify_factor(
            factor,
            method,
            classes,
            custom[idx] if custom else None,
            response,
            min_strata_n,
        )
        if note:
            warning(note)
        acc = stream_accumulate([response, stratum_map])
        if acc.total.n == 0:
            fatal(_("No co-valid cells between <{}> and <{}>.").format(response, name))
        if acc.sst <= 0.0:
            fatal(
                _(
                    "Response raster <{}> has zero variance; q-statistic is undefined."
                ).format(response)
            )
        stats = q_statistics(acc, test=test)
        if stats["layers"] < 2:
            warning(_("Factor <{}> produced fewer than two strata.").format(name))
        factor_meta[name] = {
            "method": used_method,
            "breaks": breaks,
            "min_strata_n": min_strata_n,
        }
        accs[name] = {"acc": acc, "stratum_map": stratum_map, **stats}

    results = {"alpha": alpha, "test": test, "padjust": padjust}
    if "factor" in detectors:
        results["factor"] = build_factor_results(names, factor_meta, accs, test)
    if "interaction" in detectors and len(names) > 1:
        results["interaction"] = build_interaction_results(names, accs, response)
    if "risk" in detectors:
        results["risk"] = build_risk_results(names, accs, padjust, alpha)
    if "ecological" in detectors and len(names) > 1:
        results["ecological"] = build_ecological_results(names, accs, alpha)

    renderers = {
        "csv": report_csv,
        "json": report_json,
        "markdown": report_markdown,
    }
    text = renderers[report_format](results)
    if output_file:
        with open(output_file, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        attempt(_("Report written to <{}>.").format(output_file))
    else:
        sys.stdout.write(text)

    if risk_output:
        factor_results = results.get("factor") or build_factor_results(
            names, factor_meta, accs, test
        )
        valid = [item for item in factor_results if item["layers"] > 1]
        if not valid:
            fatal(_("No multi-stratum factor available for risk raster output."))
        strongest = max(valid, key=lambda item: item["q"])
        write_risk_raster(
            risk_output,
            accs[strongest["factor"]]["stratum_map"],
            accs[strongest["factor"]]["acc"],
            response,
        )
        attempt(
            _("Risk raster <{}> created from factor <{}>.").format(
                risk_output, strongest["factor"]
            )
        )

    if not flags["s"] and results.get("factor"):
        lines = [_("Factor detector q-values:")]
        for item in sorted(results["factor"], key=lambda row: row["q"], reverse=True):
            lines.append("  {}: q={:.4f}".format(item["factor"], item["q"]))
        attempt("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
