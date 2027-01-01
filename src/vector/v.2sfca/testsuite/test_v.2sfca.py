#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Testsuite for v.2sfca.

Runs the module on the bundled 3-demand / 2-facility point example and checks:
- the module runs without error and writes the accessibility column;
- within an 800 m catchment, demand points reachable by a facility get a
  non-negative accessibility score, and the unreachable facility contributes
  zero.

This script must be executed inside a GRASS session (e.g. via g.extension or
the development mapset). Test maps are expected to be imported beforehand;
the script imports them from the add-on test data when missing.
"""
import os
import sys
import numpy as np
import grass.script as gs

# Resolve test data shipped alongside this add-on
HERE = os.path.dirname(os.path.abspath(__file__))
ADDON_DIR = os.path.dirname(HERE)
TEST_DATA = os.path.join(HERE, "data")

DEMAND = "ts_2sfca_demand"
SUPPLY = "ts_2sfca_supply"
OUT = "ts_2sfca_result"


def ensure_import():
    for name, geojson in [
        (DEMAND, os.path.join(TEST_DATA, "test_demand.geojson")),
        (SUPPLY, os.path.join(TEST_DATA, "test_supply.geojson")),
    ]:
        gs.run_command("g.remove", type="vector", name=name, flags="f", errors="ignore")
        gs.run_command("v.import", input=geojson, output=name, errors="fatal")


def main():
    ensure_import()
    gs.run_command("g.remove", type="vector", name=OUT, flags="f", errors="ignore")

    gs.run_command(
        "v.2sfca",
        demand=DEMAND, supply=SUPPLY,
        demand_pop="pop", supply_cap="capacity",
        threshold=800, decay="none",
        output=OUT, suffix="accessibility",
        errors="fatal",
    )

    info = gs.vector_db_select(OUT, columns="accessibility")
    vals = {int(k): float(v[0]) for k, v in info["values"].items()}
    scores = np.array([vals[c] for c in sorted(vals)])

    # 800 m catchment: only the third demand point (nearest facility 468 m) is
    # reachable; the other two exceed 800 m. Check counts and non-negativity
    # without assuming feature order.
    assert scores.shape[0] == 3, "expected 3 demand records, got %d" % scores.shape[0]
    assert np.all(scores >= 0), "accessibility must be non-negative"
    assert int((scores > 0).sum()) == 1, "expected exactly one reachable demand, got %d" % int((scores > 0).sum())
    assert abs(scores.max() - 1.0 / 30.0) < 1e-6, "expected score 1/30 for the single reachable demand"

    gs.message("v.2sfca testsuite passed: scores=%s" % np.round(scores, 4).tolist())


if __name__ == "__main__":
    main()
