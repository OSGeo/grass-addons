#!/usr/bin/env python3
#
############################################################################
#
# MODULE:       r.predmodel.binarize
# AUTHOR(S):    Isaac I. Ullah
# PURPOSE:      Creates binary (0/1) suitability raster maps from explicit
#               numeric thresholds or integer category IDs, either for a
#               single raster or in batch from a plain-text rules file.
# COPYRIGHT:    (C) 2026 by the GRASS Development Team
#
#               This program is free software under the GNU General
#               Public License (>=v2). Read the file COPYING that
#               comes with GRASS for details.
#
############################################################################

#%module
#% description: Creates binary (0/1) suitability raster(s) from explicit numeric thresholds or category IDs.
#% keyword: raster
#% keyword: predictive modeling
#% keyword: archaeology
#% keyword: boolean
#%end

#%option G_OPT_R_INPUT
#% key: input
#% description: Input continuous or categorical landscape raster map
#% required: no
#% guisection: Input/Output
#%end

#%option G_OPT_R_OUTPUT
#% key: output
#% description: Name for output binary (0/1) suitability raster map
#% required: no
#% guisection: Input/Output
#%end

#%option
#% key: rule
#% type: string
#% description: Rule defining favorable (1) cells
#% options: below,above,between,outside,categories
#% answer: below
#% required: no
#% guisection: Threshold Rules
#%end

#%option
#% key: lower
#% type: double
#% description: Lower numeric threshold (used for 'above', 'between', and 'outside')
#% required: no
#% guisection: Threshold Rules
#%end

#%option
#% key: upper
#% type: double
#% description: Upper numeric threshold (used for 'below', 'between', and 'outside')
#% required: no
#% guisection: Threshold Rules
#%end

#%option
#% key: cats
#% type: string
#% description: Integer category IDs/ranges to code as 1 (e.g., 2,3 or 1-3,5 or 'all' for all non-null cells)
#% required: no
#% guisection: Threshold Rules
#%end

#%option G_OPT_F_INPUT
#% key: rules_file
#% description: Optional CSV/text rules file for batch creation (columns: input,output,rule,lower,upper,cats)
#% required: no
#% guisection: Batch
#%end

#%flag
#% key: p
#% description: Dry run: print generated r.mapcalc expression(s) without creating output raster(s)
#%end

#%rules
#% required: input,rules_file
#% exclusive: input,rules_file
#% requires: input,output
#% requires: output,input
#%end

import csv
import os
import re

import grass.script as gscript

VALID_RULES = ("below", "above", "between", "outside", "categories")
INT_RANGE_PATTERN = re.compile(r"^\s*(-?\d+)\s*-\s*(-?\d+)\s*$")


def parse_category_spec(cats_str):
    """Parse a category specification string into 'all' or a sorted list of unique ints.

    Accepts comma- or pipe-separated integer IDs and inclusive integer ranges
    (e.g., '2,3', '2|3', '1-3,5,7-9', or 'all').

    Args:
        cats_str: Raw category specification string.

    Returns:
        The string 'all', or a sorted list of unique integer category IDs.

    Raises:
        ValueError: If the specification is empty or contains invalid tokens.
    """
    cleaned = cats_str.strip()
    if not cleaned:
        raise ValueError("Category specification cannot be empty.")

    if cleaned.lower() == "all":
        return "all"

    category_ids = set()
    # Allow both ',' (CLI) and '|' or ';' (rules_file) delimiters
    tokens = re.split(r"[,|;]+", cleaned)
    for token in tokens:
        part = token.strip()
        if not part:
            continue
        range_match = INT_RANGE_PATTERN.match(part)
        if range_match:
            start_id = int(range_match.group(1))
            end_id = int(range_match.group(2))
            if start_id > end_id:
                raise ValueError(
                    f"Invalid category range '{part}': start ({start_id}) > end ({end_id})."
                )
            category_ids.update(range(start_id, end_id + 1))
        else:
            try:
                category_ids.add(int(part))
            except ValueError as err:
                raise ValueError(
                    f"Invalid category ID '{part}'. Expected integers, ranges (e.g., 1-3), or 'all'."
                ) from err

    if not category_ids:
        raise ValueError("No valid integer category IDs found.")

    return sorted(category_ids)


def build_mapcalc_expression(input_map, output_map, rule, lower=None, upper=None, cats=None):
    """Validate rule parameters and construct the r.mapcalc expression string.

    Args:
        input_map: Name of the input GRASS raster map.
        output_map: Name of the output binary (0/1) GRASS raster map.
        rule: One of 'below', 'above', 'between', 'outside', 'categories'.
        lower: Optional numeric lower bound (float or numeric string).
        upper: Optional numeric upper bound (float or numeric string).
        cats: Optional category specification string (for rule='categories').

    Returns:
        Tuple of (expression_string, condition_description).
    """
    rule_clean = rule.strip().lower()
    if rule_clean not in VALID_RULES:
        gscript.fatal(
            f"Invalid rule '{rule}' for <{input_map}>. Must be one of: {', '.join(VALID_RULES)}."
        )

    def _to_float(val, label):
        if val is None or str(val).strip() == "":
            gscript.fatal(
                f"Rule '{rule_clean}' for <{input_map}> requires '{label}' to be specified."
            )
        try:
            return float(val)
        except ValueError:
            gscript.fatal(
                f"Invalid numeric value '{val}' for '{label}' on <{input_map}>."
            )

    if rule_clean == "below":
        upper_val = _to_float(upper, "upper")
        condition = f"{input_map} <= {upper_val}"
    elif rule_clean == "above":
        lower_val = _to_float(lower, "lower")
        condition = f"{input_map} >= {lower_val}"
    elif rule_clean == "between":
        lower_val = _to_float(lower, "lower")
        upper_val = _to_float(upper, "upper")
        if lower_val > upper_val:
            gscript.fatal(
                f"For rule 'between' on <{input_map}>, lower ({lower_val}) cannot exceed upper ({upper_val})."
            )
        condition = f"{input_map} >= {lower_val} && {input_map} <= {upper_val}"
    elif rule_clean == "outside":
        lower_val = _to_float(lower, "lower")
        upper_val = _to_float(upper, "upper")
        if lower_val > upper_val:
            gscript.fatal(
                f"For rule 'outside' on <{input_map}>, lower ({lower_val}) cannot exceed upper ({upper_val})."
            )
        condition = f"{input_map} <= {lower_val} || {input_map} >= {upper_val}"
    else:  # categories
        if cats is None or str(cats).strip() == "":
            gscript.fatal(
                f"Rule 'categories' for <{input_map}> requires 'cats' (e.g., 2,3 or 1-3,5 or 'all')."
            )
        try:
            parsed_cats = parse_category_spec(str(cats))
        except ValueError as err:
            gscript.fatal(f"Error parsing 'cats' for <{input_map}>: {err}")

        if parsed_cats == "all":
            expression = f"{output_map} = if(isnull({input_map}), null(), 1)"
            return expression, rule_clean

        condition = " || ".join(
            f"{input_map} == {cat_id}" for cat_id in parsed_cats
        )

    expression = f"{output_map} = if({condition}, 1, 0)"
    return expression, rule_clean


def load_rules_file(rules_path):
    """Parse a plain-text CSV rules file into a list of job dictionaries.

    Ignores blank lines and lines starting with '#'. Supports an optional
    header row starting with 'input'. Expected column order:
        input,output,rule,lower,upper,cats

    Args:
        rules_path: Path to the input rules text/CSV file.

    Returns:
        List of dicts with keys: input, output, rule, lower, upper, cats.
    """
    if not os.path.isfile(rules_path):
        gscript.fatal(f"Rules file not found: {rules_path}")

    jobs = []
    with open(rules_path, "r", encoding="utf-8") as handle:
        filtered_lines = [
            line.strip()
            for line in handle
            if line.strip() and not line.strip().startswith("#")
        ]

    if not filtered_lines:
        gscript.fatal(f"No rule entries found in <{rules_path}>.")

    reader = csv.reader(filtered_lines)
    for row_idx, row in enumerate(reader, start=1):
        # Pad short rows to 6 columns so trailing empty commas are optional
        padded = [col.strip() for col in row] + [""] * max(0, 6 - len(row))
        input_map, output_map, rule, lower, upper, cats = padded[:6]

        # Skip optional header row
        if row_idx == 1 and input_map.lower() == "input":
            continue

        if not input_map or not output_map or not rule:
            gscript.fatal(
                f"Malformed line {row_idx} in <{rules_path}>: "
                "'input', 'output', and 'rule' are required."
            )

        jobs.append(
            {
                "input": input_map,
                "output": output_map,
                "rule": rule,
                "lower": lower,
                "upper": upper,
                "cats": cats,
            }
        )

    if not jobs:
        gscript.fatal(f"No valid rule entries found in <{rules_path}>.")

    return jobs


def check_raster_overwrite(output_names):
    """Ensure none of the planned output rasters exist unless --overwrite is set."""
    existing = []
    for name in output_names:
        found = gscript.find_file(name=name, element="cell")
        if found and found.get("name"):
            existing.append(name)

    if existing and not gscript.overwrite():
        gscript.fatal(
            f"Output raster(s) already exist: {', '.join(existing)}. "
            "Use --overwrite to overwrite them."
        )


def main():
    """Parse GRASS arguments, validate rules, and execute or preview r.mapcalc."""
    options, flags = gscript.parser()

    rules_file = options["rules_file"]
    dry_run = flags["p"]

    if rules_file:
        jobs = load_rules_file(rules_file)
    else:
        jobs = [
            {
                "input": options["input"],
                "output": options["output"],
                "rule": options["rule"],
                "lower": options["lower"],
                "upper": options["upper"],
                "cats": options["cats"],
            }
        ]

    # Build and validate all expressions up front before creating any raster
    prepared = []
    for job in jobs:
        expr, rule_clean = build_mapcalc_expression(
            input_map=job["input"],
            output_map=job["output"],
            rule=job["rule"],
            lower=job["lower"],
            upper=job["upper"],
            cats=job["cats"],
        )
        prepared.append((job["output"], rule_clean, expr))

    if not dry_run:
        check_raster_overwrite([item[0] for item in prepared])

    for output_map, rule_clean, expr in prepared:
        gscript.message(f"Rule: {rule_clean}")
        gscript.message(f"r.mapcalc expression: {expr}")
        if dry_run:
            continue

        gscript.mapcalc(expr, overwrite=gscript.overwrite(), quiet=True)
        gscript.raster_history(output_map)
        gscript.message(f"Created binary raster <{output_map}>.")

    if dry_run:
        gscript.message("Dry run (-p) enabled: no output raster(s) created.")


if __name__ == "__main__":
    main()

