#!/usr/bin/env python3
#
############################################################################
#
# MODULE:       r.predmodel.evaluate
# AUTHOR(S):    Isaac I. Ullah
# PURPOSE:      Automates weighted-boolean predictive model generation,
#               sampling at test sites, and goodness-of-fit validation.
# COPYRIGHT:    (C) 2026 by the GRASS Development Team
#
#               This program is free software under the GNU General
#               Public License (>=v2). Read the file COPYING that
#               comes with GRASS for details.
#
############################################################################

#%module
#% description: Constructs, weights, and validates boolean predictive models against test point sites. sites.
#% keyword: raster
#% keyword: vector
#% keyword: predictive modeling
#% keyword: archaeology
#% keyword: validation
#%end

#%option G_OPT_R_INPUTS
#% key: input
#% description: Comma-separated list of binary (0/1) input raster maps
#% required: yes
#%end

#%option G_OPT_V_INPUT
#% key: test_sites
#% description: Vector points map of testing/validation sites
#% required: yes
#%end

#%option
#% key: max_weight
#% type: integer
#% description: Maximum integer weight to test per input layer (e.g., 2 tests 1x and 2x weights)
#% answer: 2
#% required: yes
#%end

#%option
#% key: eps
#% type: double
#% description: Small probability floor applied before log/geometric mean to handle exact 0.0 misses
#% answer: 0.0001
#% required: no
#%end

#%option
#% key: sort_by
#% type: string
#% description: Evaluation metric or column used to rank and sort the output table
#% options: geom_mean,site_mean,site_sd,zero_hits,zero_pct,land_mean,kvamme_gain,log_lik,weights
#% answer: geom_mean
#% required: no
#%end

#%option
#% key: output_prefix
#% type: string
#% description: Optional prefix to save all generated suitability rasters (e.g., pred_model_)
#% required: no
#%end

#%option G_OPT_R_OUTPUT
#% key: top_map
#% description: Optional name to save the first-ranked suitability raster (per sort_by and -a)
#% required: no
#%end

#%option G_OPT_F_OUTPUT
#% key: csv
#% description: Optional file path to export the full validation results table as CSV
#% required: no
#%end

#%flag
#% key: a
#% description: Sort results in ascending order instead of descending
#%end

#%flag
#% key: w
#% description: Append the weight combination suffix (e.g., _1_2_1_2) to the top_map name
#%end

#%flag
#% key: q
#% description: Suppress printing the human-readable results table to the terminal/output window
#%end

#%flag
#% key: s
#% description: Keep duplicate scaled weight combinations (e.g., [2,2,2,2] vs. [1,1,1,1])
#%end

import csv
import itertools
import math
from functools import reduce

import numpy as np
import grass.script as gscript


def generate_weight_combos(n_layers, max_weight, deduplicate=True):
    """Generate integer weight combinations from 1 to max_weight per layer.

    When deduplicate is True, each weight tuple is reduced by its greatest
    common divisor (GCD) so proportional duplicates such as (2, 2, 2, 2) and
    (1, 1, 1, 1)—which yield identical normalized [0.0, 1.0] rasters—are only
    evaluated once.

    Args:
        n_layers: Number of binary input raster layers.
        max_weight: Maximum integer weight to test for each layer (>= 1).
        deduplicate: Whether to remove proportionally identical weight tuples.

    Returns:
        List of integer weight tuples, each of length n_layers.
    """
    raw_combinations = itertools.product(range(1, max_weight + 1), repeat=n_layers)
    if not deduplicate:
        return list(raw_combinations)

    seen_normalized = set()
    unique_combinations = []
    for weight_tuple in raw_combinations:
        common_divisor = reduce(math.gcd, weight_tuple)
        normalized_weights = tuple(weight // common_divisor for weight in weight_tuple)
        if normalized_weights not in seen_normalized:
            seen_normalized.add(normalized_weights)
            unique_combinations.append(normalized_weights)
    return unique_combinations


def get_test_site_coords(vector_map):
    """Extract point coordinates from a GRASS vector map as 'east north' strings.

    r.what expects space-separated coordinate pairs on stdin, so we export
    point geometry using separator='space' via v.out.ascii.

    Args:
        vector_map: Name of the GRASS vector points map.

    Returns:
        List of 'east north' coordinate strings.
    """
    ascii_output = gscript.read_command(
        "v.out.ascii",
        input=vector_map,
        type="point",
        format="point",
        separator="space",
        quiet=True,
    )
    coordinate_pairs = []
    for line in ascii_output.strip().splitlines():
        columns = line.split()
        if len(columns) >= 2:
            coordinate_pairs.append(f"{columns[0]} {columns[1]}")

    if not coordinate_pairs:
        gscript.fatal(f"No point features found in vector map <{vector_map}>.")
    return coordinate_pairs


def sample_raster_at_points(raster_map, coordinate_pairs):
    """Sample raster cell values at the given coordinates using r.what.

    Using r.what with feed_command avoids modifying the test_sites vector
    attribute table across dozens or hundreds of model iterations.

    Args:
        raster_map: Name of the GRASS raster map to sample.
        coordinate_pairs: Sequence of 'east north' coordinate strings.

    Returns:
        1-D numpy float array of sampled values (NaN for null cells).
    """
    stdin_payload = "\n".join(coordinate_pairs).encode("utf-8")
    process = gscript.feed_command(
        "r.what",
        map=raster_map,
        separator="comma",
        null_value="nan",
        stdout=gscript.PIPE,
        quiet=True,
    )
    stdout_data, _ = process.communicate(stdin_payload)
    if isinstance(stdout_data, bytes):
        stdout_data = stdout_data.decode("utf-8")

    sampled_values = []
    for line in stdout_data.strip().splitlines():
        columns = line.split(",")
        if len(columns) >= 4:
            try:
                sampled_values.append(float(columns[3]))
            except ValueError:
                sampled_values.append(np.nan)
    return np.array(sampled_values, dtype=float)


def compute_metrics(probs, land_mean, eps):
    """Calculate goodness-of-fit metrics for a single predictive model run.

    Exact 0.0 site probabilities are floored to ``eps`` before taking natural
    logarithms so a single miss does not collapse the geometric mean to zero.
    Keeping ``eps`` constant across runs preserves relative model rankings.

    Args:
        probs: 1-D numpy array of suitability values sampled at test sites.
        land_mean: Mean suitability value across the full modeled landscape.
        eps: Small positive floor applied before log/geometric mean calculations.

    Returns:
        Dictionary of summary validation metrics.
    """
    valid_probabilities = probs[~np.isnan(probs)]
    site_count = len(valid_probabilities)

    if site_count == 0:
        return {
            "n_sites": 0,
            "site_mean": np.nan,
            "site_sd": np.nan,
            "geom_mean": np.nan,
            "log_lik": np.nan,
            "zero_hits": 0,
            "zero_pct": np.nan,
            "land_mean": land_mean,
            "kvamme_gain": np.nan,
        }

    site_mean = float(np.mean(valid_probabilities))
    # Use sample standard deviation (ddof=1) when more than one site exists
    site_sd = float(np.std(valid_probabilities, ddof=1)) if site_count > 1 else 0.0

    zero_hits = int(np.sum(valid_probabilities == 0.0))
    zero_pct = 100.0 * zero_hits / site_count

    floored_probabilities = np.maximum(valid_probabilities, eps)
    log_probabilities = np.log(floored_probabilities)
    log_likelihood = float(np.sum(log_probabilities))
    geometric_mean = float(np.exp(np.mean(log_probabilities)))

    # Kvamme's Gain: 1 - (landscape mean / site arithmetic mean)
    kvamme_gain = (
        float(1.0 - (land_mean / site_mean)) if site_mean > 0 else np.nan
    )

    return {
        "n_sites": site_count,
        "site_mean": site_mean,
        "site_sd": site_sd,
        "geom_mean": geometric_mean,
        "log_lik": log_likelihood,
        "zero_hits": zero_hits,
        "zero_pct": zero_pct,
        "land_mean": land_mean,
        "kvamme_gain": kvamme_gain,
    }


def sort_results(results, sort_by, ascending=False):
    """Sort model evaluation rows by a numeric metric or integer weight tuple.

    Sorting weights as integer tuples ensures natural numeric ordering
    (e.g., 1:2 sorts before 1:10). NaN values are always placed at the end
    regardless of sort direction.

    Args:
        results: List of result dictionaries produced by the main loop.
        sort_by: Dictionary key name to sort on.
        ascending: If True, sort smallest-to-largest; otherwise largest-to-smallest.

    Returns:
        New sorted list of result dictionaries.
    """
    if sort_by == "weights":
        def weight_sort_key(row):
            return tuple(int(w) for w in row["weights"].split(":"))

        return sorted(results, key=weight_sort_key, reverse=not ascending)

    def numeric_sort_key(row):
        value = row[sort_by]
        is_nan = isinstance(value, float) and math.isnan(value)
        if is_nan:
            return (1, 0.0)
        return (0, value if ascending else -value)

    return sorted(results, key=numeric_sort_key)


def build_mapcalc_expression(output_raster, input_rasters, weights):
    """Construct the r.mapcalc weighted-average expression string."""
    weight_sum = float(sum(weights))
    weighted_terms = [
        f"({raster_name} * {weight})"
        for raster_name, weight in zip(input_rasters, weights)
    ]
    return f"{output_raster} = ({' + '.join(weighted_terms)}) / {weight_sum}"


def print_results_table(results):
    """Print all ranked model results in a formatted, human-readable table."""
    header = (
        f"{'Rank':<5} {'Weights':<16} {'GM':>7} {'Mean':>7} {'SD':>7} "
        f"{'Zeros':>6} {'Zero%':>7} {'LandM':>7} {'Gain':>7} {'LogLik':>9}"
    )
    print("\n" + header)
    print("-" * len(header))
    for rank, row in enumerate(results, start=1):
        print(
            f"{rank:<5} {row['weights']:<16} "
            f"{row['geom_mean']:7.4f} {row['site_mean']:7.4f} {row['site_sd']:7.4f} "
            f"{row['zero_hits']:6d} {row['zero_pct']:6.1f}% "
            f"{row['land_mean']:7.4f} {row['kvamme_gain']:7.4f} {row['log_lik']:9.2f}"
        )


def write_results_csv(results, csv_path):
    """Write the complete ranked validation results table to a CSV file."""
    column_names = [
        "rank",
        "model_id",
        "weights",
        "raster_name",
        "n_sites",
        "geom_mean",
        "site_mean",
        "site_sd",
        "zero_hits",
        "zero_pct",
        "land_mean",
        "kvamme_gain",
        "log_lik",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=column_names)
        writer.writeheader()
        for rank, row in enumerate(results, start=1):
            writer.writerow({"rank": rank, **row})


def main():
    """Parse GRASS CLI/GUI arguments, run model iterations, and output results."""
    options, flags = gscript.parser()

    input_rasters = [
        name.strip() for name in options["input"].split(",") if name.strip()
    ]
    test_sites_map = options["test_sites"]
    max_weight = int(options["max_weight"])
    probability_floor = float(options["eps"])
    sort_by = options["sort_by"]
    output_prefix = options["output_prefix"]
    top_map_name = options["top_map"]
    csv_output_path = options["csv"]

    sort_ascending = flags["a"]
    append_weight_suffix = flags["w"]
    suppress_terminal_table = flags["q"]
    deduplicate_weights = not flags["s"]

    if max_weight < 1:
        gscript.fatal("The 'max_weight' option must be >= 1.")

    site_coordinates = get_test_site_coords(test_sites_map)
    weight_combinations = generate_weight_combos(
        n_layers=len(input_rasters),
        max_weight=max_weight,
        deduplicate=deduplicate_weights,
    )
    total_models = len(weight_combinations)

    gscript.message(
        f"Evaluating {total_models} weight combinations across "
        f"{len(input_rasters)} binary layers ({len(site_coordinates)} test sites)..."
    )

    scratch_raster = f"tmp_predmodel_{gscript.tempname(8)}"
    evaluation_results = []

    try:
        for model_id, weights in enumerate(weight_combinations, start=1):
            weight_suffix = "_".join(str(w) for w in weights)
            model_raster = (
                f"{output_prefix}{weight_suffix}" if output_prefix else scratch_raster
            )

            mapcalc_expression = build_mapcalc_expression(
                model_raster, input_rasters, weights
            )
            gscript.mapcalc(mapcalc_expression, overwrite=True, quiet=True)

            univar_stats = gscript.parse_command(
                "r.univar", map=model_raster, flags="g"
            )
            landscape_mean = float(univar_stats["mean"])

            site_probabilities = sample_raster_at_points(
                model_raster, site_coordinates
            )
            metrics = compute_metrics(
                probs=site_probabilities,
                land_mean=landscape_mean,
                eps=probability_floor,
            )

            evaluation_results.append(
                {
                    "model_id": model_id,
                    "weights": ":".join(str(w) for w in weights),
                    "raster_name": model_raster if output_prefix else "",
                    **metrics,
                }
            )
            gscript.percent(model_id, total_models, 1)

        evaluation_results = sort_results(
            evaluation_results, sort_by=sort_by, ascending=sort_ascending
        )

        # Save whichever model landed at rank 1 under the current sort_by / -a settings
        if top_map_name and evaluation_results:
            top_row = evaluation_results[0]
            top_weights = [int(w) for w in top_row["weights"].split(":")]
            weight_suffix = "_".join(str(w) for w in top_weights)
            final_output_name = (
                f"{top_map_name}_{weight_suffix}"
                if append_weight_suffix
                else top_map_name
            )

            top_expression = build_mapcalc_expression(
                final_output_name, input_rasters, top_weights
            )
            gscript.mapcalc(top_expression, overwrite=True, quiet=True)
            gscript.message(
                f"Saved top-ranked model (weights {top_row['weights']}, "
                f"sorted by {sort_by}) to <{final_output_name}>."
            )

    finally:
        # Remove the temporary scratch raster when running in matrix-only mode
        if not output_prefix:
            gscript.run_command(
                "g.remove", type="raster", name=scratch_raster, flags="f", quiet=True
            )

    if not suppress_terminal_table:
        print_results_table(evaluation_results)

    if csv_output_path:
        write_results_csv(evaluation_results, csv_output_path)
        gscript.message(f"Full results table written to {csv_output_path}")


if __name__ == "__main__":
    main()

