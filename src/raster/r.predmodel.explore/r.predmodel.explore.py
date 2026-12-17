#!/usr/bin/env python3
#
############################################################################
#
# MODULE:       r.predmodel.explore
# AUTHOR(S):    Isaac I. Ullah
# PURPOSE:      Summarizes landscape-wide and training-site distributions
#               for continuous and categorical rasters to guide boolean
#               predictive modeling threshold selection.
# COPYRIGHT:    (C) 2026 by the GRASS Development Team
#
#               This program is free software under the GNU General
#               Public License (>=v2). Read the file COPYING that
#               comes with GRASS for details.
#
############################################################################

#%module
#% description: Compares landscape-wide and training-site distributions for continuous and categorical rasters.
#% keyword: raster
#% keyword: vector
#% keyword: predictive modeling
#% keyword: archaeology
#% keyword: statistics
#%end

#%option G_OPT_R_INPUTS
#% key: continuous
#% description: Comma-separated list of continuous landscape raster maps (e.g., slope,aspect,streamdist)
#% required: no
#%end

#%option G_OPT_R_INPUTS
#% key: categorical
#% description: Comma-separated list of categorical/integer raster maps (e.g., geomorphons,landcover)
#% required: no
#%end

#%option G_OPT_V_INPUT
#% key: training_sites
#% description: Optional vector points map of training sites for side-by-side comparison
#% required: no
#%end

#%option G_OPT_M_DIR
#% key: output_dir
#% description: Optional directory to save summary CSV tables and histogram/bar chart PNGs
#% required: no
#%end

#%option
#% key: prefix
#% type: string
#% description: Optional filename prefix for output CSVs and PNGs (e.g., 'scenario1_' for multiple runs in one folder)
#% required: no
#%end

#%option
#% key: bins
#% type: integer
#% description: Number of histogram bins for continuous raster plots
#% answer: 25
#% required: no
#%end

#%flag
#% key: i
#% description: Use bilinear interpolation across the 4 nearest cells for continuous rasters (re-weights over non-null neighbors)
#%end

#%flag
#% key: q
#% description: Suppress printing human-readable summary tables to the terminal/output window
#%end

#%flag
#% key: p
#% description: Skip generating PNG plots when output_dir is specified (CSV tables only)
#%end

#%flag
#% key: c
#% description: Combine all plots into a single composite subplot PNG (summary_composite.png) instead of individual files
#%end

#%rules
#% required: continuous,categorical
#%end

import csv
import math
import os
import re
from collections import Counter

import numpy as np
import grass.script as gscript

RANGE_PATTERN = re.compile(
    r"^\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*-\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*$"
)


def _import_pyplot():
    """Lazily import matplotlib.pyplot with a clear error if unavailable."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        return plt
    except ImportError:
        gscript.fatal(
            "matplotlib is required for PNG plotting. "
            "Install python3-matplotlib or re-run with -p to export CSV only."
        )


def parse_raster_list(option_value):
    """Split a comma-separated GRASS option string into a clean list of map names."""
    if not option_value:
        return []
    return [name.strip() for name in option_value.split(",") if name.strip()]


def check_output_overwrite(output_paths):
    """Verify no output files already exist unless --overwrite is set."""
    existing = [path for path in output_paths if os.path.exists(path)]
    if existing and not gscript.overwrite():
        file_list = ", ".join(os.path.basename(p) for p in existing)
        gscript.fatal(
            f"Output file(s) already exist: {file_list}. "
            "Use --overwrite to overwrite, or specify a different 'prefix' or 'output_dir'."
        )


def get_training_site_coords(vector_map):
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


def sample_raster_bilinear(raster_map, coordinate_pairs):
    """Sample a continuous raster using bilinear interpolation over the 2x2 neighborhood.

    Locates the four surrounding cell centers in the current computational region,
    queries all 4*N coordinates in a single r.what call, and re-weights over valid
    (non-null) neighbors when 1-3 corners are NULL. Returns NaN only when all four
    surrounding cells are NULL.

    Args:
        raster_map: Name of the GRASS continuous raster map to sample.
        coordinate_pairs: Sequence of 'east north' coordinate strings.

    Returns:
        1-D numpy float array of interpolated values (NaN if all 4 neighbors are null).
    """
    region = gscript.region()
    west = float(region["w"])
    north = float(region["n"])
    ewres = float(region["ewres"])
    nsres = float(region["nsres"])

    query_coords = []
    weight_sets = []

    for pair in coordinate_pairs:
        east_str, north_str = pair.split()
        x = float(east_str)
        y = float(north_str)

        # Shift by half a cell to work in cell-center index space
        u = (x - (west + 0.5 * ewres)) / ewres
        v = ((north - 0.5 * nsres) - y) / nsres

        c0 = math.floor(u)
        r0 = math.floor(v)
        c1 = c0 + 1
        r1 = r0 + 1

        dx = u - c0
        dy = v - r0

        # Cell-center coordinates for (r0,c0), (r0,c1), (r1,c0), (r1,c1)
        x0 = west + (c0 + 0.5) * ewres
        x1 = west + (c1 + 0.5) * ewres
        y0 = north - (r0 + 0.5) * nsres
        y1 = north - (r1 + 0.5) * nsres

        query_coords.extend(
            [
                f"{x0} {y0}",
                f"{x1} {y0}",
                f"{x0} {y1}",
                f"{x1} {y1}",
            ]
        )
        weight_sets.append(
            [
                (1.0 - dx) * (1.0 - dy),
                dx * (1.0 - dy),
                (1.0 - dx) * dy,
                dx * dy,
            ]
        )

    raw_values = sample_raster_at_points(raster_map, query_coords)
    interpolated = np.full(len(coordinate_pairs), np.nan, dtype=float)

    for idx, weights in enumerate(weight_sets):
        vals = raw_values[idx * 4 : idx * 4 + 4]
        w_arr = np.array(weights, dtype=float)
        valid_mask = ~np.isnan(vals)
        valid_weight_sum = np.sum(w_arr[valid_mask])
        if valid_weight_sum > 0.0:
            interpolated[idx] = np.sum(vals[valid_mask] * w_arr[valid_mask]) / valid_weight_sum

    return interpolated


def compute_array_stats(values):
    """Compute descriptive summary statistics for a 1-D numeric array.

    Args:
        values: 1-D numpy array (may contain NaNs).

    Returns:
        Dictionary containing n, mean, sd, min, q1, median, q3, and max.
    """
    valid_values = values[~np.isnan(values)]
    count = len(valid_values)
    if count == 0:
        return {
            "n": 0,
            "mean": np.nan,
            "sd": np.nan,
            "min": np.nan,
            "q1": np.nan,
            "median": np.nan,
            "q3": np.nan,
            "max": np.nan,
        }

    q1, median, q3 = np.percentile(valid_values, [25, 50, 75])
    return {
        "n": count,
        "mean": float(np.mean(valid_values)),
        "sd": float(np.std(valid_values, ddof=1)) if count > 1 else 0.0,
        "min": float(np.min(valid_values)),
        "q1": float(q1),
        "median": float(median),
        "q3": float(q3),
        "max": float(q3) if count == 1 else float(np.max(valid_values)),
    }


def get_continuous_landscape_stats(raster_map):
    """Fetch full-landscape summary statistics via r.univar -eg."""
    univar = gscript.parse_command(
        "r.univar", map=raster_map, flags="eg", quiet=True
    )
    return {
        "n": int(univar.get("n", 0)),
        "mean": float(univar.get("mean", np.nan)),
        "sd": float(univar.get("stddev", np.nan)),
        "min": float(univar.get("min", np.nan)),
        "q1": float(univar.get("first_quartile", np.nan)),
        "median": float(univar.get("median", np.nan)),
        "q3": float(univar.get("third_quartile", np.nan)),
        "max": float(univar.get("max", np.nan)),
    }


def compute_categorical_comparison(landscape_counts, site_values=None):
    """Build class-by-class area percentages and optional site selection ratios.

    The selection ratio (site_pct / landscape_pct) highlights over-represented
    categories (> 1.0) relative to their availability across the landscape.

    Args:
        landscape_counts: Dict mapping integer category ID -> cell count.
        site_values: Optional 1-D numpy array of sampled training-site values.

    Returns:
        List of per-category summary dictionaries sorted by category ID.
    """
    total_landscape_cells = sum(landscape_counts.values())
    site_counter = Counter()
    total_sites = 0

    if site_values is not None:
        valid_sites = site_values[~np.isnan(site_values)].astype(int)
        site_counter = Counter(valid_sites.tolist())
        total_sites = len(valid_sites)

    all_categories = sorted(set(landscape_counts.keys()) | set(site_counter.keys()))
    rows = []
    for category_id in all_categories:
        land_cells = landscape_counts.get(category_id, 0)
        land_pct = (
            100.0 * land_cells / total_landscape_cells
            if total_landscape_cells > 0
            else 0.0
        )

        row = {
            "category": category_id,
            "land_cells": land_cells,
            "land_pct": land_pct,
        }

        if site_values is not None:
            site_count = site_counter.get(category_id, 0)
            site_pct = 100.0 * site_count / total_sites if total_sites > 0 else 0.0
            selection_ratio = (
                site_pct / land_pct if land_pct > 0 else np.nan
            )
            row.update(
                {
                    "site_count": site_count,
                    "site_pct": site_pct,
                    "selection_ratio": selection_ratio,
                }
            )

        rows.append(row)
    return rows


def get_categorical_landscape_counts(raster_map):
    """Count non-null integer category cells across the computational region."""
    stats_output = gscript.read_command(
        "r.stats",
        input=raster_map,
        flags="cn",
        separator="comma",
        quiet=True,
    )
    counts = {}
    for line in stats_output.strip().splitlines():
        parts = line.split(",")
        if len(parts) >= 2:
            try:
                counts[int(float(parts[0]))] = int(parts[1])
            except ValueError:
                continue
    return counts


def sample_landscape_histogram_data(raster_map, bins):
    """Get bin centers and cell counts for a continuous raster via r.stats.

    Uses regex matching to safely parse negative-to-negative, negative-to-positive,
    positive-to-positive, and scientific-notation range strings.
    """
    stats_output = gscript.read_command(
        "r.stats",
        input=raster_map,
        flags="cn",
        nsteps=bins,
        separator="comma",
        quiet=True,
    )
    bin_centers = []
    bin_counts = []
    for line in stats_output.strip().splitlines():
        parts = line.split(",")
        if len(parts) < 2:
            continue
        range_str = parts[0].strip()
        try:
            count = int(parts[1])
            match = RANGE_PATTERN.match(range_str)
            if match:
                low_val = float(match.group(1))
                high_val = float(match.group(2))
                center = 0.5 * (low_val + high_val)
            else:
                center = float(range_str)
            bin_centers.append(center)
            bin_counts.append(count)
        except ValueError:
            continue
    return np.array(bin_centers, dtype=float), np.array(bin_counts, dtype=float)


def print_continuous_table(raster_name, land_stats, site_stats=None):
    """Print side-by-side continuous statistics for one raster."""
    print(f"\nContinuous Raster: {raster_name}")
    header = (
        f"{'Source':<12} {'N':>10} {'Mean':>10} {'SD':>10} "
        f"{'Min':>10} {'Q1':>10} {'Median':>10} {'Q3':>10} {'Max':>10}"
    )
    print(header)
    print("-" * len(header))
    for label, stats in [("Landscape", land_stats), ("Training", site_stats)]:
        if stats is None:
            continue
        print(
            f"{label:<12} {stats['n']:>10d} {stats['mean']:>10.4f} "
            f"{stats['sd']:>10.4f} {stats['min']:>10.4f} {stats['q1']:>10.4f} "
            f"{stats['median']:>10.4f} {stats['q3']:>10.4f} {stats['max']:>10.4f}"
        )


def print_categorical_table(raster_name, category_rows, has_sites):
    """Print class-by-class categorical statistics for one raster."""
    print(f"\nCategorical Raster: {raster_name}")
    if has_sites:
        header = (
            f"{'Cat':>6} {'LandCells':>12} {'Land%':>8} "
            f"{'SiteN':>8} {'Site%':>8} {'SelRatio':>10}"
        )
    else:
        header = f"{'Cat':>6} {'LandCells':>12} {'Land%':>8}"
    print(header)
    print("-" * len(header))
    for row in category_rows:
        if has_sites:
            ratio_str = (
                f"{row['selection_ratio']:10.2f}"
                if not math.isnan(row["selection_ratio"])
                else f"{'NaN':>10}"
            )
            print(
                f"{row['category']:>6d} {row['land_cells']:>12d} "
                f"{row['land_pct']:>7.2f}% {row['site_count']:>8d} "
                f"{row['site_pct']:>7.2f}% {ratio_str}"
            )
        else:
            print(
                f"{row['category']:>6d} {row['land_cells']:>12d} "
                f"{row['land_pct']:>7.2f}%"
            )


def write_continuous_csv(all_continuous_rows, output_path):
    """Export continuous comparison statistics to CSV."""
    fieldnames = [
        "raster",
        "source",
        "n",
        "mean",
        "sd",
        "min",
        "q1",
        "median",
        "q3",
        "max",
    ]
    with open(output_path, "w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_continuous_rows)


def write_categorical_csv(all_categorical_rows, output_path, has_sites):
    """Export categorical comparison statistics to CSV."""
    fieldnames = ["raster", "category", "land_cells", "land_pct"]
    if has_sites:
        fieldnames.extend(["site_count", "site_pct", "selection_ratio"])
    with open(output_path, "w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_categorical_rows)


def plot_continuous_on_axes(ax, raster_name, land_centers, land_counts, site_values, bins):
    """Draw normalized continuous histogram onto a matplotlib Axes using shared bin edges."""
    bin_edges = None
    if len(land_counts) > 0 and np.sum(land_counts) > 0:
        sort_idx = np.argsort(land_centers)
        sorted_centers = land_centers[sort_idx]
        sorted_counts = land_counts[sort_idx]
        land_pct = 100.0 * sorted_counts / np.sum(sorted_counts)

        if len(sorted_centers) > 1:
            step = float(np.min(np.diff(sorted_centers)))
            bin_edges = np.linspace(
                float(sorted_centers[0]) - step / 2.0,
                float(sorted_centers[-1]) + step / 2.0,
                len(sorted_centers) + 1,
            )
            width = step * 0.9
        else:
            width = 1.0
            center = float(sorted_centers[0])
            bin_edges = np.array([center - 0.5, center + 0.5])

        ax.bar(
            sorted_centers,
            land_pct,
            width=width,
            alpha=0.45,
            color="#4C72B0",
            label="Landscape (%)",
        )

    if site_values is not None:
        valid_sites = site_values[~np.isnan(site_values)]
        if len(valid_sites) > 0:
            weights = np.full(len(valid_sites), 100.0 / len(valid_sites))
            hist_bins = bin_edges if bin_edges is not None else bins
            ax.hist(
                valid_sites,
                bins=hist_bins,
                weights=weights,
                alpha=0.65,
                color="#DD8452",
                edgecolor="black",
                linewidth=0.5,
                label=f"Training Sites (n={len(valid_sites)})",
            )

    ax.set_title(f"{raster_name}: Landscape vs. Training Sites")
    ax.set_xlabel(raster_name)
    ax.set_ylabel("Percent (%)")
    ax.legend()


def plot_categorical_on_axes(ax, raster_name, category_rows, has_sites):
    """Draw grouped categorical bar chart onto a matplotlib Axes."""
    categories = [str(row["category"]) for row in category_rows]
    land_pcts = [row["land_pct"] for row in category_rows]
    x_positions = np.arange(len(categories))

    if has_sites:
        bar_width = 0.38
        site_pcts = [row["site_pct"] for row in category_rows]
        ax.bar(
            x_positions - bar_width / 2,
            land_pcts,
            width=bar_width,
            color="#4C72B0",
            label="Landscape (%)",
        )
        ax.bar(
            x_positions + bar_width / 2,
            site_pcts,
            width=bar_width,
            color="#DD8452",
            label="Training Sites (%)",
        )
    else:
        ax.bar(x_positions, land_pcts, color="#4C72B0", label="Landscape (%)")

    ax.set_xticks(x_positions)
    ax.set_xticklabels(categories, rotation=45, ha="right")
    ax.set_title(f"{raster_name}: Class Distribution")
    ax.set_xlabel("Category")
    ax.set_ylabel("Percent (%)")
    ax.legend()


def save_continuous_plot(raster_name, land_centers, land_counts, site_values, bins, output_path):
    """Save an individual normalized density histogram PNG."""
    plt = _import_pyplot()

    fig, ax = plt.subplots(figsize=(8, 4.5))
    plot_continuous_on_axes(ax, raster_name, land_centers, land_counts, site_values, bins)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def save_categorical_plot(raster_name, category_rows, has_sites, output_path):
    """Save an individual grouped categorical bar chart PNG."""
    plt = _import_pyplot()

    fig, ax = plt.subplots(figsize=(8, 4.5))
    plot_categorical_on_axes(ax, raster_name, category_rows, has_sites)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def save_composite_plot(plot_specs, output_path):
    """Save all continuous and categorical plots into a single composite grid PNG."""
    plt = _import_pyplot()

    total_plots = len(plot_specs)
    if total_plots == 0:
        return

    ncols = 2 if total_plots > 1 else 1
    nrows = math.ceil(total_plots / ncols)
    fig, axes = plt.subplots(
        nrows=nrows,
        ncols=ncols,
        figsize=(7.5 * ncols, 4.2 * nrows),
        squeeze=False,
    )
    flat_axes = axes.flatten()

    for ax, spec in zip(flat_axes, plot_specs):
        if spec["kind"] == "continuous":
            plot_continuous_on_axes(
                ax,
                spec["name"],
                spec["land_centers"],
                spec["land_counts"],
                spec["site_values"],
                spec["bins"],
            )
        else:
            plot_categorical_on_axes(
                ax,
                spec["name"],
                spec["category_rows"],
                spec["has_sites"],
            )

    for unused_ax in flat_axes[total_plots:]:
        unused_ax.set_visible(False)

    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


def main():
    """Parse GRASS CLI/GUI arguments, compute summaries, and export tables/plots."""
    options, flags = gscript.parser()

    continuous_rasters = parse_raster_list(options["continuous"])
    categorical_rasters = parse_raster_list(options["categorical"])
    training_sites_map = options["training_sites"]
    output_dir = options["output_dir"]
    output_prefix = options["prefix"] or ""
    histogram_bins = int(options["bins"])

    use_bilinear = flags["i"]
    suppress_print = flags["q"]
    skip_plots = flags["p"]
    composite_plots = flags["c"]

    if not continuous_rasters and not categorical_rasters:
        gscript.fatal(
            "Provide at least one raster via 'continuous=' or 'categorical='."
        )

    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
        planned_outputs = []
        if continuous_rasters:
            planned_outputs.append(
                os.path.join(output_dir, f"{output_prefix}continuous_summary.csv")
            )
        if categorical_rasters:
            planned_outputs.append(
                os.path.join(output_dir, f"{output_prefix}categorical_summary.csv")
            )
        if not skip_plots:
            if composite_plots:
                planned_outputs.append(
                    os.path.join(output_dir, f"{output_prefix}summary_composite.png")
                )
            else:
                for raster_name in continuous_rasters:
                    safe_name = raster_name.split("@")[0]
                    planned_outputs.append(
                        os.path.join(
                            output_dir, f"{output_prefix}{safe_name}_histogram.png"
                        )
                    )
                for raster_name in categorical_rasters:
                    safe_name = raster_name.split("@")[0]
                    planned_outputs.append(
                        os.path.join(
                            output_dir, f"{output_prefix}{safe_name}_categories.png"
                        )
                    )
        check_output_overwrite(planned_outputs)

    site_coordinates = (
        get_training_site_coords(training_sites_map)
        if training_sites_map
        else None
    )
    has_sites = site_coordinates is not None

    all_continuous_rows = []
    composite_specs = []

    for raster_name in continuous_rasters:
        safe_name = raster_name.split("@")[0]
        land_stats = get_continuous_landscape_stats(raster_name)
        all_continuous_rows.append(
            {"raster": safe_name, "source": "landscape", **land_stats}
        )

        site_values = None
        site_stats = None
        if has_sites:
            if use_bilinear:
                site_values = sample_raster_bilinear(raster_name, site_coordinates)
            else:
                site_values = sample_raster_at_points(raster_name, site_coordinates)
            site_stats = compute_array_stats(site_values)
            all_continuous_rows.append(
                {"raster": safe_name, "source": "training", **site_stats}
            )

        if not suppress_print:
            print_continuous_table(safe_name, land_stats, site_stats)

        if output_dir and not skip_plots:
            land_centers, land_counts = sample_landscape_histogram_data(
                raster_name, histogram_bins
            )
            if composite_plots:
                composite_specs.append(
                    {
                        "kind": "continuous",
                        "name": safe_name,
                        "land_centers": land_centers,
                        "land_counts": land_counts,
                        "site_values": site_values,
                        "bins": histogram_bins,
                    }
                )
            else:
                plot_path = os.path.join(
                    output_dir, f"{output_prefix}{safe_name}_histogram.png"
                )
                save_continuous_plot(
                    safe_name,
                    land_centers,
                    land_counts,
                    site_values,
                    histogram_bins,
                    plot_path,
                )

    all_categorical_rows = []
    for raster_name in categorical_rasters:
        safe_name = raster_name.split("@")[0]
        landscape_counts = get_categorical_landscape_counts(raster_name)
        site_values = (
            sample_raster_at_points(raster_name, site_coordinates)
            if has_sites
            else None
        )
        category_rows = compute_categorical_comparison(
            landscape_counts, site_values
        )

        for row in category_rows:
            all_categorical_rows.append({"raster": safe_name, **row})

        if not suppress_print:
            print_categorical_table(safe_name, category_rows, has_sites)

        if output_dir and not skip_plots:
            if composite_plots:
                composite_specs.append(
                    {
                        "kind": "categorical",
                        "name": safe_name,
                        "category_rows": category_rows,
                        "has_sites": has_sites,
                    }
                )
            else:
                plot_path = os.path.join(
                    output_dir, f"{output_prefix}{safe_name}_categories.png"
                )
                save_categorical_plot(
                    safe_name, category_rows, has_sites, plot_path
                )

    if output_dir:
        if not skip_plots and composite_plots and composite_specs:
            composite_path = os.path.join(
                output_dir, f"{output_prefix}summary_composite.png"
            )
            save_composite_plot(composite_specs, composite_path)
            gscript.message(f"Composite plot written to {composite_path}")

        if all_continuous_rows:
            cont_csv = os.path.join(
                output_dir, f"{output_prefix}continuous_summary.csv"
            )
            write_continuous_csv(all_continuous_rows, cont_csv)
            gscript.message(f"Continuous summary written to {cont_csv}")
        if all_categorical_rows:
            cat_csv = os.path.join(
                output_dir, f"{output_prefix}categorical_summary.csv"
            )
            write_categorical_csv(all_categorical_rows, cat_csv, has_sites)
            gscript.message(f"Categorical summary written to {cat_csv}")


if __name__ == "__main__":
    main()

