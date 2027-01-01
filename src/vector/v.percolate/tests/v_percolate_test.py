# SPDX-FileCopyrightText: 2026 GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later

"""Tests for v.percolate"""

import csv


def read_last_step(path):
    """Return the rows of the last per-point file written for *path*"""
    prefix = f"{path.name}_"
    steps = {}
    for file in path.parent.glob(f"{prefix}*.csv"):
        step = file.stem[len(prefix) :]
        if step.isdigit():
            steps[int(step)] = file
    assert steps, "no output files written"
    with open(steps[max(steps)], newline="") as file:
        return list(csv.DictReader(file))


def test_without_id(session):
    """Runs without the id option (#471)"""
    output = session.tmp_path / "no_id"
    session.tools.v_percolate(input="points", output=str(output), min=0, max=60, inc=10)
    rows = read_last_step(output)
    assert len(rows) == 4
    assert "name" not in rows[0]


def test_with_id(session):
    """The id column is written to the output"""
    output = session.tmp_path / "with_id"
    session.tools.v_percolate(
        input="points", output=str(output), id="name", min=0, max=60, inc=10
    )
    rows = read_last_step(output)
    assert sorted(row["name"] for row in rows) == ["a", "b", "c", "d"]
