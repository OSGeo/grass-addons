#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Testsuite for v.huff.

Runs the module on the bundled 3-demand / 2-facility point example and checks:
- the module runs without error and writes probability and chosen-facility columns;
- the chosen-facility index is within the supply map;
- choice probabilities lie in [0, 1] and sum to at most 1.

This script must be executed inside a GRASS session.
"""
import os
import numpy as np
import grass.script as gs

HERE = os.path.dirname(os.path.abspath(__file__))
ADDON_DIR = os.path.dirname(HERE)
TEST_DATA = os.path.join(HERE, "data")

DEMAND = "ts_huff_demand"
SUPPLY = "ts_huff_supply"
OUT = "ts_huff_result"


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
        "v.huff",
        demand=DEMAND, supply=SUPPLY,
        supply_attr="capacity", beta=1.5, threshold=800,
        output=OUT, prob_column="huff_prob", choice_column="huff_choice",
        errors="fatal",
    )

    info = gs.vector_db_select(OUT, columns="huff_prob,huff_choice")
    rows = {int(k): v for k, v in info["values"].items()}
    probs = np.array([float(v[0]) for v in rows.values()])
    choices = [v[1] for v in rows.values()]

    # 800 m catchment: only the third demand point reaches one facility, so its
    # choice probability is 1.0; the other two are unreachable (probability 0).
    assert probs.shape[0] == 3, "expected 3 demand records, got %d" % probs.shape[0]
    assert np.all((probs >= 0) & (probs <= 1)), "probability must be in [0, 1]"
    assert int((probs > 0).sum()) == 1, "expected exactly one reachable demand, got %d" % int((probs > 0).sum())
    assert abs(probs.max() - 1.0) < 1e-6, "reachable demand should choose its facility with probability 1"
    n_supply = len(gs.vector_db_select(SUPPLY)["values"])
    for c in choices:
        assert int(c) in range(1, n_supply + 1), "chosen facility cat out of range: %s" % c

    gs.message("v.huff testsuite passed: probs=%s choices=%s"
               % (np.round(probs, 4).tolist(), choices))


if __name__ == "__main__":
    main()
